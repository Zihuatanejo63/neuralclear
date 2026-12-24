"""Opt-in transport adapters, discovery, negotiation, context guards, and V0.7 resumption.

Wraps ``neuralclear.handoff.Handoff`` without altering the underlying 8-field JSONL
turn state machine or any legacy ``server/app.py`` commercial routes.
No handoff transport operation creates quotes, charges credits, or releases escrow.
"""

from __future__ import annotations

from collections import deque
import concurrent.futures
from dataclasses import dataclass, field
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import threading
import time
from typing import BinaryIO, Callable, Iterable, Mapping, Protocol, Sequence
import urllib.error
import urllib.parse
import urllib.request

from .core import ProtocolError
from .handoff import Handoff, LIMIT, PROFILE
from .handoff_resumable import (
    ContextSnapshot,
    HEADER_EXPECTED_CTX_VERSION,
    HEADER_IDENTITY,
    HEADER_NONCE,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    PeerKeyPair,
    ReplayWindowGuard,
    ResumableSessionStore,
    compute_snapshot_hash,
    sign_http_request,
    verify_http_request_signature,
)
from .network_guard import assert_same_origin, assert_url_ssrf_safe, build_ssrf_safe_opener

TRANSPORT_VERSION = "0.6"
SUPPORTED_VERSIONS = ("0.6", "0.7", "1.0")
DISCOVERY_PATH = "/.well-known/neuralclear/handoff.json"
HANDOFF_BASE_PATH = "/neuralclear/handoff"
SESSIONS_PATH = f"{HANDOFF_BASE_PATH}/sessions"

HEADER_PROFILE = "X-NeuralClear-Profile"
HEADER_VERSION = "X-NeuralClear-Version"
HEADER_PREFER = "X-NeuralClear-Prefer"

DEFAULT_CAPABILITIES = (
    "turn.jsonl",
    "context.explicit",
    "artifact.sha256",
    "context.snapshot",
    "turn.async",
)
DEFAULT_MODALITIES = ("text/plain", "text/markdown", "application/json", "application/octet-stream")

_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MEDIA_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9.+-]{0,63}/[a-z0-9][a-z0-9.+-]{0,63}$")
_ARTIFACT_PREFIX = "nc-artifact:v1:"
_URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


class HTTPHandoffError(ProtocolError):
    """ProtocolError carrying a deterministic transport error code and HTTP status."""

    def __init__(self, error_code: str, message: str, *, status_code: int = 400):
        super().__init__(f"{error_code}: {message}")
        self.error_code = error_code
        self.detail = message
        self.status_code = status_code


def _check_id(value: object, label: str = "identifier") -> str:
    if (
        not isinstance(value, str)
        or value in (".", "..")
        or not _ID_RE.fullmatch(value)
    ):
        raise ProtocolError(f"invalid {label}")
    return value


def _check_sha256(value: object) -> str:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise ProtocolError("invalid sha256 digest")
    return value


def _check_media_type(value: object) -> str:
    if not isinstance(value, str) or not _MEDIA_TYPE_RE.fullmatch(value):
        raise ProtocolError("invalid media type")
    return value


def _check_endpoint_url(url: object) -> str:
    if not isinstance(url, str) or not url or len(url) > 512:
        raise ProtocolError("invalid endpoint URL")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ProtocolError("endpoint must use http or https with an explicit host")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ProtocolError("endpoint must not include credentials, query, or fragment")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ProtocolError("invalid endpoint port") from exc
    return url.rstrip("/")


_IJSON_MAX_SAFE_INT = 9_007_199_254_740_991
_MAX_JSON_DEPTH = 64


def _reject_duplicate_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ProtocolError("duplicate JSON field")
    return obj


def _reject_nonfinite(token: str) -> None:
    raise ProtocolError(f"non-finite JSON constant: {token}")


def _parse_safe_int(token: str) -> int:
    val = int(token)
    if val < -_IJSON_MAX_SAFE_INT or val > _IJSON_MAX_SAFE_INT:
        raise ProtocolError("JSON integer exceeds IEEE-754 MAX_SAFE_INTEGER (2^53-1)")
    return val


def _validate_ijson_tree(node: object, depth: int = 0) -> None:
    if depth > _MAX_JSON_DEPTH:
        raise ProtocolError("JSON nesting depth exceeds maximum (64)")
    if isinstance(node, str):
        if "\x00" in node:
            raise ProtocolError("NUL character forbidden in strict JSON string")
        try:
            node.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ProtocolError("unpaired UTF-16 surrogate forbidden in strict JSON") from exc
    elif isinstance(node, list):
        for item in node:
            _validate_ijson_tree(item, depth + 1)
    elif isinstance(node, dict):
        for k, v in node.items():
            _validate_ijson_tree(k, depth + 1)
            _validate_ijson_tree(v, depth + 1)


def load_strict_json(raw: bytes, *, max_bytes: int = LIMIT) -> object:
    if not isinstance(raw, (bytes, bytearray)) or len(raw) == 0 or len(raw) > max_bytes:
        raise ProtocolError("invalid JSON payload size")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ProtocolError("UTF-8 BOM is not permitted")
    try:
        text = bytes(raw).decode("utf-8")
        parsed = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_pairs,
            parse_constant=_reject_nonfinite,
            parse_int=_parse_safe_int,
        )
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ProtocolError("invalid UTF-8 JSON") from exc
    _validate_ijson_tree(parsed)
    return parsed


@dataclass(frozen=True)
class TransportLimits:
    """Explicit operational bounds advertised by an agent descriptor and enforced by code."""

    max_frame_bytes: int = LIMIT
    max_inline_context_bytes: int = 8192
    max_artifact_bytes: int = 1_048_576
    rate_limit_requests: int = 60
    rate_limit_window_seconds: int = 60
    session_ttl_seconds: int = 300
    turn_timeout_seconds: float = 30.0

    def validate(self) -> "TransportLimits":
        for name in (
            "max_frame_bytes",
            "max_inline_context_bytes",
            "max_artifact_bytes",
            "rate_limit_requests",
            "rate_limit_window_seconds",
            "session_ttl_seconds",
        ):
            val = getattr(self, name)
            if type(val) is not int or val <= 0:
                raise ProtocolError(f"invalid limit {name}")
        if self.max_frame_bytes > LIMIT:
            raise ProtocolError("max_frame_bytes cannot exceed Handoff LIMIT (65536)")
        if self.max_inline_context_bytes > self.max_frame_bytes:
            raise ProtocolError("max_inline_context_bytes cannot exceed max_frame_bytes")
        if (
            not isinstance(self.turn_timeout_seconds, (int, float))
            or isinstance(self.turn_timeout_seconds, bool)
            or self.turn_timeout_seconds <= 0
        ):
            raise ProtocolError("invalid limit turn_timeout_seconds")
        return self

    def to_dict(self) -> dict[str, int | float]:
        self.validate()
        timeout: int | float = (
            int(self.turn_timeout_seconds)
            if float(self.turn_timeout_seconds).is_integer()
            else float(self.turn_timeout_seconds)
        )
        return {
            "max_frame_bytes": self.max_frame_bytes,
            "max_inline_context_bytes": self.max_inline_context_bytes,
            "max_artifact_bytes": self.max_artifact_bytes,
            "rate_limit_requests": self.rate_limit_requests,
            "rate_limit_window_seconds": self.rate_limit_window_seconds,
            "session_ttl_seconds": self.session_ttl_seconds,
            "turn_timeout_seconds": timeout,
        }


@dataclass(frozen=True)
class ArtifactRef:
    """Content-addressed, URL-free reference to an explicitly authorized artifact."""

    artifact_id: str
    sha256: str
    size: int
    media_type: str = "application/octet-stream"

    def __post_init__(self) -> None:
        _check_id(self.artifact_id, "artifact_id")
        _check_sha256(self.sha256)
        if type(self.size) is not int or self.size <= 0:
            raise ProtocolError("artifact size must be a positive integer")
        _check_media_type(self.media_type)

    def to_context_value(self) -> str:
        return (
            f"{_ARTIFACT_PREFIX}id={self.artifact_id};"
            f"sha256={self.sha256};size={self.size};type={self.media_type}"
        )

    @classmethod
    def parse(cls, value: str, *, max_bytes: int = 1_048_576) -> "ArtifactRef":
        if not isinstance(value, str):
            raise ProtocolError("artifact reference must be a string")
        if _URL_SCHEME_RE.match(value) and not value.startswith(_ARTIFACT_PREFIX):
            raise ProtocolError("general URL references are forbidden in artifact context")
        if not value.startswith(_ARTIFACT_PREFIX):
            raise ProtocolError("invalid artifact reference prefix")
        body = value[len(_ARTIFACT_PREFIX) :]
        parts = body.split(";")
        if len(parts) != 4:
            raise ProtocolError("artifact reference must have exactly 4 fields")
        parsed: dict[str, str] = {}
        expected_order = ["id", "sha256", "size", "type"]
        for idx, part in enumerate(parts):
            if "=" not in part:
                raise ProtocolError("malformed artifact reference attribute")
            key, raw_val = part.split("=", 1)
            if key != expected_order[idx] or not raw_val:
                raise ProtocolError("unexpected artifact reference attribute order or key")
            parsed[key] = raw_val
        if not parsed["size"].isdigit():
            raise ProtocolError("invalid artifact size")
        size = int(parsed["size"])
        if size <= 0 or size > max_bytes:
            raise ProtocolError("artifact size out of allowed bounds")
        return cls(
            artifact_id=parsed["id"],
            sha256=parsed["sha256"],
            size=size,
            media_type=parsed["type"],
        )


def is_artifact_context_entry(key: str, value: str) -> bool:
    return key.startswith("artifact.") or value.startswith("nc-artifact:")


class ArtifactStore:
    """Bounded, content-addressed artifact store with session- and peer-scoped grants."""

    def __init__(self, *, max_artifact_bytes: int = 1_048_576):
        if type(max_artifact_bytes) is not int or max_artifact_bytes <= 0:
            raise ValueError("max_artifact_bytes must be a positive integer")
        self.max_artifact_bytes = max_artifact_bytes
        self._lock = threading.RLock()
        self._by_sha256: dict[str, tuple[ArtifactRef, bytes]] = {}
        self._by_id: dict[str, str] = {}
        self._session_grants: set[tuple[str, str, str]] = set()
        self._revoked_ids: set[tuple[str, str]] = set()

    def register(
        self,
        artifact_id: str,
        content: bytes,
        *,
        media_type: str = "application/octet-stream",
    ) -> ArtifactRef:
        _check_id(artifact_id, "artifact_id")
        _check_media_type(media_type)
        if not isinstance(content, (bytes, bytearray)) or len(content) == 0:
            raise ProtocolError("artifact content must be non-empty bytes")
        raw = bytes(content)
        if len(raw) > self.max_artifact_bytes:
            raise ProtocolError("artifact exceeds max_artifact_bytes")
        digest = hashlib.sha256(raw).hexdigest()
        ref = ArtifactRef(
            artifact_id=artifact_id,
            sha256=digest,
            size=len(raw),
            media_type=media_type,
        )
        with self._lock:
            existing_sha = self._by_id.get(artifact_id)
            if existing_sha is not None and existing_sha != digest:
                raise ProtocolError("artifact_id already bound to different content")
            self._by_id[artifact_id] = digest
            self._by_sha256[digest] = (ref, raw)
        return ref

    def put_verified(self, ref: ArtifactRef, content: bytes) -> None:
        raw = self.verify_bytes(ref, content)
        with self._lock:
            existing = self._by_sha256.get(ref.sha256)
            if existing is not None and existing[1] != raw:
                raise ProtocolError("conflicting artifact digest content")
            self._by_sha256[ref.sha256] = (ref, raw)
            self._by_id.setdefault(ref.artifact_id, ref.sha256)

    def verify_bytes(self, ref: ArtifactRef, content: bytes) -> bytes:
        if not isinstance(content, (bytes, bytearray)):
            raise ProtocolError("artifact payload must be bytes")
        raw = bytes(content)
        if len(raw) > self.max_artifact_bytes or len(raw) != ref.size:
            raise ProtocolError("artifact digest mismatch: byte length mismatch")
        actual = hashlib.sha256(raw).hexdigest()
        if not hmac.compare_digest(actual, ref.sha256):
            raise ProtocolError("artifact digest mismatch: sha256 mismatch")
        return raw

    def grant_session_access(self, session_id: str, peer: str, ref: ArtifactRef) -> None:
        _check_id(session_id, "session")
        _check_id(peer, "peer")
        with self._lock:
            if ref.sha256 not in self._by_sha256:
                raise ProtocolError(f"unknown artifact digest {ref.sha256}")
            if (peer, ref.artifact_id) in self._revoked_ids:
                raise ProtocolError(f"artifact {ref.artifact_id} is revoked for {peer}")
            self._session_grants.add((session_id, peer, ref.sha256))

    def revoke_peer_artifact(self, peer: str, artifact_id: str) -> None:
        _check_id(peer, "peer")
        _check_id(artifact_id, "artifact_id")
        with self._lock:
            self._revoked_ids.add((peer, artifact_id))
            sha = self._by_id.get(artifact_id)
            if sha is not None:
                self._session_grants = {
                    entry
                    for entry in self._session_grants
                    if not (entry[1] == peer and entry[2] == sha)
                }

    def revoke_session(self, session_id: str) -> None:
        with self._lock:
            self._session_grants = {
                entry for entry in self._session_grants if entry[0] != session_id
            }

    def get_for_peer(self, session_id: str, peer: str, sha256: str) -> tuple[ArtifactRef, bytes]:
        _check_id(session_id, "session")
        _check_id(peer, "peer")
        _check_sha256(sha256)
        with self._lock:
            if (session_id, peer, sha256) not in self._session_grants:
                raise HTTPHandoffError(
                    "UNAUTHORIZED_CONTEXT",
                    "artifact not authorized for this peer and session",
                    status_code=403,
                )
            record = self._by_sha256.get(sha256)
            if record is None:
                raise HTTPHandoffError("NOT_FOUND", "artifact not found", status_code=404)
            ref, raw = record
            if (peer, ref.artifact_id) in self._revoked_ids:
                raise HTTPHandoffError(
                    "UNAUTHORIZED_CONTEXT",
                    "artifact grant was revoked",
                    status_code=403,
                )
            return ref, raw

    def get_local(self, sha256: str) -> tuple[ArtifactRef, bytes] | None:
        with self._lock:
            return self._by_sha256.get(sha256)


class ContextPolicy:
    """Deterministic per-peer disclosure ACL. Natural-language claims never grant access."""

    def __init__(
        self,
        *,
        allowed_keys: Mapping[str, Iterable[str]] | None = None,
        allowed_artifacts: Mapping[str, Iterable[str]] | None = None,
        max_inline_context_bytes: int = 8192,
    ):
        if type(max_inline_context_bytes) is not int or max_inline_context_bytes <= 0:
            raise ValueError("max_inline_context_bytes must be a positive integer")
        self.max_inline_context_bytes = max_inline_context_bytes
        self._lock = threading.RLock()
        self._allowed_keys: dict[str, set[str]] = {}
        self._allowed_artifacts: dict[str, set[str]] = {}
        self._revoked_keys: dict[str, set[str]] = {}
        self._revoked_artifacts: dict[str, set[str]] = {}
        for peer, keys in (allowed_keys or {}).items():
            _check_id(peer, "peer")
            self._allowed_keys[peer] = {_check_id(k, "context key") for k in keys}
        for peer, ids in (allowed_artifacts or {}).items():
            _check_id(peer, "peer")
            self._allowed_artifacts[peer] = {_check_id(a, "artifact_id") for a in ids}

    def grant_keys(self, peer: str, keys: Iterable[str]) -> None:
        _check_id(peer, "peer")
        with self._lock:
            bucket = self._allowed_keys.setdefault(peer, set())
            revoked = self._revoked_keys.setdefault(peer, set())
            for key in keys:
                _check_id(key, "context key")
                bucket.add(key)
                revoked.discard(key)

    def revoke_key(self, peer: str, key: str) -> None:
        _check_id(peer, "peer")
        _check_id(key, "context key")
        with self._lock:
            self._revoked_keys.setdefault(peer, set()).add(key)

    def grant_artifacts(self, peer: str, artifact_ids: Iterable[str]) -> None:
        _check_id(peer, "peer")
        with self._lock:
            bucket = self._allowed_artifacts.setdefault(peer, set())
            revoked = self._revoked_artifacts.setdefault(peer, set())
            for artifact_id in artifact_ids:
                _check_id(artifact_id, "artifact_id")
                bucket.add(artifact_id)
                revoked.discard(artifact_id)

    def revoke_artifact(self, peer: str, artifact_id: str) -> None:
        _check_id(peer, "peer")
        _check_id(artifact_id, "artifact_id")
        with self._lock:
            self._revoked_artifacts.setdefault(peer, set()).add(artifact_id)

    def is_key_allowed(self, peer: str, key: str) -> bool:
        with self._lock:
            return (
                key in self._allowed_keys.get(peer, set())
                and key not in self._revoked_keys.get(peer, set())
            )

    def is_artifact_allowed(self, peer: str, artifact_id: str) -> bool:
        with self._lock:
            return (
                artifact_id in self._allowed_artifacts.get(peer, set())
                and artifact_id not in self._revoked_artifacts.get(peer, set())
            )

    def project(
        self,
        peer: str,
        source: Mapping[str, str],
        keys: Iterable[str],
    ) -> dict[str, str]:
        _check_id(peer, "peer")
        selected: dict[str, str] = {}
        for key in keys:
            _check_id(key, "context key")
            if not self.is_key_allowed(peer, key):
                raise HTTPHandoffError(
                    "UNAUTHORIZED_CONTEXT",
                    f"context key '{key}' is not authorized for peer '{peer}'",
                    status_code=403,
                )
            if key not in source:
                raise ProtocolError(f"missing context key '{key}'")
            selected[key] = source[key]
        self.enforce_outbound(peer, selected)
        return selected

    def enforce_outbound(
        self,
        peer: str,
        context: Mapping[str, str] | None,
        *,
        max_artifact_bytes: int = 1_048_576,
    ) -> list[ArtifactRef]:
        _check_id(peer, "peer")
        if not context:
            return []
        refs: list[ArtifactRef] = []
        inline_bytes = 0
        for key, value in context.items():
            _check_id(key, "context key")
            if not isinstance(value, str) or not value.strip():
                raise ProtocolError("context value must be non-empty string")
            if not self.is_key_allowed(peer, key):
                raise HTTPHandoffError(
                    "UNAUTHORIZED_CONTEXT",
                    f"context key '{key}' is not authorized for peer '{peer}'",
                    status_code=403,
                )
            if is_artifact_context_entry(key, value):
                ref = ArtifactRef.parse(value, max_bytes=max_artifact_bytes)
                if not self.is_artifact_allowed(peer, ref.artifact_id):
                    raise HTTPHandoffError(
                        "UNAUTHORIZED_CONTEXT",
                        f"artifact '{ref.artifact_id}' is not authorized for peer '{peer}'",
                        status_code=403,
                    )
                refs.append(ref)
            else:
                inline_bytes += len(value.encode("utf-8"))
                if inline_bytes > self.max_inline_context_bytes:
                    raise HTTPHandoffError(
                        "PAYLOAD_TOO_LARGE",
                        "inline context exceeds max_inline_context_bytes; use an ArtifactRef digest",
                        status_code=413,
                    )
        return refs


def validate_inbound_context(
    context: Mapping[str, str],
    *,
    limits: TransportLimits,
    allow_artifacts: bool = True,
) -> dict[str, ArtifactRef]:
    """Validate inbound context sizes and artifact reference syntax without fetching URLs."""
    refs: dict[str, ArtifactRef] = {}
    inline_bytes = 0
    for key, value in context.items():
        _check_id(key, "context key")
        if not isinstance(value, str) or not value.strip():
            raise ProtocolError("expected non-empty context string")
        if is_artifact_context_entry(key, value):
            if not allow_artifacts:
                raise HTTPHandoffError(
                    "UNSUPPORTED_CAPABILITY",
                    "artifact references were not negotiated for this session",
                    status_code=406,
                )
            refs[key] = ArtifactRef.parse(value, max_bytes=limits.max_artifact_bytes)
        else:
            inline_bytes += len(value.encode("utf-8"))
            if inline_bytes > limits.max_inline_context_bytes:
                raise HTTPHandoffError(
                    "PAYLOAD_TOO_LARGE",
                    "inbound inline context exceeds max_inline_context_bytes",
                    status_code=413,
                )
    return refs


def build_agent_descriptor(
    agent_id: str,
    endpoint: str,
    *,
    supported_versions: Sequence[str] = SUPPORTED_VERSIONS,
    capabilities: Sequence[str] = DEFAULT_CAPABILITIES,
    modalities: Sequence[str] = DEFAULT_MODALITIES,
    auth_schemes: Sequence[str] = ("bearer-peer-token",),
    limits: TransportLimits | None = None,
) -> dict[str, object]:
    """Build a discoverable handoff agent descriptor without implying public PKI trust."""
    _check_id(agent_id, "agent_id")
    clean_endpoint = _check_endpoint_url(endpoint)
    if not supported_versions:
        raise ValueError("at least one supported version is required")
    if not capabilities:
        raise ValueError("at least one capability is required")
    if not modalities:
        raise ValueError("at least one modality is required")
    if not auth_schemes:
        raise ValueError("at least one authentication scheme is required")
    effective_limits = (limits or TransportLimits()).validate()
    descriptor: dict[str, object] = {
        "descriptor_version": str(supported_versions[-1]),
        "experimental": True,
        "agent_id": agent_id,
        "endpoint": clean_endpoint,
        "supported_profiles": [
            {
                "profile": PROFILE,
                "versions": [str(v) for v in supported_versions],
                "capabilities": [_check_id(c, "capability") for c in capabilities],
            }
        ],
        "modalities": [_check_media_type(m) for m in modalities],
        "authentication": {
            "required": True,
            "schemes": [_check_id(s, "auth scheme") for s in auth_schemes],
            "peer_binding": "out-of-band-peer-credential-or-ed25519-key",
            "public_identity_verified": False,
            "trust_notice": (
                "An HTTP or HTTPS endpoint URL does not establish public agent or operator "
                "identity. Bind peer credentials or Ed25519 public keys out of band."
            ),
        },
        "limits": effective_limits.to_dict(),
    }
    return validate_agent_descriptor(descriptor)


_DESCRIPTOR_KEYS = {
    "descriptor_version",
    "experimental",
    "agent_id",
    "endpoint",
    "supported_profiles",
    "modalities",
    "authentication",
    "limits",
}
_AUTH_KEYS = {
    "required",
    "schemes",
    "peer_binding",
    "public_identity_verified",
    "trust_notice",
}
_LIMIT_KEYS = {
    "max_frame_bytes",
    "max_inline_context_bytes",
    "max_artifact_bytes",
    "rate_limit_requests",
    "rate_limit_window_seconds",
    "session_ttl_seconds",
    "turn_timeout_seconds",
}


def validate_agent_descriptor(doc: object) -> dict[str, object]:
    """Validate an agent descriptor and fail closed on unsupported/misleading trust claims."""
    if not isinstance(doc, dict) or set(doc) != _DESCRIPTOR_KEYS:
        raise ProtocolError("invalid agent descriptor envelope")
    if not isinstance(doc["descriptor_version"], str) or not doc["descriptor_version"].strip():
        raise ProtocolError("invalid descriptor_version")
    if doc["experimental"] is not True:
        raise ProtocolError("handoff descriptor must set experimental=true")
    _check_id(doc["agent_id"], "agent_id")
    _check_endpoint_url(doc["endpoint"])

    profiles = doc["supported_profiles"]
    if not isinstance(profiles, list) or not profiles:
        raise ProtocolError("supported_profiles must be a non-empty list")
    for entry in profiles:
        if not isinstance(entry, dict) or set(entry) != {"profile", "versions", "capabilities"}:
            raise ProtocolError("invalid supported_profiles entry")
        _check_id(entry["profile"], "profile")
        if (
            not isinstance(entry["versions"], list)
            or not entry["versions"]
            or not all(isinstance(v, str) and bool(v.strip()) for v in entry["versions"])
        ):
            raise ProtocolError("invalid profile versions list")
        if not isinstance(entry["capabilities"], list) or not entry["capabilities"]:
            raise ProtocolError("invalid profile capabilities list")
        for cap in entry["capabilities"]:
            _check_id(cap, "capability")

    modalities = doc["modalities"]
    if not isinstance(modalities, list) or not modalities:
        raise ProtocolError("modalities must be a non-empty list")
    for mod in modalities:
        _check_media_type(mod)

    auth = doc["authentication"]
    if not isinstance(auth, dict) or set(auth) != _AUTH_KEYS:
        raise ProtocolError("invalid authentication block in descriptor")
    if auth["required"] is not True:
        raise ProtocolError("network handoff transport requires authentication.required=true")
    if auth["public_identity_verified"] is not False:
        raise ProtocolError("descriptor must not claim public_identity_verified=true")
    if not isinstance(auth["schemes"], list) or not auth["schemes"]:
        raise ProtocolError("authentication.schemes must be non-empty")
    for scheme in auth["schemes"]:
        _check_id(scheme, "auth scheme")
    if not isinstance(auth["peer_binding"], str) or not auth["peer_binding"].strip():
        raise ProtocolError("invalid peer_binding")
    if not isinstance(auth["trust_notice"], str) or not auth["trust_notice"].strip():
        raise ProtocolError("invalid trust_notice")

    limits_raw = doc["limits"]
    if not isinstance(limits_raw, dict) or set(limits_raw) != _LIMIT_KEYS:
        raise ProtocolError("invalid limits block in descriptor")
    TransportLimits(
        max_frame_bytes=limits_raw["max_frame_bytes"],  # type: ignore[arg-type]
        max_inline_context_bytes=limits_raw["max_inline_context_bytes"],  # type: ignore[arg-type]
        max_artifact_bytes=limits_raw["max_artifact_bytes"],  # type: ignore[arg-type]
        rate_limit_requests=limits_raw["rate_limit_requests"],  # type: ignore[arg-type]
        rate_limit_window_seconds=limits_raw["rate_limit_window_seconds"],  # type: ignore[arg-type]
        session_ttl_seconds=limits_raw["session_ttl_seconds"],  # type: ignore[arg-type]
        turn_timeout_seconds=limits_raw["turn_timeout_seconds"],  # type: ignore[arg-type]
    ).validate()
    return doc


def negotiate_profile(
    descriptor: Mapping[str, object],
    *,
    profile: str = PROFILE,
    version: str = TRANSPORT_VERSION,
    capabilities: Sequence[str] = ("turn.jsonl", "context.explicit"),
    modalities: Sequence[str] = ("text/plain",),
) -> dict[str, object]:
    """Deterministically negotiate profile, exact version, capabilities, and modalities."""
    validate_agent_descriptor(dict(descriptor))
    if not isinstance(profile, str) or not isinstance(version, str) or not version.strip():
        raise HTTPHandoffError(
            "UNSUPPORTED_VERSION", "profile and version must be non-empty strings", status_code=406
        )
    matched_entry: dict[str, object] | None = None
    for entry in descriptor["supported_profiles"]:  # type: ignore[index]
        if entry["profile"] == profile:
            matched_entry = entry
            break
    if matched_entry is None or version not in matched_entry["versions"]:  # type: ignore[operator]
        raise HTTPHandoffError(
            "UNSUPPORTED_VERSION",
            f"unsupported profile/version '{profile}@{version}'; downgrade refused",
            status_code=406,
        )
    supported_caps = set(matched_entry["capabilities"])  # type: ignore[arg-type]
    requested_caps = [_check_id(c, "capability") for c in capabilities]
    if not requested_caps or not set(requested_caps).issubset(supported_caps):
        raise HTTPHandoffError(
            "UNSUPPORTED_CAPABILITY",
            "requested capabilities are not supported by peer",
            status_code=406,
        )
    supported_mods = set(descriptor["modalities"])  # type: ignore[arg-type]
    requested_mods = [_check_media_type(m) for m in modalities]
    if not requested_mods or not set(requested_mods).issubset(supported_mods):
        raise HTTPHandoffError(
            "UNSUPPORTED_CAPABILITY",
            "requested modalities are not supported by peer",
            status_code=406,
        )
    return {
        "profile": profile,
        "version": version,
        "capabilities": requested_caps,
        "modalities": requested_mods,
    }


class HandoffTransport(Protocol):
    """Minimal byte-frame transport adapter around Handoff."""

    def send_frame(self, frame: bytes) -> None: ...

    def receive_frame(self) -> bytes: ...

    def close(self) -> None: ...


class PipeHandoffTransport:
    """Bounded stdio/pipe transport adapter preserving V0.5 local process behavior."""

    def __init__(self, incoming: BinaryIO, outgoing: BinaryIO, *, max_frame_bytes: int = LIMIT):
        if type(max_frame_bytes) is not int or not (1 <= max_frame_bytes <= LIMIT):
            raise ValueError("invalid max_frame_bytes")
        self.incoming = incoming
        self.outgoing = outgoing
        self.max_frame_bytes = max_frame_bytes

    def send_frame(self, frame: bytes) -> None:
        if not isinstance(frame, bytes) or len(frame) > self.max_frame_bytes or not frame.endswith(b"\n"):
            raise ProtocolError("invalid frame size or delimiter")
        self.outgoing.write(frame)
        self.outgoing.flush()

    def receive_frame(self) -> bytes:
        frame = self.incoming.readline(self.max_frame_bytes + 1)
        if not frame:
            raise ProtocolError("peer disconnected before completion")
        if len(frame) > self.max_frame_bytes:
            raise ProtocolError("invalid frame size or delimiter")
        return frame

    def close(self) -> None:
        return None


class HandoffChannel:
    """Combines Handoff state validation, optional ContextPolicy, and a HandoffTransport."""

    def __init__(
        self,
        handoff: Handoff,
        transport: HandoffTransport,
        *,
        context_policy: ContextPolicy | None = None,
        max_artifact_bytes: int = 1_048_576,
    ):
        self.handoff = handoff
        self.transport = transport
        self.context_policy = context_policy
        self.max_artifact_bytes = max_artifact_bytes

    def send(self, kind: str, text: str, *, context: dict[str, str] | None = None) -> bytes:
        if self.context_policy is not None and context:
            self.context_policy.enforce_outbound(
                self.handoff.peer, context, max_artifact_bytes=self.max_artifact_bytes
            )
        frame = self.handoff.send(kind, text, context=context)
        self.transport.send_frame(frame)
        return frame

    def receive(self) -> dict[str, object]:
        frame = self.transport.receive_frame()
        return self.handoff.receive(frame)

    def close(self) -> None:
        self.transport.close()


class _SlidingWindowRateLimiter:
    def __init__(
        self,
        max_requests: int,
        window_seconds: int,
        *,
        clock: Callable[[], float] = time.time,
    ):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        now = float(self.clock())
        cutoff = now - self.window_seconds
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                return False
            q.append(now)
            return True


@dataclass(frozen=True)
class RemotePeerConfig:
    """Out-of-band trust configuration for fetching artifacts from a known peer endpoint."""

    endpoint: str
    bearer_token: str | None = None
    keypair: PeerKeyPair | None = None

    def __post_init__(self) -> None:
        _check_endpoint_url(self.endpoint)
        has_token = isinstance(self.bearer_token, str) and bool(self.bearer_token.strip())
        if not has_token and self.keypair is None:
            raise ValueError("either bearer_token or keypair is required")


@dataclass
class ServerSessionView:
    """Read-only view plus verified artifact resolver exposed to a responder turn handler."""

    session: str
    initiator: str
    responder: str
    profile: str
    version: str
    capabilities: tuple[str, ...]
    modalities: tuple[str, ...]
    context: dict[str, str]
    context_version: int
    artifact_refs: dict[str, ArtifactRef]
    _resolve_artifact: Callable[[ArtifactRef], bytes] = field(repr=False)

    def read_artifact(self, key_or_ref: str | ArtifactRef) -> bytes:
        ref = self.artifact_refs[key_or_ref] if isinstance(key_or_ref, str) else key_or_ref
        return self._resolve_artifact(ref)


@dataclass
class _AsyncPendingTurn:
    expected_seq: int
    inbound_seq: int
    inbound_frame: bytes
    started_at: float
    future: concurrent.futures.Future[tuple[str, str, dict[str, str] | None] | None]
    finalized_frame: bytes | None = None


@dataclass
class _ServerSession:
    session_id: str
    initiator: str
    responder: str
    profile: str
    version: str
    capabilities: tuple[str, ...]
    modalities: tuple[str, ...]
    handoff: Handoff
    expires_at: float
    lock: threading.Lock = field(default_factory=threading.Lock)
    accumulated_context: dict[str, str] = field(default_factory=dict)
    context_version: int = 0
    latest_snapshot_hash: str | None = None
    snapshots: list[ContextSnapshot] = field(default_factory=list)
    artifact_refs: dict[str, ArtifactRef] = field(default_factory=dict)
    cached_replies: dict[int, tuple[str, bytes]] = field(default_factory=dict)
    pending_async: _AsyncPendingTurn | None = None
    closed_reason: str | None = None

    @property
    def is_terminal(self) -> bool:
        return self.closed_reason is not None or self.handoff.kind in ("accept", "cancel")


TurnHandler = Callable[
    [ServerSessionView, dict[str, object]],
    tuple[str, str, dict[str, str] | None] | None,
]


def _no_proxy_opener() -> urllib.request.OpenerDirector:
    return build_ssrf_safe_opener()


class HTTPHandoffServer:
    """Opt-in stdlib HTTP transport server for Handoff v1 (V0.6–V1.2)."""

    def __init__(
        self,
        agent_id: str,
        *,
        peer_credentials: Mapping[str, str] | None = None,
        peer_public_keys: Mapping[str, Mapping[str, bytes]] | None = None,
        turn_handler: TurnHandler | None = None,
        host: str = "127.0.0.1",
        port: int = 0,
        public_endpoint: str | None = None,
        supported_versions: Sequence[str] = SUPPORTED_VERSIONS,
        capabilities: Sequence[str] = DEFAULT_CAPABILITIES,
        modalities: Sequence[str] = DEFAULT_MODALITIES,
        limits: TransportLimits | None = None,
        context_policy: ContextPolicy | None = None,
        artifact_store: ArtifactStore | None = None,
        session_store: ResumableSessionStore | None = None,
        remote_peers: Mapping[str, RemotePeerConfig] | None = None,
        clock: Callable[[], float] = time.time,
        replay_clock: Callable[[], float] = time.time,
        require_anti_replay: bool = False,
    ):
        self.agent_id = _check_id(agent_id, "agent_id")
        if not peer_credentials and not peer_public_keys:
            raise ValueError("explicit peer_credentials or peer_public_keys required")
        self._peer_credentials: dict[str, str] = {}
        for peer, secret in (peer_credentials or {}).items():
            _check_id(peer, "peer")
            if peer == self.agent_id:
                raise ValueError("peer_credentials must not bind server agent_id to itself")
            if not isinstance(secret, str) or len(secret.strip()) < 8:
                raise ValueError(f"peer credential for '{peer}' must be at least 8 characters")
            self._peer_credentials[peer] = secret

        self._peer_public_keys: dict[str, dict[str, bytes]] = {}
        for peer, key_map in (peer_public_keys or {}).items():
            _check_id(peer, "peer")
            if peer == self.agent_id:
                raise ValueError("peer_public_keys must not bind server agent_id to itself")
            if not key_map:
                raise ValueError(f"empty key map for peer '{peer}'")
            self._peer_public_keys[peer] = {}
            for kid, pub in key_map.items():
                _check_id(kid, "key_id")
                if not isinstance(pub, bytes) or len(pub) != 32:
                    raise ValueError(f"Ed25519 public key for '{peer}:{kid}' must be 32 bytes")
                self._peer_public_keys[peer][kid] = pub

        self.limits = (limits or TransportLimits()).validate()
        self.supported_versions = tuple(str(v) for v in supported_versions)
        self.capabilities = tuple(_check_id(c, "capability") for c in capabilities)
        self.modalities = tuple(_check_media_type(m) for m in modalities)
        self.turn_handler = turn_handler
        self.context_policy = context_policy
        self.artifact_store = artifact_store or ArtifactStore(
            max_artifact_bytes=self.limits.max_artifact_bytes
        )
        self.session_store = session_store
        self.remote_peers = dict(remote_peers or {})
        self.clock = clock
        self.require_anti_replay = require_anti_replay
        self._replay_guard = ReplayWindowGuard(clock=replay_clock)

        self._rate_limiter = _SlidingWindowRateLimiter(
            self.limits.rate_limit_requests,
            self.limits.rate_limit_window_seconds,
            clock=clock,
        )
        self._sessions_lock = threading.Lock()
        self._sessions: dict[str, _ServerSession] = {}
        self._seen_session_ids: set[str] = set()
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=4)

        if self.session_store is not None:
            self._restore_persisted_sessions()

        auth_schemes: list[str] = []
        if self._peer_credentials:
            auth_schemes.append("bearer-peer-token")
        if self._peer_public_keys:
            auth_schemes.append("ed25519-request-v1")

        outer = self

        class _Handler(BaseHTTPRequestHandler):
            disable_nagle_algorithm = True
            timeout = 15.0

            def do_GET(self) -> None:
                outer._dispatch(self, "GET")

            def do_POST(self) -> None:
                outer._dispatch(self, "POST")

            def do_PUT(self) -> None:
                outer._dispatch(self, "PUT")

            def do_DELETE(self) -> None:
                outer._dispatch(self, "DELETE")

            def log_message(self, format: str, *args: object) -> None:
                return None

        self._httpd = ThreadingHTTPServer((host, port), _Handler)
        self._httpd.daemon_threads = True
        bound_host, bound_port = self._httpd.server_address[:2]
        display_host = "127.0.0.1" if bound_host in ("0.0.0.0", "") else bound_host
        self.base_url = f"http://{display_host}:{bound_port}"
        self.endpoint = _check_endpoint_url(
            public_endpoint or f"{self.base_url}{HANDOFF_BASE_PATH}"
        )
        self.descriptor = build_agent_descriptor(
            self.agent_id,
            self.endpoint,
            supported_versions=self.supported_versions,
            capabilities=self.capabilities,
            modalities=self.modalities,
            auth_schemes=tuple(auth_schemes),
            limits=self.limits,
        )
        self._thread: threading.Thread | None = None

    def _restore_persisted_sessions(self) -> None:
        assert self.session_store is not None
        for sid, rec in self.session_store.all_sessions().items():
            if rec.local_agent != self.agent_id:
                continue
            self._seen_session_ids.add(sid)
            handoff = rec.rebuild_handoff()
            initiator = rec.local_agent if rec.role == "initiator" else rec.peer_agent
            responder = rec.peer_agent if rec.role == "initiator" else rec.local_agent
            merged = rec.current_context
            refs: dict[str, ArtifactRef] = {}
            for k, v in merged.items():
                if is_artifact_context_entry(k, v):
                    refs[k] = ArtifactRef.parse(v, max_bytes=self.limits.max_artifact_bytes)
            for peer_id, art_id in rec.revoked_artifacts:
                self.artifact_store.revoke_peer_artifact(peer_id, art_id)
                if self.context_policy is not None:
                    self.context_policy.revoke_artifact(peer_id, art_id)
            self._sessions[sid] = _ServerSession(
                session_id=sid,
                initiator=initiator,
                responder=responder,
                profile=rec.profile,
                version=rec.version,
                capabilities=rec.capabilities,
                modalities=rec.modalities,
                handoff=handoff,
                expires_at=rec.expires_at,
                accumulated_context=merged,
                context_version=rec.context_version,
                latest_snapshot_hash=(
                    rec.snapshots[-1].snapshot_hash if rec.snapshots else None
                ),
                snapshots=list(rec.snapshots),
                artifact_refs=refs,
                cached_replies=dict(rec.cached_replies),
                closed_reason=rec.closed_reason,
            )

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    def start_in_background(self) -> "HTTPHandoffServer":
        if self._thread is None:
            self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
            self._thread.start()
        return self

    def serve_forever(self) -> None:
        self._httpd.serve_forever()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
        self._executor.shutdown(wait=False, cancel_futures=True)

    def __enter__(self) -> "HTTPHandoffServer":
        return self.start_in_background()

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def revoke_session_artifact(self, session_id: str, peer: str, artifact_id: str) -> None:
        """Revoke an artifact grant both in memory and in the durable session journal."""
        if self.context_policy is not None:
            self.context_policy.revoke_artifact(peer, artifact_id)
        self.artifact_store.revoke_peer_artifact(peer, artifact_id)
        if self.session_store is not None and self.session_store.get(session_id) is not None:
            self.session_store.record_artifact_revoked(session_id, peer, artifact_id)

    def register_session_for_peer_artifacts(
        self, session_id: str, peer: str, refs: Iterable[ArtifactRef]
    ) -> None:
        """Grant a peer read access to specific artifacts on this server for an active session."""
        _check_id(session_id, "session")
        _check_id(peer, "peer")
        if self.context_policy is not None:
            for ref in refs:
                if not self.context_policy.is_artifact_allowed(peer, ref.artifact_id):
                    raise HTTPHandoffError(
                        "UNAUTHORIZED_CONTEXT",
                        f"artifact '{ref.artifact_id}' is not authorized for '{peer}'",
                        status_code=403,
                    )
        with self._sessions_lock:
            if session_id not in self._sessions:
                handoff = Handoff(self.agent_id, peer, initiator=True)
                handoff.session = session_id
                expires_at = float(self.clock()) + self.limits.session_ttl_seconds
                self._sessions[session_id] = _ServerSession(
                    session_id=session_id,
                    initiator=self.agent_id,
                    responder=peer,
                    profile=PROFILE,
                    version=self.supported_versions[0],
                    capabilities=self.capabilities,
                    modalities=self.modalities,
                    handoff=handoff,
                    expires_at=expires_at,
                )
        for ref in refs:
            self.artifact_store.grant_session_access(session_id, peer, ref)

    def _authenticate_and_read_body(
        self,
        handler: BaseHTTPRequestHandler,
        method: str,
        path: str,
    ) -> tuple[str, bytes]:
        is_artifact_put = method == "PUT" and "/artifacts/" in path
        max_bytes = (
            self.limits.max_artifact_bytes if is_artifact_put else self.limits.max_frame_bytes
        )
        auth_header = handler.headers.get("Authorization", "")
        id_header = handler.headers.get(HEADER_IDENTITY, "")
        sig_header = handler.headers.get(HEADER_SIGNATURE, "")

        if auth_header.startswith("Bearer "):
            provided = auth_header[len("Bearer ") :].strip()
            if not provided:
                raise HTTPHandoffError("UNAUTHORIZED", "empty Bearer credential", status_code=401)
            matched_peer: str | None = None
            for peer, expected in self._peer_credentials.items():
                if hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
                    matched_peer = peer
            if matched_peer is None:
                raise HTTPHandoffError("UNAUTHORIZED", "invalid peer credential", status_code=401)
            body = self._read_bounded_body(handler, max_bytes) if method in ("POST", "PUT") else b""
            return matched_peer, body

        if id_header and sig_header:
            ver = handler.headers.get(HEADER_VERSION, "")
            body = self._read_bounded_body(handler, max_bytes) if method in ("POST", "PUT") else b""
            try:
                peer = verify_http_request_signature(
                    identity_header=id_header,
                    signature_header=sig_header,
                    method=method,
                    path=path,
                    version=ver,
                    body=body,
                    trusted_peer_keys=self._peer_public_keys,
                    timestamp_header=handler.headers.get(HEADER_TIMESTAMP),
                    nonce_header=handler.headers.get(HEADER_NONCE),
                    replay_guard=self._replay_guard,
                    require_anti_replay=self.require_anti_replay,
                )
            except ProtocolError as exc:
                raise HTTPHandoffError("UNAUTHORIZED", str(exc), status_code=401) from exc
            return peer, body

        raise HTTPHandoffError(
            "UNAUTHORIZED", "missing Bearer or Ed25519 identity credentials", status_code=401
        )

    def _check_version_headers(
        self,
        handler: BaseHTTPRequestHandler,
        *,
        expected_profile: str = PROFILE,
        expected_version: str | None = None,
    ) -> tuple[str, str]:
        prof = handler.headers.get(HEADER_PROFILE)
        ver = handler.headers.get(HEADER_VERSION)
        if not prof or not ver:
            raise HTTPHandoffError(
                "UNSUPPORTED_VERSION",
                "missing X-NeuralClear-Profile or X-NeuralClear-Version header",
                status_code=406,
            )
        if prof != expected_profile:
            raise HTTPHandoffError(
                "UNSUPPORTED_VERSION",
                f"unsupported profile '{prof}'",
                status_code=406,
            )
        if expected_version is not None:
            if ver != expected_version:
                raise HTTPHandoffError(
                    "UNSUPPORTED_VERSION",
                    f"session bound to version '{expected_version}', got '{ver}'",
                    status_code=406,
                )
        elif ver not in self.supported_versions:
            raise HTTPHandoffError(
                "UNSUPPORTED_VERSION",
                f"unsupported version '{ver}'; supported={list(self.supported_versions)}",
                status_code=406,
            )
        return prof, ver

    def _read_bounded_body(self, handler: BaseHTTPRequestHandler, max_bytes: int) -> bytes:
        if handler.headers.get("Transfer-Encoding") is not None:
            raise HTTPHandoffError(
                "LENGTH_REQUIRED",
                "chunked transfer encoding is rejected; explicit Content-Length required",
                status_code=411,
            )
        raw_len = handler.headers.get("Content-Length")
        if raw_len is None:
            raise HTTPHandoffError("LENGTH_REQUIRED", "Content-Length required", status_code=411)
        if not raw_len.isdigit():
            raise HTTPHandoffError("INVALID_REQUEST", "invalid Content-Length", status_code=400)
        length = int(raw_len)
        if length <= 0:
            raise HTTPHandoffError("INVALID_REQUEST", "empty request body", status_code=400)
        if length > max_bytes:
            raise HTTPHandoffError(
                "PAYLOAD_TOO_LARGE",
                f"payload length {length} exceeds limit {max_bytes}",
                status_code=413,
            )
        body = handler.rfile.read(length)
        if len(body) != length:
            raise HTTPHandoffError("INVALID_REQUEST", "truncated request body", status_code=400)
        return body

    def _send_json(
        self,
        handler: BaseHTTPRequestHandler,
        status: int,
        payload: Mapping[str, object],
        *,
        version: str | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(raw)))
        handler.send_header(HEADER_PROFILE, PROFILE)
        handler.send_header(HEADER_VERSION, version or self.supported_versions[0])
        for k, v in (extra_headers or {}).items():
            handler.send_header(k, v)
        handler.end_headers()
        handler.wfile.write(raw)

    def _send_bytes(
        self,
        handler: BaseHTTPRequestHandler,
        status: int,
        raw: bytes,
        *,
        content_type: str,
        version: str,
        extra_headers: Mapping[str, str] | None = None,
    ) -> None:
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(raw)))
        handler.send_header(HEADER_PROFILE, PROFILE)
        handler.send_header(HEADER_VERSION, version)
        for k, v in (extra_headers or {}).items():
            handler.send_header(k, v)
        handler.end_headers()
        handler.wfile.write(raw)

    def _send_error(self, handler: BaseHTTPRequestHandler, exc: HTTPHandoffError) -> None:
        extra = {"Retry-After": "1"} if exc.status_code == 429 else None
        self._send_json(
            handler,
            exc.status_code,
            {
                "error": {"code": exc.error_code, "message": exc.detail},
                "profile": PROFILE,
                "version": self.supported_versions[0],
            },
            extra_headers=extra,
        )

    def _dispatch(self, handler: BaseHTTPRequestHandler, method: str) -> None:
        try:
            parsed = urllib.parse.urlsplit(handler.path)
            if parsed.query:
                raise HTTPHandoffError(
                    "INVALID_REQUEST", "query parameters are not permitted", status_code=400
                )
            path = parsed.path

            if path == DISCOVERY_PATH:
                if method != "GET":
                    raise HTTPHandoffError(
                        "METHOD_NOT_ALLOWED", "GET required for discovery", status_code=405
                    )
                ip_key = f"ip:{handler.client_address[0]}"
                if not self._rate_limiter.allow(ip_key):
                    raise HTTPHandoffError(
                        "RATE_LIMITED", "discovery rate limit exceeded", status_code=429
                    )
                self._send_json(handler, 200, self.descriptor)
                return

            caller_peer, raw_body = self._authenticate_and_read_body(handler, method, path)
            if not self._rate_limiter.allow(f"peer:{caller_peer}"):
                raise HTTPHandoffError("RATE_LIMITED", "peer rate limit exceeded", status_code=429)

            if path == SESSIONS_PATH:
                if method != "POST":
                    raise HTTPHandoffError(
                        "METHOD_NOT_ALLOWED", "POST required to negotiate session", status_code=405
                    )
                self._handle_create_session(handler, caller_peer, raw_body)
                return

            if path.startswith(SESSIONS_PATH + "/"):
                rest = path[len(SESSIONS_PATH) + 1 :].split("/")
                session_id = _check_id(rest[0], "session")
                if len(rest) == 1 and method == "GET":
                    self._handle_get_session(handler, caller_peer, session_id)
                    return
                if len(rest) == 2 and rest[1] == "frames" and method == "POST":
                    self._handle_post_frame(handler, caller_peer, session_id, raw_body)
                    return
                if len(rest) == 3 and rest[1] == "frames" and method == "GET":
                    if not rest[2].isdigit():
                        raise HTTPHandoffError("INVALID_REQUEST", "invalid seq", status_code=400)
                    self._handle_poll_frame(handler, caller_peer, session_id, int(rest[2]))
                    return
                if len(rest) == 2 and rest[1] == "cancel" and method == "POST":
                    self._handle_cancel_session(handler, caller_peer, session_id, raw_body)
                    return
                if len(rest) == 3 and rest[1] == "artifacts":
                    sha256 = _check_sha256(rest[2])
                    if method == "PUT":
                        self._handle_put_artifact(handler, caller_peer, session_id, sha256, raw_body)
                        return
                    if method == "GET":
                        self._handle_get_artifact(handler, caller_peer, session_id, sha256)
                        return
                    raise HTTPHandoffError(
                        "METHOD_NOT_ALLOWED", "PUT or GET required for artifacts", status_code=405
                    )
                if len(rest) in (1, 2):
                    raise HTTPHandoffError(
                        "METHOD_NOT_ALLOWED", "unsupported method on session resource", status_code=405
                    )

            raise HTTPHandoffError("NOT_FOUND", "unknown handoff endpoint", status_code=404)
        except HTTPHandoffError as exc:
            self._send_error(handler, exc)
        except ProtocolError as exc:
            code = "ARTIFACT_DIGEST_MISMATCH" if "digest mismatch" in str(exc) else "INVALID_REQUEST"
            self._send_error(handler, HTTPHandoffError(code, str(exc), status_code=400))

    def _get_active_session(
        self,
        handler: BaseHTTPRequestHandler,
        caller_peer: str,
        session_id: str,
        *,
        allow_responder_peer: bool = False,
        allow_closed: bool = False,
    ) -> _ServerSession:
        with self._sessions_lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise HTTPHandoffError("NOT_FOUND", "unknown session", status_code=404)
        self._check_version_headers(
            handler, expected_profile=session.profile, expected_version=session.version
        )
        permitted_peers = (
            {session.initiator, session.responder}
            if allow_responder_peer
            else {session.initiator}
        )
        if caller_peer not in permitted_peers:
            raise HTTPHandoffError(
                "FORBIDDEN_PEER",
                "authenticated peer is not bound to this session operation",
                status_code=403,
            )
        if float(self.clock()) >= session.expires_at:
            with session.lock:
                if session.closed_reason is None:
                    session.closed_reason = "expired"
                    self.artifact_store.revoke_session(session_id)
                    if self.session_store is not None:
                        self.session_store.record_closed(session_id, "expired")
            raise HTTPHandoffError("SESSION_EXPIRED", "session has expired", status_code=410)
        if not allow_closed and session.closed_reason is not None:
            raise HTTPHandoffError(
                "SESSION_CLOSED",
                f"session is closed ({session.closed_reason})",
                status_code=409,
            )
        return session

    def _handle_create_session(
        self, handler: BaseHTTPRequestHandler, caller_peer: str, raw: bytes
    ) -> None:
        if self.turn_handler is None:
            raise HTTPHandoffError(
                "UNSUPPORTED_CAPABILITY",
                "this endpoint does not accept inbound handoff sessions",
                status_code=406,
            )
        hdr_profile, hdr_version = self._check_version_headers(handler)
        body = load_strict_json(raw, max_bytes=self.limits.max_frame_bytes)
        expected_fields = {
            "profile",
            "version",
            "session",
            "initiator",
            "responder",
            "capabilities",
            "modalities",
        }
        if not isinstance(body, dict) or set(body) != expected_fields:
            raise HTTPHandoffError(
                "INVALID_REQUEST", "invalid session negotiation payload", status_code=400
            )
        if body["profile"] != hdr_profile or body["version"] != hdr_version:
            raise HTTPHandoffError(
                "UNSUPPORTED_VERSION",
                "header and body profile/version mismatch",
                status_code=406,
            )
        initiator = _check_id(body["initiator"], "initiator")
        responder = _check_id(body["responder"], "responder")
        session_id = _check_id(body["session"], "session")
        if initiator != caller_peer:
            raise HTTPHandoffError(
                "FORBIDDEN_PEER",
                "authenticated peer does not match declared initiator",
                status_code=403,
            )
        if responder != self.agent_id:
            raise HTTPHandoffError(
                "FORBIDDEN_PEER",
                "responder does not match server agent_id",
                status_code=403,
            )
        if not isinstance(body["capabilities"], list) or not isinstance(body["modalities"], list):
            raise HTTPHandoffError(
                "INVALID_REQUEST", "capabilities and modalities must be lists", status_code=400
            )
        negotiated = negotiate_profile(
            self.descriptor,
            profile=str(body["profile"]),
            version=str(body["version"]),
            capabilities=body["capabilities"],
            modalities=body["modalities"],
        )

        with self._sessions_lock:
            if session_id in self._seen_session_ids:
                raise HTTPHandoffError(
                    "SESSION_CONFLICT", "session identifier already used", status_code=409
                )
            handoff = Handoff(self.agent_id, initiator, initiator=False)
            handoff.session = session_id
            expires_at = float(self.clock()) + self.limits.session_ttl_seconds
            session = _ServerSession(
                session_id=session_id,
                initiator=initiator,
                responder=self.agent_id,
                profile=str(negotiated["profile"]),
                version=str(negotiated["version"]),
                capabilities=tuple(negotiated["capabilities"]),  # type: ignore[arg-type]
                modalities=tuple(negotiated["modalities"]),  # type: ignore[arg-type]
                handoff=handoff,
                expires_at=expires_at,
            )
            if self.session_store is not None:
                self.session_store.record_session_created(
                    session_id=session_id,
                    role="responder",
                    local_agent=self.agent_id,
                    peer_agent=initiator,
                    profile=session.profile,
                    version=session.version,
                    capabilities=session.capabilities,
                    modalities=session.modalities,
                    expires_at=expires_at,
                )
            self._seen_session_ids.add(session_id)
            self._sessions[session_id] = session

        self._send_json(
            handler,
            201,
            {
                "session": session_id,
                "profile": session.profile,
                "version": session.version,
                "initiator": session.initiator,
                "responder": session.responder,
                "capabilities": list(session.capabilities),
                "modalities": list(session.modalities),
                "expires_at": int(expires_at),
                "limits": self.limits.to_dict(),
            },
            version=session.version,
        )

    def _handle_get_session(
        self, handler: BaseHTTPRequestHandler, caller_peer: str, session_id: str
    ) -> None:
        session = self._get_active_session(
            handler, caller_peer, session_id, allow_responder_peer=True, allow_closed=True
        )
        with session.lock:
            self._send_json(
                handler,
                200,
                {
                    "session": session.session_id,
                    "initiator": session.initiator,
                    "responder": session.responder,
                    "seq": session.handoff.seq,
                    "last_kind": session.handoff.kind,
                    "responder_turn": session.handoff.my_turn,
                    "context_version": session.context_version,
                    "latest_snapshot_hash": session.latest_snapshot_hash,
                    "terminal": session.is_terminal,
                    "closed_reason": session.closed_reason,
                    "expires_at": int(session.expires_at),
                },
                version=session.version,
            )

    def _resolve_session_artifact(self, session: _ServerSession, ref: ArtifactRef) -> bytes:
        local = self.artifact_store.get_local(ref.sha256)
        if local is not None:
            return self.artifact_store.verify_bytes(ref, local[1])
        peer_cfg = self.remote_peers.get(session.initiator)
        if peer_cfg is None:
            raise HTTPHandoffError(
                "NOT_FOUND",
                f"artifact {ref.sha256} was neither staged nor available via configured peer",
                status_code=404,
            )
        artifact_url = f"{peer_cfg.endpoint}/sessions/{session.session_id}/artifacts/{ref.sha256}"
        parsed_url = urllib.parse.urlsplit(artifact_url)
        headers: dict[str, str] = {
            HEADER_PROFILE: session.profile,
            HEADER_VERSION: session.version,
        }
        if peer_cfg.keypair is not None:
            headers.update(
                sign_http_request(
                    peer_cfg.keypair,
                    method="GET",
                    path=parsed_url.path,
                    version=session.version,
                )
            )
        else:
            headers["Authorization"] = f"Bearer {peer_cfg.bearer_token}"
        req = urllib.request.Request(artifact_url, method="GET", headers=headers)
        try:
            with _no_proxy_opener().open(req, timeout=self.limits.turn_timeout_seconds) as resp:
                raw = resp.read(self.limits.max_artifact_bytes + 1)
        except urllib.error.HTTPError as exc:
            err_body = exc.read(4096)
            code = "UNAUTHORIZED_CONTEXT" if exc.code == 403 else "ARTIFACT_FETCH_FAILED"
            detail = f"peer artifact fetch failed with status {exc.code}"
            try:
                parsed = json.loads(err_body.decode("utf-8"))
                code = parsed.get("error", {}).get("code", code)
                detail = parsed.get("error", {}).get("message", detail)
            except Exception:
                pass
            raise HTTPHandoffError(code, detail, status_code=exc.code) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise HTTPHandoffError(
                "TURN_TIMEOUT", f"artifact fetch error: {exc}", status_code=504
            ) from exc
        verified = self.artifact_store.verify_bytes(ref, raw)
        self.artifact_store.put_verified(ref, verified)
        return verified

    def _classify_frame_error(self, exc: ProtocolError) -> HTTPHandoffError:
        text = str(exc)
        if "out of order or replayed" in text:
            return HTTPHandoffError("REPLAY_OR_SEQUENCE_ERROR", text, status_code=409)
        if "wrong peer or turn" in text or "invalid transition" in text:
            return HTTPHandoffError("INVALID_TURN_TRANSITION", text, status_code=409)
        if "session mismatch" in text:
            return HTTPHandoffError("FORBIDDEN_PEER", text, status_code=403)
        if "invalid frame size" in text and "delimiter" not in text:
            return HTTPHandoffError("PAYLOAD_TOO_LARGE", text, status_code=413)
        return HTTPHandoffError("INVALID_FRAME", text, status_code=400)

    def _finalize_reply_locked(
        self,
        session: _ServerSession,
        inbound_seq: int,
        inbound_frame: bytes,
        reply_spec: tuple[str, str, dict[str, str] | None] | None,
    ) -> bytes:
        if session.closed_reason is not None:
            raise HTTPHandoffError(
                "SESSION_CLOSED", f"session closed ({session.closed_reason})", status_code=409
            )
        if reply_spec is None:
            raise HTTPHandoffError(
                "INVALID_TURN_TRANSITION", "responder produced no reply turn", status_code=409
            )
        reply_kind, reply_text, reply_ctx = reply_spec
        if self.context_policy is not None and reply_ctx:
            disclosed = self.context_policy.enforce_outbound(
                session.initiator, reply_ctx, max_artifact_bytes=self.limits.max_artifact_bytes
            )
            for ref in disclosed:
                self.artifact_store.grant_session_access(session.session_id, session.initiator, ref)

        reply_frame = session.handoff.send(reply_kind, reply_text, context=reply_ctx)
        in_sha = hashlib.sha256(inbound_frame).hexdigest()
        session.cached_replies[inbound_seq] = (in_sha, reply_frame)
        if self.session_store is not None:
            self.session_store.record_frame(session.session_id, reply_frame)
            self.session_store.record_cached_reply(
                session.session_id, inbound_seq, inbound_frame, reply_frame
            )
        if reply_kind == "cancel":
            session.closed_reason = "cancel"
            self.artifact_store.revoke_session(session.session_id)
        return reply_frame

    def _handle_post_frame(
        self,
        handler: BaseHTTPRequestHandler,
        caller_peer: str,
        session_id: str,
        raw_frame: bytes,
    ) -> None:
        session = self._get_active_session(handler, caller_peer, session_id, allow_closed=True)

        with session.lock:
            if float(self.clock()) >= session.expires_at:
                if session.closed_reason is None:
                    session.closed_reason = "expired"
                    self.artifact_store.revoke_session(session_id)
                    if self.session_store is not None:
                        self.session_store.record_closed(session_id, "expired")
                raise HTTPHandoffError("SESSION_EXPIRED", "session has expired", status_code=410)

            if session.is_terminal:
                raise HTTPHandoffError(
                    "SESSION_CLOSED", "session is already terminal", status_code=409
                )

            try:
                if not raw_frame.endswith(b"\n") or b"\n" in raw_frame[:-1] or b"\r" in raw_frame:
                    raise ProtocolError("invalid frame delimiter")
                preview = load_strict_json(raw_frame[:-1], max_bytes=self.limits.max_frame_bytes)
            except ProtocolError as exc:
                raise self._classify_frame_error(exc) from exc

            # Explicit idempotent retry for V0.7+ dropped-response recovery:
            # allowed only on the immediately preceding turn with X-NeuralClear-Retry: idempotent.
            if (
                session.version != "0.6"
                and handler.headers.get("X-NeuralClear-Retry") == "idempotent"
                and isinstance(preview, dict)
                and type(preview.get("seq")) is int
            ):
                in_seq = preview["seq"]
                if in_seq == session.handoff.seq - 1 and in_seq in session.cached_replies:
                    cached_sha, cached_reply = session.cached_replies[in_seq]
                    actual_sha = hashlib.sha256(raw_frame).hexdigest()
                    if hmac.compare_digest(cached_sha, actual_sha):
                        self._send_bytes(
                            handler,
                            200,
                            cached_reply,
                            content_type="application/x-ndjson; charset=utf-8",
                            version=session.version,
                            extra_headers={"X-NeuralClear-Replayed-Cache": "true"},
                        )
                        return
                    raise HTTPHandoffError(
                        "REPLAY_OR_SEQUENCE_ERROR",
                        "conflicting payload for already-processed sequence number",
                        status_code=409,
                    )

            if_ctx_ver = handler.headers.get(HEADER_EXPECTED_CTX_VERSION)
            if if_ctx_ver is not None:
                if not if_ctx_ver.isdigit():
                    raise HTTPHandoffError(
                        "INVALID_REQUEST", "invalid X-NeuralClear-If-Context-Version", status_code=400
                    )
                if int(if_ctx_ver) != session.context_version:
                    raise HTTPHandoffError(
                        "STALE_CONTEXT_VERSION",
                        f"expected context_version {if_ctx_ver}, current is {session.context_version}",
                        status_code=409,
                    )

            if isinstance(preview, dict) and isinstance(preview.get("context"), dict):
                inbound_refs = validate_inbound_context(
                    preview["context"],
                    limits=self.limits,
                    allow_artifacts="artifact.sha256" in session.capabilities,
                )
            else:
                inbound_refs = {}

            try:
                msg = session.handoff.receive(raw_frame)
            except ProtocolError as exc:
                raise self._classify_frame_error(exc) from exc

            if msg["context"]:
                delta = dict(msg["context"])
                for k, v in delta.items():
                    if k in inbound_refs:
                        session.artifact_refs[k] = inbound_refs[k]
                    session.accumulated_context[k] = v
                session.context_version += 1
                snap_hash = compute_snapshot_hash(
                    session_id, session.context_version, session.accumulated_context
                )
                session.latest_snapshot_hash = snap_hash
                session.snapshots.append(
                    ContextSnapshot(
                        session=session_id,
                        version=session.context_version,
                        seq=int(msg["seq"]),
                        delta=delta,
                        merged=dict(session.accumulated_context),
                        snapshot_hash=snap_hash,
                    )
                )

            if self.session_store is not None:
                self.session_store.record_frame(session_id, raw_frame)

            if msg["kind"] in ("accept", "cancel"):
                session.closed_reason = str(msg["kind"])
                self.artifact_store.revoke_session(session_id)
                self._send_json(
                    handler,
                    200,
                    {
                        "session": session_id,
                        "seq": session.handoff.seq,
                        "context_version": session.context_version,
                        "status": msg["kind"],
                        "terminal": True,
                    },
                    version=session.version,
                    extra_headers={"X-NeuralClear-Terminal": "true"},
                )
                return

            assert self.turn_handler is not None
            view = ServerSessionView(
                session=session.session_id,
                initiator=session.initiator,
                responder=session.responder,
                profile=session.profile,
                version=session.version,
                capabilities=session.capabilities,
                modalities=session.modalities,
                context=dict(session.accumulated_context),
                context_version=session.context_version,
                artifact_refs=dict(session.artifact_refs),
                _resolve_artifact=lambda r: self._resolve_session_artifact(session, r),
            )

            prefer_async = handler.headers.get(HEADER_PREFER) == "respond-async"
            if prefer_async:
                if "turn.async" not in session.capabilities:
                    raise HTTPHandoffError(
                        "UNSUPPORTED_CAPABILITY",
                        "turn.async was not negotiated for this session",
                        status_code=406,
                    )
                fut = self._executor.submit(self.turn_handler, view, msg)
                session.pending_async = _AsyncPendingTurn(
                    expected_seq=int(msg["seq"]) + 1,
                    inbound_seq=int(msg["seq"]),
                    inbound_frame=raw_frame,
                    started_at=float(self.clock()),
                    future=fut,
                )
                self._send_json(
                    handler,
                    202,
                    {
                        "session": session_id,
                        "inbound_seq": msg["seq"],
                        "expected_reply_seq": int(msg["seq"]) + 1,
                        "context_version": session.context_version,
                        "status": "pending",
                    },
                    version=session.version,
                )
                return

            future = self._executor.submit(self.turn_handler, view, msg)
            try:
                reply_spec = future.result(timeout=self.limits.turn_timeout_seconds)
            except concurrent.futures.TimeoutError as exc:
                session.closed_reason = "timeout"
                self.artifact_store.revoke_session(session_id)
                if self.session_store is not None:
                    self.session_store.record_closed(session_id, "timeout")
                raise HTTPHandoffError(
                    "TURN_TIMEOUT", "responder turn exceeded turn_timeout_seconds", status_code=504
                ) from exc

            reply_frame = self._finalize_reply_locked(
                session, int(msg["seq"]), raw_frame, reply_spec
            )
            self._send_bytes(
                handler,
                200,
                reply_frame,
                content_type="application/x-ndjson; charset=utf-8",
                version=session.version,
                extra_headers=(
                    {"X-NeuralClear-Terminal": "true"} if session.is_terminal else None
                ),
            )

    def _handle_poll_frame(
        self,
        handler: BaseHTTPRequestHandler,
        caller_peer: str,
        session_id: str,
        expected_seq: int,
    ) -> None:
        session = self._get_active_session(handler, caller_peer, session_id, allow_closed=True)
        with session.lock:
            pending = session.pending_async
            if pending is not None and pending.expected_seq == expected_seq:
                if pending.finalized_frame is not None:
                    self._send_bytes(
                        handler,
                        200,
                        pending.finalized_frame,
                        content_type="application/x-ndjson; charset=utf-8",
                        version=session.version,
                    )
                    return
                if not pending.future.done():
                    elapsed = float(self.clock()) - pending.started_at
                    if elapsed > self.limits.turn_timeout_seconds:
                        session.closed_reason = "timeout"
                        self.artifact_store.revoke_session(session_id)
                        if self.session_store is not None:
                            self.session_store.record_closed(session_id, "timeout")
                        raise HTTPHandoffError(
                            "TURN_TIMEOUT", "async turn exceeded timeout", status_code=504
                        )
                    self._send_json(
                        handler,
                        202,
                        {
                            "session": session_id,
                            "expected_reply_seq": expected_seq,
                            "status": "pending",
                        },
                        version=session.version,
                    )
                    return
                reply_spec = pending.future.result()
                reply_frame = self._finalize_reply_locked(
                    session, pending.inbound_seq, pending.inbound_frame, reply_spec
                )
                pending.finalized_frame = reply_frame
                self._send_bytes(
                    handler,
                    200,
                    reply_frame,
                    content_type="application/x-ndjson; charset=utf-8",
                    version=session.version,
                )
                return

            inbound_seq = expected_seq - 1
            if inbound_seq in session.cached_replies:
                _, reply_frame = session.cached_replies[inbound_seq]
                self._send_bytes(
                    handler,
                    200,
                    reply_frame,
                    content_type="application/x-ndjson; charset=utf-8",
                    version=session.version,
                )
                return

            raise HTTPHandoffError("NOT_FOUND", "requested frame sequence not found", status_code=404)

    def _handle_cancel_session(
        self,
        handler: BaseHTTPRequestHandler,
        caller_peer: str,
        session_id: str,
        raw: bytes,
    ) -> None:
        session = self._get_active_session(
            handler, caller_peer, session_id, allow_responder_peer=True, allow_closed=True
        )
        body = load_strict_json(raw, max_bytes=self.limits.max_frame_bytes)
        if not isinstance(body, dict) or set(body) != {"reason"}:
            raise HTTPHandoffError(
                "INVALID_REQUEST", "cancel payload must contain only 'reason'", status_code=400
            )
        reason = body["reason"]
        if not isinstance(reason, str) or not reason.strip():
            raise HTTPHandoffError("INVALID_REQUEST", "non-empty cancel reason required", status_code=400)

        with session.lock:
            if session.closed_reason is None:
                session.closed_reason = "cancelled"
                self.artifact_store.revoke_session(session_id)
                if self.session_store is not None:
                    self.session_store.record_closed(session_id, "cancelled")
            self._send_json(
                handler,
                200,
                {
                    "session": session.session_id,
                    "status": "cancelled",
                    "terminal": True,
                    "seq": session.handoff.seq,
                },
                version=session.version,
                extra_headers={"X-NeuralClear-Terminal": "true"},
            )

    def _handle_put_artifact(
        self,
        handler: BaseHTTPRequestHandler,
        caller_peer: str,
        session_id: str,
        sha256: str,
        raw: bytes,
    ) -> None:
        session = self._get_active_session(handler, caller_peer, session_id)
        if "artifact.sha256" not in session.capabilities:
            raise HTTPHandoffError(
                "UNSUPPORTED_CAPABILITY",
                "artifact.sha256 capability was not negotiated",
                status_code=406,
            )
        artifact_id = _check_id(handler.headers.get("X-NeuralClear-Artifact-Id"), "artifact_id")
        media_type = _check_media_type(
            handler.headers.get("Content-Type", "application/octet-stream").split(";", 1)[0].strip()
        )
        ref = ArtifactRef(
            artifact_id=artifact_id,
            sha256=sha256,
            size=len(raw),
            media_type=media_type,
        )
        try:
            self.artifact_store.put_verified(ref, raw)
        except ProtocolError as exc:
            raise HTTPHandoffError("ARTIFACT_DIGEST_MISMATCH", str(exc), status_code=400) from exc
        self._send_json(
            handler,
            201,
            {
                "artifact_id": ref.artifact_id,
                "sha256": ref.sha256,
                "size": ref.size,
                "media_type": ref.media_type,
            },
            version=session.version,
        )

    def _handle_get_artifact(
        self,
        handler: BaseHTTPRequestHandler,
        caller_peer: str,
        session_id: str,
        sha256: str,
    ) -> None:
        session = self._get_active_session(
            handler, caller_peer, session_id, allow_responder_peer=True
        )
        ref, raw = self.artifact_store.get_for_peer(session_id, caller_peer, sha256)
        self._send_bytes(
            handler,
            200,
            raw,
            content_type=ref.media_type,
            version=session.version,
            extra_headers={"X-NeuralClear-Artifact-Sha256": ref.sha256},
        )


class HTTPHandoffClient:
    """Opt-in stdlib HTTP initiator client and HandoffTransport adapter (V0.6 & V0.7)."""

    def __init__(
        self,
        local_agent_id: str,
        base_or_endpoint_url: str,
        *,
        bearer_token: str | None = None,
        keypair: PeerKeyPair | None = None,
        version: str = TRANSPORT_VERSION,
        capabilities: Sequence[str] = ("turn.jsonl", "context.explicit"),
        modalities: Sequence[str] = ("text/plain",),
        context_policy: ContextPolicy | None = None,
        artifact_store: ArtifactStore | None = None,
        session_store: ResumableSessionStore | None = None,
        local_artifact_server: HTTPHandoffServer | None = None,
        timeout: float = 30.0,
        auto_retry_on_drop: bool = False,
        max_retries: int = 2,
        allow_loopback: bool = True,
        allow_private: bool = True,
        dns_resolver: Callable[[str, int], list[tuple[object, ...]]] | None = None,
    ):
        self.local_agent_id = _check_id(local_agent_id, "local_agent_id")
        clean_url = _check_endpoint_url(base_or_endpoint_url)
        if clean_url.endswith(HANDOFF_BASE_PATH):
            self.origin_url = clean_url[: -len(HANDOFF_BASE_PATH)]
            self.endpoint_url = clean_url
        else:
            self.origin_url = clean_url
            self.endpoint_url = f"{clean_url}{HANDOFF_BASE_PATH}"
        has_token = isinstance(bearer_token, str) and bool(bearer_token.strip())
        if not has_token and keypair is None:
            raise ValueError("either non-empty bearer_token or keypair is required")
        if keypair is not None and keypair.peer_id != self.local_agent_id:
            raise ValueError("keypair.peer_id must match local_agent_id")
        self.bearer_token = bearer_token
        self.keypair = keypair
        self.version = version
        self.requested_capabilities = tuple(capabilities)
        self.requested_modalities = tuple(modalities)
        self.context_policy = context_policy
        self.artifact_store = artifact_store
        self.session_store = session_store
        self.local_artifact_server = local_artifact_server
        self.timeout = float(timeout)
        self.auto_retry_on_drop = bool(auto_retry_on_drop)
        self.max_retries = max(0, int(max_retries))
        self.allow_loopback = bool(allow_loopback)
        self.allow_private = bool(allow_private)
        self.dns_resolver = dns_resolver
        self._opener = build_ssrf_safe_opener(
            allow_loopback=self.allow_loopback,
            allow_private=self.allow_private,
            resolver=self.dns_resolver,
        )

        self.peer_descriptor: dict[str, object] | None = None
        self.handoff: Handoff | None = None
        self.session_info: dict[str, object] | None = None
        self._pending_reply: deque[bytes] = deque()

    def _request(
        self,
        method: str,
        url: str,
        *,
        body: bytes | None = None,
        content_type: str = "application/json; charset=utf-8",
        authenticate: bool = True,
        include_version_headers: bool = True,
        extra_headers: Mapping[str, str] | None = None,
        max_response_bytes: int = LIMIT,
    ) -> tuple[int, Mapping[str, str], bytes]:
        assert_url_ssrf_safe(
            url,
            allow_loopback=self.allow_loopback,
            allow_private=self.allow_private,
            resolver=self.dns_resolver,
        )
        headers: dict[str, str] = {}
        if include_version_headers:
            headers[HEADER_PROFILE] = PROFILE
            headers[HEADER_VERSION] = self.version
        if authenticate:
            if self.keypair is not None:
                parsed = urllib.parse.urlsplit(url)
                headers.update(
                    sign_http_request(
                        self.keypair,
                        method=method,
                        path=parsed.path,
                        version=self.version,
                        body=body or b"",
                    )
                )
            else:
                headers["Authorization"] = f"Bearer {self.bearer_token}"
        if body is not None:
            headers["Content-Type"] = content_type
            headers["Content-Length"] = str(len(body))
        for k, v in (extra_headers or {}).items():
            headers[k] = v
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read(max_response_bytes + 1)
                if len(raw) > max_response_bytes:
                    raise ProtocolError("response exceeded max_response_bytes")
                return resp.status, resp.headers, raw
        except urllib.error.HTTPError as exc:
            err_raw = exc.read(16384)
            code = f"HTTP_{exc.code}"
            detail = f"HTTP {exc.code}"
            try:
                doc = json.loads(err_raw.decode("utf-8"))
                if isinstance(doc, dict) and isinstance(doc.get("error"), dict):
                    code = str(doc["error"].get("code", code))
                    detail = str(doc["error"].get("message", detail))
            except Exception:
                pass
            raise HTTPHandoffError(code, detail, status_code=exc.code) from exc
        except ProtocolError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, ProtocolError):
                raise exc.reason from exc
            raise TimeoutError(f"transport request timed out or failed: {exc}") from exc

    def discover(self) -> dict[str, object]:
        _, _, raw = self._request(
            "GET",
            f"{self.origin_url}{DISCOVERY_PATH}",
            authenticate=False,
            include_version_headers=False,
        )
        doc = load_strict_json(raw, max_bytes=LIMIT)
        descriptor = validate_agent_descriptor(doc)
        candidate_ep = _check_endpoint_url(descriptor["endpoint"])
        # Block Cross-Origin Descriptor Bait-and-Switch (credential exfiltration / 2nd-order SSRF)!
        assert_same_origin(self.origin_url, candidate_ep)
        self.peer_descriptor = descriptor
        self.endpoint_url = candidate_ep
        return descriptor

    def connect(self, *, expected_peer_id: str | None = None) -> HandoffChannel:
        descriptor = self.peer_descriptor or self.discover()
        peer_id = str(descriptor["agent_id"])
        if expected_peer_id is not None and peer_id != expected_peer_id:
            raise HTTPHandoffError(
                "FORBIDDEN_PEER",
                f"discovered agent_id '{peer_id}' != expected '{expected_peer_id}'",
                status_code=403,
            )
        negotiate_profile(
            descriptor,
            profile=PROFILE,
            version=self.version,
            capabilities=self.requested_capabilities,
            modalities=self.requested_modalities,
        )
        handoff = Handoff(self.local_agent_id, peer_id, initiator=True)
        assert handoff.session is not None
        payload = json.dumps(
            {
                "profile": PROFILE,
                "version": self.version,
                "session": handoff.session,
                "initiator": self.local_agent_id,
                "responder": peer_id,
                "capabilities": list(self.requested_capabilities),
                "modalities": list(self.requested_modalities),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        status, headers, raw = self._request("POST", f"{self.endpoint_url}/sessions", body=payload)
        if status != 201:
            raise ProtocolError(f"unexpected session negotiation status {status}")
        if headers.get(HEADER_PROFILE) != PROFILE or headers.get(HEADER_VERSION) != self.version:
            raise HTTPHandoffError(
                "UNSUPPORTED_VERSION",
                "peer echoed mismatched profile or version header; downgrade refused",
                status_code=406,
            )
        info = load_strict_json(raw, max_bytes=LIMIT)
        if (
            not isinstance(info, dict)
            or info.get("session") != handoff.session
            or info.get("profile") != PROFILE
            or info.get("version") != self.version
        ):
            raise HTTPHandoffError(
                "UNSUPPORTED_VERSION", "invalid session negotiation response", status_code=406
            )
        self.handoff = handoff
        self.session_info = info
        if self.session_store is not None:
            self.session_store.record_session_created(
                session_id=handoff.session,
                role="initiator",
                local_agent=self.local_agent_id,
                peer_agent=peer_id,
                profile=PROFILE,
                version=self.version,
                capabilities=self.requested_capabilities,
                modalities=self.requested_modalities,
                expires_at=float(info["expires_at"]),  # type: ignore[arg-type]
            )
        peer_max_artifact = int(descriptor["limits"]["max_artifact_bytes"])  # type: ignore[index]
        return HandoffChannel(
            handoff,
            self,
            context_policy=self.context_policy,
            max_artifact_bytes=peer_max_artifact,
        )

    def resume(self, session_id: str) -> HandoffChannel:
        """Resume an existing initiator session from ResumableSessionStore after process restart."""
        if self.session_store is None:
            raise ProtocolError("session_store is required to resume a session")
        rec = self.session_store.get(session_id)
        if rec is None or rec.role != "initiator" or rec.local_agent != self.local_agent_id:
            raise ProtocolError(f"cannot resume unknown or mismatched session '{session_id}'")
        self.version = rec.version
        self.requested_capabilities = rec.capabilities
        self.requested_modalities = rec.modalities
        self.handoff = rec.rebuild_handoff()
        self.session_info = {
            "session": session_id,
            "profile": rec.profile,
            "version": rec.version,
            "initiator": rec.local_agent,
            "responder": rec.peer_agent,
            "expires_at": int(rec.expires_at),
        }
        return HandoffChannel(self.handoff, self, context_policy=self.context_policy)

    def stage_artifact(self, ref: ArtifactRef, content: bytes) -> dict[str, object]:
        if self.handoff is None or self.handoff.session is None:
            raise ProtocolError("session must be connected before staging artifacts")
        if self.context_policy is not None and not self.context_policy.is_artifact_allowed(
            self.handoff.peer, ref.artifact_id
        ):
            raise HTTPHandoffError(
                "UNAUTHORIZED_CONTEXT",
                f"artifact '{ref.artifact_id}' is not authorized for peer '{self.handoff.peer}'",
                status_code=403,
            )
        if len(content) != ref.size or hashlib.sha256(content).hexdigest() != ref.sha256:
            raise ProtocolError("local artifact digest mismatch before upload")
        _, _, raw = self._request(
            "PUT",
            f"{self.endpoint_url}/sessions/{self.handoff.session}/artifacts/{ref.sha256}",
            body=content,
            content_type=ref.media_type,
            extra_headers={"X-NeuralClear-Artifact-Id": ref.artifact_id},
        )
        doc = load_strict_json(raw, max_bytes=LIMIT)
        assert isinstance(doc, dict)
        return doc

    def _prepare_outbound_artifacts(self, msg: Mapping[str, object]) -> None:
        assert self.handoff is not None and self.handoff.session is not None
        ctx = msg.get("context")
        if not isinstance(ctx, dict) or not ctx:
            return
        if self.context_policy is not None:
            refs = self.context_policy.enforce_outbound(self.handoff.peer, ctx)
        else:
            refs = [
                ArtifactRef.parse(v)
                for k, v in ctx.items()
                if is_artifact_context_entry(k, v)
            ]
        if refs:
            if self.local_artifact_server is not None:
                self.local_artifact_server.register_session_for_peer_artifacts(
                    self.handoff.session, self.handoff.peer, refs
                )
            elif self.artifact_store is not None:
                for ref in refs:
                    local = self.artifact_store.get_local(ref.sha256)
                    if local is not None:
                        self.stage_artifact(ref, local[1])

    def send_frame(
        self,
        frame: bytes,
        *,
        if_context_version: int | None = None,
    ) -> None:
        if self.handoff is None or self.handoff.session is None:
            raise ProtocolError("session is not connected")
        msg = json.loads(frame.decode("utf-8"))
        self._prepare_outbound_artifacts(msg)
        if self.session_store is not None:
            rec = self.session_store.get(self.handoff.session)
            if rec is not None and len(rec.frames) < int(msg["seq"]):
                self.session_store.record_frame(self.handoff.session, frame)

        base_extra: dict[str, str] = {}
        if if_context_version is not None:
            base_extra[HEADER_EXPECTED_CTX_VERSION] = str(if_context_version)

        attempts = 1 + (self.max_retries if (self.auto_retry_on_drop and self.version != "0.6") else 0)
        headers: Mapping[str, str] = {}
        raw = b""
        for attempt in range(attempts):
            call_extra = dict(base_extra)
            if attempt > 0:
                call_extra["X-NeuralClear-Retry"] = "idempotent"
            try:
                _, headers, raw = self._request(
                    "POST",
                    f"{self.endpoint_url}/sessions/{self.handoff.session}/frames",
                    body=frame,
                    content_type="application/x-ndjson; charset=utf-8",
                    extra_headers=call_extra or None,
                    max_response_bytes=LIMIT,
                )
                break
            except TimeoutError:
                if attempt + 1 >= attempts:
                    raise

        if msg["kind"] not in ("accept", "cancel"):
            self._pending_reply.append(raw)
        elif headers.get("X-NeuralClear-Terminal") != "true":
            raise ProtocolError("expected terminal confirmation header")

    def send_async(
        self, kind: str, text: str, *, context: dict[str, str] | None = None
    ) -> dict[str, object]:
        """Submit a turn asynchronously (202 Accepted) for long-running responder work."""
        if self.handoff is None or self.handoff.session is None:
            raise ProtocolError("session is not connected")
        if self.context_policy is not None and context:
            self.context_policy.enforce_outbound(self.handoff.peer, context)
        frame = self.handoff.send(kind, text, context=context)
        msg = json.loads(frame.decode("utf-8"))
        self._prepare_outbound_artifacts(msg)
        if self.session_store is not None:
            self.session_store.record_frame(self.handoff.session, frame)
        status, _, raw = self._request(
            "POST",
            f"{self.endpoint_url}/sessions/{self.handoff.session}/frames",
            body=frame,
            content_type="application/x-ndjson; charset=utf-8",
            extra_headers={HEADER_PREFER: "respond-async"},
        )
        if status != 202:
            raise ProtocolError(f"expected 202 Accepted for async turn, got {status}")
        doc = load_strict_json(raw, max_bytes=LIMIT)
        assert isinstance(doc, dict)
        return doc

    def poll_reply(self, expected_seq: int) -> dict[str, object] | None:
        """Poll for an asynchronous reply frame; returns parsed message once 200 OK or None on 202."""
        if self.handoff is None or self.handoff.session is None:
            raise ProtocolError("session is not connected")
        status, _, raw = self._request(
            "GET",
            f"{self.endpoint_url}/sessions/{self.handoff.session}/frames/{expected_seq}",
        )
        if status == 202:
            return None
        if status != 200:
            raise ProtocolError(f"unexpected poll status {status}")
        msg = self.handoff.receive(raw)
        if self.session_store is not None:
            self.session_store.record_frame(self.handoff.session, raw)
        return msg

    def receive_frame(self) -> bytes:
        if not self._pending_reply:
            raise ProtocolError("no pending reply frame from peer")
        raw = self._pending_reply.popleft()
        if self.handoff is not None and self.handoff.session is not None and self.session_store is not None:
            self.session_store.record_frame(self.handoff.session, raw)
        return raw

    def cancel_session(self, reason: str = "initiator aborted session") -> dict[str, object]:
        if self.handoff is None or self.handoff.session is None:
            raise ProtocolError("session is not connected")
        if self.local_artifact_server is not None:
            self.local_artifact_server.artifact_store.revoke_session(self.handoff.session)
        payload = json.dumps({"reason": reason}, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        _, _, raw = self._request(
            "POST",
            f"{self.endpoint_url}/sessions/{self.handoff.session}/cancel",
            body=payload,
        )
        if self.session_store is not None:
            self.session_store.record_closed(self.handoff.session, "cancelled")
        doc = load_strict_json(raw, max_bytes=LIMIT)
        assert isinstance(doc, dict)
        return doc

    def get_session_status(self) -> dict[str, object]:
        if self.handoff is None or self.handoff.session is None:
            raise ProtocolError("session is not connected")
        _, _, raw = self._request(
            "GET",
            f"{self.endpoint_url}/sessions/{self.handoff.session}",
        )
        doc = load_strict_json(raw, max_bytes=LIMIT)
        assert isinstance(doc, dict)
        return doc

    def close(self) -> None:
        self._pending_reply.clear()
