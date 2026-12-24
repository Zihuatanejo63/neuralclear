"""Fan-out Shared Context Graph & Revocable Scoped Capability Grants (``nc-grant:v1``).

Implements the ``Context -> B / C / D`` shared context architecture:
- Orchestrator stores structured state and content-addressed binary/multimodal artifacts ONCE
  in a ``SharedContextVault`` instead of re-sending full project copies to every peer.
- Each peer receives a short-lived, Ed25519-signed, peer-bound ``ContextGrant`` (domain
  ``NeuralClear/context-grant/v1``) scoping ``allowed_keys`` (exact or ``prefix.*``),
  ``allowed_artifacts``, ``access`` (``"read"`` or ``"propose_delta"``), and ``expires_at``.
- Peers authenticate every request with their own Ed25519 key (preventing stolen-token replay),
  pull only authorized keys changed after ``since_revision``, verify artifact SHA-256 digests,
  and optionally submit signed atomic context deltas guarded by optimistic revision checks.
"""

from __future__ import annotations

import base64
from copy import deepcopy
from dataclasses import dataclass
import fcntl
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import threading
import time
from typing import Callable, Mapping, Sequence
import urllib.error
import urllib.parse
import urllib.request

from .core import ProtocolError
from .crypto_accel import sign as ed25519_sign, verify as ed25519_verify
from .handoff import LIMIT, PROFILE
from .handoff_resumable import (
    HEADER_IDENTITY,
    HEADER_NONCE,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    PeerKeyPair,
    ReplayWindowGuard,
    sign_http_request,
    verify_http_request_signature,
)
from .handoff_transport import (
    ArtifactRef,
    HEADER_PROFILE,
    HEADER_VERSION,
    HTTPHandoffError,
    _check_endpoint_url,
    _check_id,
    _check_sha256,
    load_strict_json,
)
from .wire import MAX_INTEGER, ZERO_HASH, canonical, sign as wire_sign, verify_signature

CONTEXT_GRANT_DOMAIN = "context-grant"
SHARED_CONTEXT_ROOT_DOMAIN = b"NeuralClear/shared-context/v1\n"
CONTEXT_DELTA_DOMAIN = b"NeuralClear/context-delta/v1\n"
HEADER_CONTEXT_GRANT = "X-NeuralClear-Context-Grant"
CONTEXT_BASE_PATH = "/neuralclear/context"

_GRANT_UNSIGNED_FIELDS = {
    "profile",
    "grant_id",
    "vault_id",
    "issuer",
    "grantee",
    "access",
    "allowed_keys",
    "allowed_artifacts",
    "expires_at",
}
_GRANT_SIGNED_FIELDS = _GRANT_UNSIGNED_FIELDS | {"algorithm", "key_id", "signature"}
_VALID_ACCESS = {"read", "propose_delta"}


def _canonical_utf8(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _check_key_pattern(pattern: str) -> str:
    if not isinstance(pattern, str) or not pattern or len(pattern) > 128:
        raise ProtocolError("invalid context key pattern")
    if pattern.endswith(".*"):
        base = pattern[:-2]
        _check_id(base, "context key prefix")
        return pattern
    return _check_id(pattern, "context key")


def key_matches_allowlist(key: str, allowed_patterns: Sequence[str]) -> bool:
    for pat in allowed_patterns:
        if pat.endswith(".*"):
            prefix = pat[:-1]  # keep trailing dot
            if key.startswith(prefix) and len(key) > len(prefix):
                return True
        elif key == pat:
            return True
    return False


def issue_context_grant(
    *,
    grant_id: str,
    vault_id: str,
    issuer_keypair: PeerKeyPair,
    grantee: str,
    allowed_keys: Sequence[str],
    allowed_artifacts: Sequence[str] = (),
    access: str = "read",
    expires_at: int,
) -> dict[str, object]:
    """Sign an Ed25519 peer-bound ContextGrant scoping exact keys/prefixes and artifacts."""
    _check_id(grant_id, "grant_id")
    _check_id(vault_id, "vault_id")
    _check_id(grantee, "grantee")
    if issuer_keypair.peer_id == grantee:
        raise ProtocolError("cannot issue ContextGrant to self")
    if access not in _VALID_ACCESS:
        raise ProtocolError(f"unsupported grant access '{access}'")
    if type(expires_at) is not int or not (1 <= expires_at <= MAX_INTEGER):
        raise ProtocolError("invalid ContextGrant expires_at")

    keys_clean = sorted({_check_key_pattern(k) for k in allowed_keys})
    arts_clean = sorted({_check_id(a, "artifact_id") for a in allowed_artifacts})
    if not keys_clean and not arts_clean:
        raise ProtocolError("ContextGrant must authorize at least one key or artifact")

    body: dict[str, object] = {
        "profile": PROFILE,
        "grant_id": grant_id,
        "vault_id": vault_id,
        "issuer": issuer_keypair.peer_id,
        "grantee": grantee,
        "access": access,
        "allowed_keys": keys_clean,
        "allowed_artifacts": arts_clean,
        "expires_at": expires_at,
    }
    return wire_sign(
        body,
        issuer_keypair.seed,
        issuer_keypair.key_id,
        algorithm="Ed25519",
        domain=CONTEXT_GRANT_DOMAIN,
    )


def verify_context_grant(
    grant: Mapping[str, object],
    *,
    expected_vault_id: str,
    expected_grantee: str,
    trusted_issuer_keys: Mapping[str, Mapping[str, bytes]],
    revoked_grant_ids: set[str] | None = None,
    now: float | None = None,
) -> dict[str, object]:
    """Verify Ed25519 signature, vault binding, peer binding, expiry, and revocation status."""
    if not isinstance(grant, Mapping) or set(grant.keys()) != _GRANT_SIGNED_FIELDS:
        raise HTTPHandoffError(
            "INVALID_GRANT", "malformed ContextGrant envelope", status_code=403
        )
    if grant["profile"] != PROFILE or grant["algorithm"] != "Ed25519":
        raise HTTPHandoffError(
            "INVALID_GRANT", "unsupported ContextGrant profile or algorithm", status_code=403
        )
    if grant["vault_id"] != expected_vault_id:
        raise HTTPHandoffError(
            "INVALID_GRANT", "ContextGrant vault_id mismatch", status_code=403
        )
    if grant["grantee"] != expected_grantee:
        raise HTTPHandoffError(
            "UNAUTHORIZED_CONTEXT",
            "ContextGrant grantee does not match authenticated caller",
            status_code=403,
        )
    if grant["access"] not in _VALID_ACCESS:
        raise HTTPHandoffError("INVALID_GRANT", "invalid ContextGrant access", status_code=403)

    gid = str(grant["grant_id"])
    if revoked_grant_ids and gid in revoked_grant_ids:
        raise HTTPHandoffError("GRANT_REVOKED", f"ContextGrant '{gid}' was revoked", status_code=403)

    current = time.time() if now is None else float(now)
    exp = grant["expires_at"]
    if type(exp) is not int or current >= exp:
        raise HTTPHandoffError("GRANT_EXPIRED", f"ContextGrant '{gid}' has expired", status_code=403)

    issuer = str(grant["issuer"])
    key_id = str(grant["key_id"])
    issuer_keys = trusted_issuer_keys.get(issuer)
    if not issuer_keys or key_id not in issuer_keys:
        raise HTTPHandoffError("INVALID_GRANT", "untrusted ContextGrant issuer", status_code=403)
    try:
        verify_signature(
            dict(grant),
            {key_id: ("Ed25519", issuer_keys[key_id])},
            domain=CONTEXT_GRANT_DOMAIN,
        )
    except ProtocolError as exc:
        raise HTTPHandoffError("INVALID_GRANT", str(exc), status_code=403) from exc

    return deepcopy(dict(grant))


def encode_grant_header(grant: Mapping[str, object]) -> str:
    raw = canonical(dict(grant))
    return "nc-grant:v1:" + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_grant_header(header_value: str) -> dict[str, object]:
    prefix = "nc-grant:v1:"
    if not isinstance(header_value, str) or not header_value.startswith(prefix):
        raise HTTPHandoffError("INVALID_GRANT", "missing nc-grant:v1: header prefix", status_code=403)
    b64 = header_value[len(prefix) :]
    pad = "=" * ((4 - len(b64) % 4) % 4)
    try:
        decoded = base64.urlsafe_b64decode((b64 + pad).encode("ascii"))
        obj = load_strict_json(decoded, max_bytes=16384)
    except Exception as exc:  # noqa: BLE001
        raise HTTPHandoffError("INVALID_GRANT", "malformed base64 grant header", status_code=403) from exc
    if not isinstance(obj, dict):
        raise HTTPHandoffError("INVALID_GRANT", "grant header must decode to JSON object", status_code=403)
    return obj


@dataclass(frozen=True)
class _ContextEntry:
    value: str
    updated_revision: int
    author: str


SHARED_CONTEXT_JOURNAL_DOMAIN = b"NeuralClear/shared-context-journal/v1\n"


class SharedContextVault:
    """Versioned, content-addressed shared context & artifact store supporting N-peer fan-out.

    When ``journal_path`` is supplied, all entry mutations, artifact writes (via content-addressed
    ``.blobs/<sha256>.bin`` sidecars fsynced BEFORE journal commit), and ``revoke_grant`` tombstones
    are persisted in an exclusive-locked, hash-chained, ``fsync``ed append-only log. Truncated or
    tampered journals fail closed on recovery so revoked grants can NEVER resurrect after crashes.
    """

    def __init__(
        self,
        vault_id: str,
        owner_id: str,
        *,
        max_artifact_bytes: int = 4_194_304,
        journal_path: str | Path | None = None,
    ):
        self.vault_id = _check_id(vault_id, "vault_id")
        self.owner_id = _check_id(owner_id, "owner_id")
        self.max_artifact_bytes = max_artifact_bytes
        self._lock = threading.RLock()
        self._revision = 0
        self._state_hash = ZERO_HASH
        self._entries: dict[str, _ContextEntry] = {}
        self._artifacts_by_id: dict[str, tuple[ArtifactRef, bytes, int]] = {}
        self._artifacts_by_sha: dict[str, tuple[ArtifactRef, bytes]] = {}
        self._revoked_grants: set[str] = set()

        self._journal_path: Path | None = Path(journal_path) if journal_path is not None else None
        self._blobs_dir: Path | None = None
        self._journal_fh = None
        self._journal_seq = 0
        self._journal_head = ZERO_HASH

        if self._journal_path is not None:
            self._journal_path.parent.mkdir(parents=True, exist_ok=True)
            self._blobs_dir = Path(f"{self._journal_path}.blobs")
            self._blobs_dir.mkdir(parents=True, exist_ok=True)
            fh = open(self._journal_path, "a+b")
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                fh.close()
                raise ProtocolError("SharedContextVault journal is already locked by another writer") from exc
            self._journal_fh = fh
            try:
                self._replay_journal()
            except Exception:
                self.close()
                raise

    def close(self) -> None:
        with self._lock:
            if self._journal_fh is not None:
                try:
                    fcntl.flock(self._journal_fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
                self._journal_fh.close()
                self._journal_fh = None

    def __enter__(self) -> "SharedContextVault":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _replay_journal(self) -> None:
        assert self._journal_fh is not None and self._blobs_dir is not None
        self._journal_fh.seek(0)
        raw_all = self._journal_fh.read()
        if not raw_all:
            return
        if not raw_all.endswith(b"\n"):
            raise ProtocolError("truncated SharedContextVault journal line (missing trailing LF)")

        prev = ZERO_HASH
        for expected_seq, raw_line in enumerate(raw_all.splitlines()):
            if not raw_line:
                raise ProtocolError("empty line in SharedContextVault journal")
            rec = load_strict_json(raw_line, max_bytes=262_144)
            if not isinstance(rec, dict) or "hash" not in rec:
                raise ProtocolError("malformed SharedContextVault journal record")
            rec_hash = rec["hash"]
            unsigned = {k: v for k, v in rec.items() if k != "hash"}
            computed = hashlib.sha256(
                SHARED_CONTEXT_JOURNAL_DOMAIN + _canonical_utf8(unsigned)
            ).hexdigest()
            if (
                rec_hash != computed
                or unsigned.get("seq") != expected_seq
                or unsigned.get("previous") != prev
                or unsigned.get("vault_id") != self.vault_id
                or unsigned.get("owner_id") != self.owner_id
            ):
                raise ProtocolError("SharedContextVault journal hash chain or identity mismatch")

            op = unsigned.get("op")
            if op == "update_entries":
                writer = _check_id(unsigned.get("author"), "author")
                updates = unsigned.get("updates")
                if not isinstance(updates, dict) or not updates:
                    raise ProtocolError("invalid update_entries payload in journal")
                self._revision += 1
                for k, v in updates.items():
                    self._entries[_check_id(k, "context key")] = _ContextEntry(
                        value=str(v), updated_revision=self._revision, author=writer
                    )
                self._state_hash = self._recompute_root_locked()
                if unsigned.get("state_hash") != self._state_hash:
                    raise ProtocolError("SharedContextVault journal state_hash mismatch")
            elif op == "put_artifact":
                aid = _check_id(unsigned.get("artifact_id"), "artifact_id")
                sha = _check_sha256(unsigned.get("sha256"))
                size = unsigned.get("size")
                mtype = str(unsigned.get("media_type", "application/octet-stream"))
                blob_file = self._blobs_dir / f"{sha}.bin"
                if not blob_file.is_file():
                    raise ProtocolError(f"missing sidecar blob for artifact '{aid}' ({sha})")
                blob = blob_file.read_bytes()
                if len(blob) != size or hashlib.sha256(blob).hexdigest() != sha:
                    raise ProtocolError(f"corrupted sidecar blob for artifact '{aid}'")
                ref = ArtifactRef(artifact_id=aid, sha256=sha, size=len(blob), media_type=mtype)
                self._revision += 1
                self._artifacts_by_id[aid] = (ref, blob, self._revision)
                self._artifacts_by_sha[sha] = (ref, blob)
                self._state_hash = self._recompute_root_locked()
                if unsigned.get("state_hash") != self._state_hash:
                    raise ProtocolError("SharedContextVault journal artifact state_hash mismatch")
            elif op == "revoke_grant":
                gid = _check_id(unsigned.get("grant_id"), "grant_id")
                self._revoked_grants.add(gid)
            else:
                raise ProtocolError(f"unknown SharedContextVault journal op '{op}'")

            prev = computed
            self._journal_seq = expected_seq + 1
            self._journal_head = computed

    def _append_journal_locked(self, payload: Mapping[str, object]) -> None:
        if self._journal_fh is None:
            return
        unsigned = {
            "owner_id": self.owner_id,
            "previous": self._journal_head,
            "seq": self._journal_seq,
            "vault_id": self.vault_id,
            **payload,
        }
        entry_hash = hashlib.sha256(
            SHARED_CONTEXT_JOURNAL_DOMAIN + _canonical_utf8(unsigned)
        ).hexdigest()
        line = _canonical_utf8({**unsigned, "hash": entry_hash}) + b"\n"
        self._journal_fh.write(line)
        self._journal_fh.flush()
        os.fsync(self._journal_fh.fileno())
        self._journal_seq += 1
        self._journal_head = entry_hash

    @property
    def revision(self) -> int:
        with self._lock:
            return self._revision

    @property
    def state_hash(self) -> str:
        with self._lock:
            return self._state_hash

    def _recompute_root_locked(self) -> str:
        doc = {
            "artifacts": {
                aid: ref.sha256 for aid, (ref, _, _) in sorted(self._artifacts_by_id.items())
            },
            "entries": {k: e.value for k, e in sorted(self._entries.items())},
            "previous": self._state_hash,
            "revision": self._revision,
            "vault_id": self.vault_id,
        }
        return hashlib.sha256(SHARED_CONTEXT_ROOT_DOMAIN + _canonical_utf8(doc)).hexdigest()

    def update_entries(
        self,
        updates: Mapping[str, str],
        *,
        author: str | None = None,
        expected_revision: int | None = None,
    ) -> int:
        """Atomically write one or more key-value entries, fsync journal, and advance revision."""
        if not updates:
            raise ProtocolError("updates must be non-empty")
        writer = _check_id(author or self.owner_id, "author")
        validated: dict[str, str] = {}
        for k, v in updates.items():
            _check_id(k, "context key")
            if not isinstance(v, str) or not v.strip():
                raise ProtocolError(f"context value for '{k}' must be a non-blank string")
            validated[k] = v

        with self._lock:
            if expected_revision is not None and expected_revision != self._revision:
                raise HTTPHandoffError(
                    "STALE_CONTEXT_VERSION",
                    f"expected revision {expected_revision}, vault is at {self._revision}",
                    status_code=409,
                )
            self._revision += 1
            for k, v in validated.items():
                self._entries[k] = _ContextEntry(
                    value=v, updated_revision=self._revision, author=writer
                )
            self._state_hash = self._recompute_root_locked()
            self._append_journal_locked(
                {
                    "author": writer,
                    "op": "update_entries",
                    "revision": self._revision,
                    "state_hash": self._state_hash,
                    "updates": dict(sorted(validated.items())),
                }
            )
            return self._revision

    def put_artifact(
        self,
        artifact_id: str,
        data: bytes,
        *,
        media_type: str = "application/octet-stream",
    ) -> ArtifactRef:
        _check_id(artifact_id, "artifact_id")
        if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
            raise ProtocolError("artifact bytes must be non-empty")
        raw = bytes(data)
        if len(raw) > self.max_artifact_bytes:
            raise ProtocolError("artifact exceeds vault max_artifact_bytes")
        digest = hashlib.sha256(raw).hexdigest()
        ref = ArtifactRef(
            artifact_id=artifact_id,
            sha256=digest,
            size=len(raw),
            media_type=media_type,
        )
        with self._lock:
            if self._blobs_dir is not None:
                blob_path = self._blobs_dir / f"{digest}.bin"
                if not blob_path.exists():
                    tmp_path = self._blobs_dir / f".{digest}.tmp"
                    with open(tmp_path, "wb") as bf:
                        bf.write(raw)
                        bf.flush()
                        os.fsync(bf.fileno())
                    os.replace(tmp_path, blob_path)
            self._revision += 1
            self._artifacts_by_id[artifact_id] = (ref, raw, self._revision)
            self._artifacts_by_sha[digest] = (ref, raw)
            self._state_hash = self._recompute_root_locked()
            self._append_journal_locked(
                {
                    "artifact_id": artifact_id,
                    "media_type": media_type,
                    "op": "put_artifact",
                    "revision": self._revision,
                    "sha256": digest,
                    "size": len(raw),
                    "state_hash": self._state_hash,
                }
            )
        return ref

    def revoke_grant(self, grant_id: str) -> None:
        _check_id(grant_id, "grant_id")
        with self._lock:
            if grant_id not in self._revoked_grants:
                self._revoked_grants.add(grant_id)
                self._append_journal_locked({"grant_id": grant_id, "op": "revoke_grant"})

    @property
    def revoked_grants(self) -> set[str]:
        with self._lock:
            return set(self._revoked_grants)

    def read_scoped_slice(
        self,
        verified_grant: Mapping[str, object],
        *,
        since_revision: int = 0,
    ) -> dict[str, object]:
        if type(since_revision) is not int or since_revision < 0:
            raise ProtocolError("since_revision must be a non-negative integer")
        allowed_keys = list(verified_grant["allowed_keys"])  # type: ignore[arg-type]
        allowed_arts = set(verified_grant["allowed_artifacts"])  # type: ignore[arg-type]

        with self._lock:
            rev = self._revision
            root = self._state_hash
            entries_out: dict[str, str] = {}
            for k, entry in sorted(self._entries.items()):
                if entry.updated_revision > since_revision and key_matches_allowlist(
                    k, allowed_keys
                ):
                    entries_out[k] = entry.value

            arts_out: dict[str, str] = {}
            for aid, (ref, _, art_rev) in sorted(self._artifacts_by_id.items()):
                if art_rev > since_revision and aid in allowed_arts:
                    arts_out[aid] = ref.to_context_value()

        return {
            "artifacts": arts_out,
            "entries": entries_out,
            "revision": rev,
            "since_revision": since_revision,
            "state_hash": root,
            "unchanged": len(entries_out) == 0 and len(arts_out) == 0,
            "vault_id": self.vault_id,
        }

    def read_scoped_artifact(
        self, verified_grant: Mapping[str, object], sha256_hex: str
    ) -> tuple[ArtifactRef, bytes]:
        _check_sha256(sha256_hex)
        allowed_arts = set(verified_grant["allowed_artifacts"])  # type: ignore[arg-type]
        with self._lock:
            found = self._artifacts_by_sha.get(sha256_hex)
            if found is None:
                raise HTTPHandoffError("NOT_FOUND", "artifact sha256 not found", status_code=404)
            ref, raw = found
            if ref.artifact_id not in allowed_arts:
                raise HTTPHandoffError(
                    "UNAUTHORIZED_CONTEXT",
                    f"artifact '{ref.artifact_id}' is not permitted by ContextGrant",
                    status_code=403,
                )
            return ref, raw


def sign_context_delta(
    *,
    vault_id: str,
    base_revision: int,
    updates: Mapping[str, str],
    proposer_keypair: PeerKeyPair,
) -> dict[str, object]:
    if not updates:
        raise ProtocolError("delta updates must be non-empty")
    body = {
        "base_revision": base_revision,
        "proposer": proposer_keypair.peer_id,
        "updates": {str(k): str(v) for k, v in sorted(updates.items())},
        "vault_id": vault_id,
    }
    sig = ed25519_sign(
        proposer_keypair.seed, CONTEXT_DELTA_DOMAIN + _canonical_utf8(body)
    ).hex()
    return {
        **body,
        "algorithm": "Ed25519",
        "key_id": proposer_keypair.key_id,
        "signature": sig,
    }


def verify_context_delta(
    delta: Mapping[str, object],
    *,
    expected_vault_id: str,
    expected_proposer: str,
    trusted_peer_keys: Mapping[str, Mapping[str, bytes]],
) -> dict[str, object]:
    req = {"vault_id", "base_revision", "proposer", "updates", "algorithm", "key_id", "signature"}
    if not isinstance(delta, Mapping) or set(delta.keys()) != req:
        raise HTTPHandoffError("INVALID_REQUEST", "invalid context delta envelope", status_code=400)
    if delta["vault_id"] != expected_vault_id or delta["proposer"] != expected_proposer:
        raise HTTPHandoffError("UNAUTHORIZED_CONTEXT", "delta vault/proposer mismatch", status_code=403)
    if delta["algorithm"] != "Ed25519" or type(delta["base_revision"]) is not int:
        raise HTTPHandoffError("INVALID_REQUEST", "invalid delta algorithm or base_revision", status_code=400)
    updates = delta["updates"]
    if not isinstance(updates, Mapping) or not updates:
        raise HTTPHandoffError("INVALID_REQUEST", "delta updates must be non-empty object", status_code=400)

    key_id = str(delta["key_id"])
    p_keys = trusted_peer_keys.get(expected_proposer)
    if not p_keys or key_id not in p_keys:
        raise HTTPHandoffError("UNAUTHORIZED", "unknown proposer key", status_code=401)
    unsigned = {
        "base_revision": delta["base_revision"],
        "proposer": delta["proposer"],
        "updates": {str(k): str(v) for k, v in sorted(updates.items())},
        "vault_id": delta["vault_id"],
    }
    try:
        sig_bytes = bytes.fromhex(str(delta["signature"]))
    except ValueError as exc:
        raise HTTPHandoffError("INVALID_REQUEST", "invalid delta hex signature", status_code=400) from exc
    if not ed25519_verify(
        p_keys[key_id], CONTEXT_DELTA_DOMAIN + _canonical_utf8(unsigned), sig_bytes
    ):
        raise HTTPHandoffError("PROOF_VERIFICATION_FAILED", "invalid delta signature", status_code=401)
    return unsigned


class SharedContextHTTPServer:
    """Stdlib HTTP server exposing Ed25519-authenticated, grant-scoped SharedContextVaults."""

    def __init__(
        self,
        vault: SharedContextVault,
        *,
        trusted_peer_keys: Mapping[str, Mapping[str, bytes]],
        host: str = "127.0.0.1",
        port: int = 0,
        clock: Callable[[], float] = time.time,
        replay_clock: Callable[[], float] = time.time,
        require_anti_replay: bool = True,
    ):
        self.vault = vault
        self.trusted_peer_keys = {
            peer: dict(kmap) for peer, kmap in trusted_peer_keys.items()
        }
        self.clock = clock
        self.require_anti_replay = require_anti_replay
        self._replay_guard = ReplayWindowGuard(clock=replay_clock)
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            disable_nagle_algorithm = True
            timeout = 10.0

            def do_GET(self) -> None:
                outer._dispatch(self, "GET")

            def do_POST(self) -> None:
                outer._dispatch(self, "POST")

            def log_message(self, fmt: str, *args: object) -> None:
                return None

        self._httpd = ThreadingHTTPServer((host, port), _Handler)
        self._httpd.daemon_threads = True
        b_host, b_port = self._httpd.server_address[:2]
        disp = "127.0.0.1" if b_host in ("0.0.0.0", "") else b_host
        self.base_url = f"http://{disp}:{b_port}"
        self._thread: threading.Thread | None = None

    def start(self) -> "SharedContextHTTPServer":
        if self._thread is None:
            self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
            self._thread.start()
        return self

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def __enter__(self) -> "SharedContextHTTPServer":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _send_bytes(
        self,
        handler: BaseHTTPRequestHandler,
        status: int,
        raw: bytes,
        content_type: str = "application/json; charset=utf-8",
    ) -> None:
        handler.send_response(status)
        handler.send_header(HEADER_PROFILE, PROFILE)
        handler.send_header(HEADER_VERSION, "1.0")
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        if raw:
            handler.wfile.write(raw)

    def _authenticate_and_authorize(
        self, handler: BaseHTTPRequestHandler, method: str, body: bytes
    ) -> tuple[str, dict[str, object]]:
        if handler.headers.get(HEADER_PROFILE) != PROFILE:
            raise HTTPHandoffError("UNSUPPORTED_VERSION", "missing or invalid profile", status_code=406)
        ver = handler.headers.get(HEADER_VERSION, "")
        if ver != "1.0":
            raise HTTPHandoffError("UNSUPPORTED_VERSION", "SharedContextVault requires version 1.0", status_code=406)

        ident = handler.headers.get(HEADER_IDENTITY, "")
        sig = handler.headers.get(HEADER_SIGNATURE, "")
        if not ident or not sig:
            raise HTTPHandoffError("UNAUTHORIZED", "missing Ed25519 request signature", status_code=401)
        try:
            caller_peer = verify_http_request_signature(
                identity_header=ident,
                signature_header=sig,
                method=method,
                path=handler.path,
                version=ver,
                body=body,
                trusted_peer_keys=self.trusted_peer_keys,
                timestamp_header=handler.headers.get(HEADER_TIMESTAMP),
                nonce_header=handler.headers.get(HEADER_NONCE),
                replay_guard=self._replay_guard,
                require_anti_replay=self.require_anti_replay,
            )
        except ProtocolError as exc:
            raise HTTPHandoffError("UNAUTHORIZED", str(exc), status_code=401) from exc

        grant_hdr = handler.headers.get(HEADER_CONTEXT_GRANT, "")
        grant_obj = decode_grant_header(grant_hdr)
        verified_grant = verify_context_grant(
            grant_obj,
            expected_vault_id=self.vault.vault_id,
            expected_grantee=caller_peer,
            trusted_issuer_keys={
                self.vault.owner_id: self.trusted_peer_keys.get(self.vault.owner_id, {})
            },
            revoked_grant_ids=self.vault.revoked_grants,
            now=self.clock(),
        )
        return caller_peer, verified_grant

    def _read_bounded_body(
        self, handler: BaseHTTPRequestHandler, method: str, max_bytes: int = LIMIT
    ) -> bytes:
        if handler.headers.get("Transfer-Encoding") is not None:
            handler.close_connection = True
            raise HTTPHandoffError(
                "LENGTH_REQUIRED",
                "chunked transfer encoding is rejected; explicit Content-Length required",
                status_code=411,
            )
        raw_len = handler.headers.get("Content-Length")
        if method in ("GET", "HEAD", "DELETE"):
            if raw_len not in (None, "0"):
                raise HTTPHandoffError("INVALID_REQUEST", "GET must not carry body", status_code=400)
            return b""
        if raw_len is None:
            raise HTTPHandoffError("LENGTH_REQUIRED", "Content-Length required", status_code=411)
        if not raw_len.isdigit():
            handler.close_connection = True
            raise HTTPHandoffError("INVALID_REQUEST", "invalid Content-Length", status_code=400)
        length = int(raw_len)
        if length <= 0:
            raise HTTPHandoffError("INVALID_REQUEST", "empty request body", status_code=400)
        if length > max_bytes:
            handler.close_connection = True
            raise HTTPHandoffError(
                "PAYLOAD_TOO_LARGE",
                f"payload length {length} exceeds limit {max_bytes}",
                status_code=413,
            )
        body = handler.rfile.read(length)
        if len(body) != length:
            handler.close_connection = True
            raise HTTPHandoffError("INVALID_REQUEST", "truncated request body", status_code=400)
        return body

    def _dispatch(self, handler: BaseHTTPRequestHandler, method: str) -> None:
        try:
            body = self._read_bounded_body(handler, method, max_bytes=LIMIT)
            caller, grant = self._authenticate_and_authorize(handler, method, body)

            parsed = urllib.parse.urlsplit(handler.path)
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
            vault_prefix = f"{CONTEXT_BASE_PATH}/{self.vault.vault_id}"

            if method == "GET" and parsed.path == f"{vault_prefix}/slice":
                since_raw = params.get("since_revision", ["0"])[0]
                if not since_raw.isdigit():
                    raise HTTPHandoffError("INVALID_REQUEST", "invalid since_revision", status_code=400)
                key_req = params.get("key")
                if key_req:
                    for k in key_req:
                        if not key_matches_allowlist(k, list(grant["allowed_keys"])):  # type: ignore[arg-type]
                            raise HTTPHandoffError(
                                "UNAUTHORIZED_CONTEXT",
                                f"key '{k}' is outside ContextGrant scope",
                                status_code=403,
                            )
                slice_doc = self.vault.read_scoped_slice(grant, since_revision=int(since_raw))
                if key_req:
                    wanted = set(key_req)
                    slice_doc["entries"] = {
                        k: v for k, v in slice_doc["entries"].items() if k in wanted  # type: ignore[union-attr]
                    }
                self._send_bytes(handler, 200, _canonical_utf8(slice_doc))
                return

            art_prefix = f"{vault_prefix}/artifacts/"
            if method == "GET" and parsed.path.startswith(art_prefix):
                sha_hex = parsed.path[len(art_prefix) :]
                ref, raw = self.vault.read_scoped_artifact(grant, sha_hex)
                self._send_bytes(handler, 200, raw, content_type=ref.media_type)
                return

            if method == "POST" and parsed.path == f"{vault_prefix}/deltas":
                if grant["access"] != "propose_delta":
                    raise HTTPHandoffError(
                        "UNAUTHORIZED_CONTEXT",
                        "ContextGrant is read-only and cannot propose deltas",
                        status_code=403,
                    )
                payload = load_strict_json(body)
                if not isinstance(payload, dict):
                    raise HTTPHandoffError("INVALID_REQUEST", "delta body must be object", status_code=400)
                verified_delta = verify_context_delta(
                    payload,
                    expected_vault_id=self.vault.vault_id,
                    expected_proposer=caller,
                    trusted_peer_keys=self.trusted_peer_keys,
                )
                updates: dict[str, str] = verified_delta["updates"]  # type: ignore[assignment]
                allowed_keys = list(grant["allowed_keys"])  # type: ignore[arg-type]
                for k in updates:
                    if not key_matches_allowlist(k, allowed_keys):
                        raise HTTPHandoffError(
                            "UNAUTHORIZED_CONTEXT",
                            f"proposed key '{k}' is outside ContextGrant scope",
                            status_code=403,
                        )
                new_rev = self.vault.update_entries(
                    updates,
                    author=caller,
                    expected_revision=int(verified_delta["base_revision"]),  # type: ignore[arg-type]
                )
                self._send_bytes(
                    handler,
                    200,
                    _canonical_utf8(
                        {
                            "accepted": True,
                            "revision": new_rev,
                            "state_hash": self.vault.state_hash,
                            "vault_id": self.vault.vault_id,
                        }
                    ),
                )
                return

            raise HTTPHandoffError("NOT_FOUND", "unknown SharedContext route", status_code=404)
        except HTTPHandoffError as err:
            self._send_bytes(
                handler,
                err.status_code,
                _canonical_utf8(
                    {
                        "error": {"code": err.error_code, "detail": err.detail},
                        "profile": PROFILE,
                        "version": "1.0",
                    }
                ),
            )
        except ProtocolError as err:
            self._send_bytes(
                handler,
                400,
                _canonical_utf8(
                    {
                        "error": {"code": "INVALID_REQUEST", "detail": str(err)},
                        "profile": PROFILE,
                        "version": "1.0",
                    }
                ),
            )


class SharedContextHTTPClient:
    """Peer client pulling authorized slices, incremental deltas, and verified SHA-256 artifacts."""

    def __init__(
        self,
        base_url: str,
        vault_id: str,
        *,
        keypair: PeerKeyPair,
        grant: Mapping[str, object],
        timeout: float = 10.0,
        allow_loopback: bool = True,
        allow_private: bool = True,
    ):
        from .network_guard import build_ssrf_safe_opener

        self.base_url = _check_endpoint_url(base_url)
        self.vault_id = _check_id(vault_id, "vault_id")
        self.keypair = keypair
        self.grant = dict(grant)
        self.grant_header = encode_grant_header(self.grant)
        self.timeout = timeout
        self._opener = build_ssrf_safe_opener(
            allow_loopback=allow_loopback, allow_private=allow_private
        )
        self.local_revision = 0
        self.local_entries: dict[str, str] = {}
        self.local_artifacts: dict[str, ArtifactRef] = {}
        self.wire_bytes_transferred = 0
        self.http_requests_made = 0

    def _request(self, method: str, path: str, body: bytes = b"") -> bytes:
        auth = sign_http_request(
            self.keypair, method=method, path=path, version="1.0", body=body
        )
        headers = {
            HEADER_PROFILE: PROFILE,
            HEADER_VERSION: "1.0",
            HEADER_CONTEXT_GRANT: self.grant_header,
            **auth,
        }
        if body:
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body if method == "POST" else None,
            headers=headers,
            method=method,
        )
        self.http_requests_made += 1
        self.wire_bytes_transferred += len(body)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
                self.wire_bytes_transferred += len(raw)
                return raw
        except urllib.error.HTTPError as err:
            raw_err = err.read()
            self.wire_bytes_transferred += len(raw_err)
            try:
                doc = json.loads(raw_err.decode("utf-8"))
                code = str(doc["error"]["code"])
                detail = str(doc["error"]["detail"])
            except Exception:  # noqa: BLE001
                code = f"HTTP_{err.code}"
                detail = raw_err.decode("utf-8", "replace")
            raise HTTPHandoffError(code, detail, status_code=err.code) from err

    def sync_delta(self, *, keys: Sequence[str] | None = None) -> dict[str, object]:
        """Pull only authorized changes since ``self.local_revision`` and merge locally."""
        q: list[tuple[str, str]] = [("since_revision", str(self.local_revision))]
        if keys:
            for k in keys:
                q.append(("key", k))
        path = f"{CONTEXT_BASE_PATH}/{self.vault_id}/slice?{urllib.parse.urlencode(q)}"
        raw = self._request("GET", path)
        doc = json.loads(raw.decode("utf-8"))
        for k, v in doc["entries"].items():
            self.local_entries[k] = v
        for aid, ref_str in doc["artifacts"].items():
            self.local_artifacts[aid] = ArtifactRef.parse(ref_str, max_bytes=16_777_216)
        self.local_revision = int(doc["revision"])
        return doc

    def fetch_artifact(self, artifact_id_or_ref: str | ArtifactRef) -> bytes:
        ref = (
            self.local_artifacts[artifact_id_or_ref]
            if isinstance(artifact_id_or_ref, str)
            else artifact_id_or_ref
        )
        path = f"{CONTEXT_BASE_PATH}/{self.vault_id}/artifacts/{ref.sha256}"
        raw = self._request("GET", path)
        if len(raw) != ref.size or hashlib.sha256(raw).hexdigest() != ref.sha256:
            raise HTTPHandoffError(
                "ARTIFACT_DIGEST_MISMATCH",
                "downloaded shared context artifact failed SHA-256 verification",
                status_code=400,
            )
        return raw

    def propose_delta(
        self, updates: Mapping[str, str], *, base_revision: int | None = None
    ) -> dict[str, object]:
        base_rev = self.local_revision if base_revision is None else base_revision
        signed = sign_context_delta(
            vault_id=self.vault_id,
            base_revision=base_rev,
            updates=updates,
            proposer_keypair=self.keypair,
        )
        path = f"{CONTEXT_BASE_PATH}/{self.vault_id}/deltas"
        raw = self._request("POST", path, _canonical_utf8(signed))
        doc = json.loads(raw.decode("utf-8"))
        for k, v in updates.items():
            self.local_entries[k] = v
        self.local_revision = int(doc["revision"])
        return doc
