"""V0.7 cryptographic peer identity binding, versioned context snapshots, and durable resumption.

Provides:
- Domain-separated Ed25519 HTTP request/frame authentication (using ``neuralclear.ed25519``)
- Hash-chained, fsynced append-only session & context snapshot journal (``ResumableSessionStore``)
- Crash-safe resumption across restarts for both initiator and responder without duplicate
  model execution, plus idempotent retry of an in-flight turn and stale-version rejection.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import threading
import time
from typing import Callable, Mapping

from .core import ProtocolError
from .crypto_accel import (
    public_key as ed25519_public_key,
    sign as ed25519_sign,
    verify as ed25519_verify,
)
from .handoff import Handoff
from .wire import ZERO_HASH, canonical

HEADER_IDENTITY = "X-NeuralClear-Identity"
HEADER_SIGNATURE = "X-NeuralClear-Signature"
HEADER_TIMESTAMP = "X-NeuralClear-Timestamp"
HEADER_NONCE = "X-NeuralClear-Nonce"
HEADER_EXPECTED_CTX_VERSION = "X-NeuralClear-If-Context-Version"

AUTH_DOMAIN = b"NeuralClear/handoff-auth/v1\n"
AUTH_V2_DOMAIN = b"NeuralClear/handoff-auth/v2\n"
SNAPSHOT_DOMAIN = b"NeuralClear/context-snapshot/v1\n"
SESSION_LOG_DOMAIN = b"NeuralClear/handoff-session-log/v1\n"


class ReplayWindowGuard:
    """Bounded, thread-safe timestamp skew & single-use nonce window preventing HTTP replay."""

    def __init__(
        self,
        *,
        max_skew_seconds: float = 30.0,
        max_entries: int = 16384,
        clock: Callable[[], float] = time.time,
    ):
        self.max_skew_seconds = float(max_skew_seconds)
        self.max_entries = int(max_entries)
        self.clock = clock
        self._lock = threading.Lock()
        self._seen: OrderedDict[tuple[str, str], float] = OrderedDict()

    def check_skew(self, timestamp_sec: int) -> float:
        now = float(self.clock())
        if abs(now - float(timestamp_sec)) > self.max_skew_seconds:
            raise ProtocolError("TIMESTAMP_SKEW_EXCEEDED: HTTP request timestamp outside allowed window")
        return now

    def admit_verified_nonce(self, peer_id: str, nonce: str, *, now: float | None = None) -> None:
        """Record (peer_id, nonce) ONLY after Ed25519 signature verification succeeds (anti-DoS)."""
        ts_now = float(self.clock()) if now is None else now
        cutoff = ts_now - (self.max_skew_seconds * 2.0 + 5.0)
        key = (peer_id, nonce)
        with self._lock:
            while self._seen:
                oldest_key, oldest_at = next(iter(self._seen.items()))
                if oldest_at < cutoff:
                    self._seen.popitem(last=False)
                else:
                    break
            if key in self._seen:
                raise ProtocolError("REPLAY_DETECTED: duplicate (peer, nonce) within active window")
            self._seen[key] = ts_now
            if len(self._seen) > self.max_entries:
                self._seen.popitem(last=False)


@dataclass(frozen=True)
class PeerKeyPair:
    """Ed25519 keypair bound to (peer_id, key_id) for cryptographic peer authentication."""

    peer_id: str
    key_id: str
    seed: bytes
    public: bytes

    @classmethod
    def from_seed(cls, peer_id: str, key_id: str, seed: bytes) -> "PeerKeyPair":
        if not isinstance(seed, bytes) or len(seed) != 32:
            raise ValueError("Ed25519 seed must be 32 raw bytes")
        return cls(
            peer_id=peer_id,
            key_id=key_id,
            seed=seed,
            public=ed25519_public_key(seed),
        )


def sign_http_request(
    keypair: PeerKeyPair,
    *,
    method: str,
    path: str,
    version: str,
    body: bytes = b"",
    include_replay_headers: bool | None = None,
    timestamp: int | None = None,
    nonce: str | None = None,
) -> dict[str, str]:
    """Produce Ed25519 authentication headers binding method, path, peer, version, body, and anti-replay."""
    body_hash = hashlib.sha256(body).hexdigest()
    use_v2 = (
        (version not in ("0.6", "0.7"))
        if include_replay_headers is None
        else bool(include_replay_headers)
    )
    if timestamp is not None or nonce is not None:
        use_v2 = True
    if use_v2:
        ts_val = int(time.time()) if timestamp is None else int(timestamp)
        nonce_val = secrets.token_hex(12) if nonce is None else str(nonce)
        envelope = {
            "body_sha256": body_hash,
            "key_id": keypair.key_id,
            "method": method.upper(),
            "nonce": nonce_val,
            "path": path,
            "peer": keypair.peer_id,
            "timestamp": ts_val,
            "version": version,
        }
        sig = ed25519_sign(keypair.seed, AUTH_V2_DOMAIN + canonical(envelope)).hex()
        return {
            HEADER_IDENTITY: f"{keypair.peer_id}:{keypair.key_id}",
            HEADER_SIGNATURE: sig,
            HEADER_TIMESTAMP: str(ts_val),
            HEADER_NONCE: nonce_val,
        }

    envelope_v1 = {
        "body_sha256": body_hash,
        "key_id": keypair.key_id,
        "method": method.upper(),
        "path": path,
        "peer": keypair.peer_id,
        "version": version,
    }
    sig_v1 = ed25519_sign(keypair.seed, AUTH_DOMAIN + canonical(envelope_v1)).hex()
    return {
        HEADER_IDENTITY: f"{keypair.peer_id}:{keypair.key_id}",
        HEADER_SIGNATURE: sig_v1,
    }


def verify_http_request_signature(
    *,
    identity_header: str,
    signature_header: str,
    method: str,
    path: str,
    version: str,
    body: bytes,
    trusted_peer_keys: Mapping[str, Mapping[str, bytes]],
    timestamp_header: str | None = None,
    nonce_header: str | None = None,
    replay_guard: ReplayWindowGuard | None = None,
    require_anti_replay: bool = False,
) -> str:
    """Verify Ed25519 request headers and optional timestamp+nonce anti-replay; return peer_id."""
    if ":" not in identity_header:
        raise ProtocolError("malformed X-NeuralClear-Identity header")
    peer_id, key_id = identity_header.split(":", 1)
    if not peer_id or not key_id:
        raise ProtocolError("empty peer_id or key_id in X-NeuralClear-Identity")
    peer_keys = trusted_peer_keys.get(peer_id)
    if not peer_keys or key_id not in peer_keys:
        raise ProtocolError("unknown peer or key_id")
    pub = peer_keys[key_id]
    if not isinstance(pub, bytes) or len(pub) != 32:
        raise ProtocolError("invalid configured Ed25519 public key")
    try:
        sig_bytes = bytes.fromhex(signature_header)
    except ValueError as exc:
        raise ProtocolError("invalid hex signature") from exc
    if len(sig_bytes) != 64 or sig_bytes.hex() != signature_header:
        raise ProtocolError("non-canonical signature hex")

    has_ts = bool(timestamp_header and timestamp_header.strip())
    has_nonce = bool(nonce_header and nonce_header.strip())
    if require_anti_replay and not (has_ts and has_nonce):
        raise ProtocolError("MISSING_REPLAY_HEADERS: X-NeuralClear-Timestamp and X-NeuralClear-Nonce required")
    if has_ts != has_nonce:
        raise ProtocolError("MALFORMED_REPLAY_HEADERS: both Timestamp and Nonce must be supplied together")

    if has_ts and has_nonce:
        assert timestamp_header is not None and nonce_header is not None
        ts_str = timestamp_header.strip()
        nonce_str = nonce_header.strip()
        if not ts_str.isdigit() or not (1 <= len(nonce_str) <= 128) or not all(33 <= ord(c) <= 126 for c in nonce_str):
            raise ProtocolError("MALFORMED_REPLAY_HEADERS: invalid timestamp or nonce format")
        ts_int = int(ts_str)
        verified_now: float | None = None
        if replay_guard is not None:
            verified_now = replay_guard.check_skew(ts_int)
        envelope_v2 = {
            "body_sha256": hashlib.sha256(body).hexdigest(),
            "key_id": key_id,
            "method": method.upper(),
            "nonce": nonce_str,
            "path": path,
            "peer": peer_id,
            "timestamp": ts_int,
            "version": version,
        }
        if not ed25519_verify(pub, AUTH_V2_DOMAIN + canonical(envelope_v2), sig_bytes):
            raise ProtocolError("Ed25519 v2 request signature verification failed")
        if replay_guard is not None:
            replay_guard.admit_verified_nonce(peer_id, nonce_str, now=verified_now)
        return peer_id

    envelope = {
        "body_sha256": hashlib.sha256(body).hexdigest(),
        "key_id": key_id,
        "method": method.upper(),
        "path": path,
        "peer": peer_id,
        "version": version,
    }
    if not ed25519_verify(pub, AUTH_DOMAIN + canonical(envelope), sig_bytes):
        raise ProtocolError("Ed25519 request signature verification failed")
    return peer_id


def compute_snapshot_hash(
    session_id: str,
    context_version: int,
    merged_context: Mapping[str, str],
) -> str:
    payload = json.dumps(
        {
            "session": session_id,
            "context_version": context_version,
            "context": dict(sorted(merged_context.items())),
        },
        ensure_ascii=False,
         sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(SNAPSHOT_DOMAIN + payload).hexdigest()


@dataclass(frozen=True)
class ContextSnapshot:
    """Immutable versioned context state with explicit delta and SHA-256 digest."""

    session: str
    version: int
    seq: int
    delta: dict[str, str]
    merged: dict[str, str]
    snapshot_hash: str

    def to_dict(self) -> dict[str, object]:
        return {
            "session": self.session,
            "version": self.version,
            "seq": self.seq,
            "delta": dict(self.delta),
            "merged": dict(self.merged),
            "snapshot_hash": self.snapshot_hash,
        }


@dataclass
class PersistedSessionRecord:
    """Reconstructed durable state of a collaboration session across process restarts."""

    session_id: str
    role: str  # "initiator" | "responder"
    local_agent: str
    peer_agent: str
    profile: str
    version: str
    capabilities: tuple[str, ...]
    modalities: tuple[str, ...]
    expires_at: float
    frames: list[bytes]
    snapshots: list[ContextSnapshot]
    cached_replies: dict[int, tuple[str, bytes]]  # inbound_seq -> (inbound_sha256, reply_bytes)
    revoked_artifacts: set[tuple[str, str]]  # (peer, artifact_id)
    closed_reason: str | None = None

    @property
    def context_version(self) -> int:
        return self.snapshots[-1].version if self.snapshots else 0

    @property
    def current_context(self) -> dict[str, str]:
        return dict(self.snapshots[-1].merged) if self.snapshots else {}

    def rebuild_handoff(self) -> Handoff:
        is_initiator = self.role == "initiator"
        h = Handoff(self.local_agent, self.peer_agent, initiator=is_initiator)
        h.session = self.session_id
        for raw in self.frames:
            msg = json.loads(raw.decode("utf-8"))
            if msg["from"] == self.local_agent:
                # Re-advance local sent frame deterministically while preserving exact session/seq.
                h._advance(raw, sending=True)
            else:
                h.receive(raw)
        return h


def _log_entry_hash(entry_without_hash: Mapping[str, object]) -> str:
    raw = json.dumps(
        entry_without_hash,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(SESSION_LOG_DOMAIN + raw).hexdigest()


class ResumableSessionStore:
    """Append-only, hash-chained, fsynced session & context journal supporting crash recovery."""

    def __init__(self, path: str | Path, *, clock: Callable[[], float] = time.time):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._lock = threading.RLock()
        self._fh = open(self.path, "a+b")
        try:
            fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self._fh.close()
            raise ProtocolError("session store is locked by another writer") from exc

        self._seq = 0
        self._head_hash = ZERO_HASH
        self._sessions: dict[str, PersistedSessionRecord] = {}
        try:
            self._replay()
        except Exception:
            self._fh.close()
            raise

    def close(self) -> None:
        with self._lock:
            if not self._fh.closed:
                self._fh.close()

    def __enter__(self) -> "ResumableSessionStore":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _replay(self) -> None:
        self._fh.seek(0)
        for raw_line in self._fh:
            if not raw_line.endswith(b"\n"):
                raise ProtocolError("truncated or incomplete session journal line")
            try:
                entry = json.loads(raw_line[:-1].decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError) as exc:
                raise ProtocolError("corrupted UTF-8 JSON in session journal") from exc
            required = {"seq", "previous", "at", "event", "session", "data", "hash"}
            if not isinstance(entry, dict) or set(entry) != required:
                raise ProtocolError("invalid session journal schema")
            if entry["seq"] != self._seq or entry["previous"] != self._head_hash:
                raise ProtocolError("session journal sequence or hash chain broken")
            body = {k: v for k, v in entry.items() if k != "hash"}
            if not hmac.compare_digest(_log_entry_hash(body), str(entry["hash"])):
                raise ProtocolError("session journal tamper detected")
            self._apply_event(str(entry["session"]), str(entry["event"]), entry["data"])
            self._head_hash = str(entry["hash"])
            self._seq += 1

    def _append(self, session_id: str, event: str, data: dict[str, object]) -> None:
        with self._lock:
            if self._fh.closed:
                raise ProtocolError("session store is closed")
            body: dict[str, object] = {
                "seq": self._seq,
                "previous": self._head_hash,
                "at": int(self._clock()),
                "event": event,
                "session": session_id,
                "data": data,
            }
            digest = _log_entry_hash(body)
            line = (
                json.dumps(
                    {**body, "hash": digest},
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
                + b"\n"
            )
            self._fh.write(line)
            self._fh.flush()
            os.fsync(self._fh.fileno())
            self._apply_event(session_id, event, data)
            self._head_hash = digest
            self._seq += 1

    def _apply_event(self, session_id: str, event: str, data: object) -> None:
        assert isinstance(data, dict)
        if event == "session_created":
            if session_id in self._sessions:
                raise ProtocolError("duplicate session_created in journal")
            self._sessions[session_id] = PersistedSessionRecord(
                session_id=session_id,
                role=str(data["role"]),
                local_agent=str(data["local_agent"]),
                peer_agent=str(data["peer_agent"]),
                profile=str(data["profile"]),
                version=str(data["version"]),
                capabilities=tuple(data["capabilities"]),  # type: ignore[arg-type]
                modalities=tuple(data["modalities"]),  # type: ignore[arg-type]
                expires_at=float(data["expires_at"]),
                frames=[],
                snapshots=[],
                cached_replies={},
                revoked_artifacts=set(),
            )
            return

        rec = self._sessions.get(session_id)
        if rec is None:
            raise ProtocolError(f"journal event for unknown session {session_id}")

        if event == "frame_recorded":
            raw_frame = str(data["frame"]).encode("utf-8")
            rec.frames.append(raw_frame)
            msg = json.loads(raw_frame.decode("utf-8"))
            if msg["context"]:
                merged = rec.current_context
                delta = dict(msg["context"])
                merged.update(delta)
                next_ver = rec.context_version + 1
                snap = ContextSnapshot(
                    session=session_id,
                    version=next_ver,
                    seq=int(msg["seq"]),
                    delta=delta,
                    merged=merged,
                    snapshot_hash=compute_snapshot_hash(session_id, next_ver, merged),
                )
                if data.get("snapshot_hash") and data["snapshot_hash"] != snap.snapshot_hash:
                    raise ProtocolError("context snapshot hash mismatch during replay")
                rec.snapshots.append(snap)
            if msg["kind"] in ("accept", "cancel"):
                rec.closed_reason = str(msg["kind"])
        elif event == "reply_cached":
            in_seq = int(data["inbound_seq"])  # type: ignore[arg-type]
            in_sha = str(data["inbound_sha256"])
            reply_bytes = str(data["reply_frame"]).encode("utf-8")
            rec.cached_replies[in_seq] = (in_sha, reply_bytes)
        elif event == "artifact_revoked":
            rec.revoked_artifacts.add((str(data["peer"]), str(data["artifact_id"])))
        elif event == "session_closed":
            rec.closed_reason = str(data["reason"])
        else:
            raise ProtocolError(f"unknown session journal event '{event}'")

    def record_session_created(
        self,
        *,
        session_id: str,
        role: str,
        local_agent: str,
        peer_agent: str,
        profile: str,
        version: str,
        capabilities: tuple[str, ...],
        modalities: tuple[str, ...],
        expires_at: float,
    ) -> PersistedSessionRecord:
        if role not in ("initiator", "responder"):
            raise ValueError("role must be initiator or responder")
        self._append(
            session_id,
            "session_created",
            {
                "role": role,
                "local_agent": local_agent,
                "peer_agent": peer_agent,
                "profile": profile,
                "version": version,
                "capabilities": list(capabilities),
                "modalities": list(modalities),
                "expires_at": float(expires_at),
            },
        )
        return self._sessions[session_id]

    def record_frame(self, session_id: str, frame: bytes) -> ContextSnapshot | None:
        with self._lock:
            rec = self._sessions[session_id]
            msg = json.loads(frame.decode("utf-8"))
            snap_hash: str | None = None
            if msg["context"]:
                merged = rec.current_context
                merged.update(msg["context"])
                snap_hash = compute_snapshot_hash(session_id, rec.context_version + 1, merged)
            self._append(
                session_id,
                "frame_recorded",
                {
                    "seq": int(msg["seq"]),
                    "frame": frame.decode("utf-8"),
                    "snapshot_hash": snap_hash,
                },
            )
            return rec.snapshots[-1] if msg["context"] else None

    def record_cached_reply(
        self, session_id: str, inbound_seq: int, inbound_frame: bytes, reply_frame: bytes
    ) -> None:
        in_sha = hashlib.sha256(inbound_frame).hexdigest()
        self._append(
            session_id,
            "reply_cached",
            {
                "inbound_seq": inbound_seq,
                "inbound_sha256": in_sha,
                "reply_frame": reply_frame.decode("utf-8"),
            },
        )

    def record_artifact_revoked(self, session_id: str, peer: str, artifact_id: str) -> None:
        self._append(
            session_id,
            "artifact_revoked",
            {"peer": peer, "artifact_id": artifact_id},
        )

    def record_closed(self, session_id: str, reason: str) -> None:
        self._append(session_id, "session_closed", {"reason": reason})

    def get(self, session_id: str) -> PersistedSessionRecord | None:
        with self._lock:
            return self._sessions.get(session_id)

    def all_sessions(self) -> dict[str, PersistedSessionRecord]:
        with self._lock:
            return dict(self._sessions)
