"""Narrow-Waist Abstract Causal Envelope & Dual Wire Bindings (JSON-UTF8 + Binary NCBF-v1).

Decouples NeuralClear's timeless collaboration semantics from any single serialization format
(just as HTTP decoupled Method/URI/Headers/Body from HTTP/1.1 text vs. HTTP/2 & HTTP/3 binary frames):

1. **Abstract ``CausalEnvelope``**:
   Supports full-duplex asynchronous messaging, causal DAG threading (``in_reply_to``,
   ``supersedes``), mid-flight non-destructive steering (``kind="steer"``), provenance taint,
   and arbitrary modality payloads (text, JSON, compressed latent states, 3D scene deltas, audio).

2. **Wire Binding 1 — ``JSON-UTF8`` (``application/x-neuralclear-json``)**:
   Human-inspectable newline-delimited UTF-8 JSON (text payloads inline; binary payloads base64url).

3. **Wire Binding 2 — ``NCBF-v1`` Binary Multiplexed Frame (``application/x-neuralclear-ncbf``)**:
   Zero-Base64 binary frame for high-frequency tensor/world-model/audio streaming:
   ``Magic(5B: b"NCBF\\x01") || Flags(1B) || HeaderLen(u32be) || PayloadLen(u32be) || HeaderUTF8 || RawPayloadBytes || FrameSHA256(32B)``
   Eliminates 33% Base64 expansion and UTF-8 string parsing overhead on binary modalities while
   preserving identical ``CausalEnvelope`` semantics and cryptographic digests!
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import json
import struct
from typing import Mapping

from .core import ProtocolError
from .handoff_transport import _check_id, _check_media_type, load_strict_json

NCBF_MAGIC = b"NCBF\x01"
MAX_NCBF_HEADER_BYTES = 65_536
MAX_NCBF_PAYLOAD_BYTES = 16_777_216

CAUSAL_KINDS = frozenset(
    {
        "handoff",
        "question",
        "answer",
        "steer",
        "progress",
        "deliver",
        "revise",
        "accept",
        "cancel",
    }
)


def _compact_utf8(obj: object) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


@dataclass(frozen=True)
class CausalEnvelope:
    """Transport-independent semantic message unit across JSON and Binary (NCBF-v1) bindings."""

    msg_id: str
    session: str
    stream_seq: int
    from_peer: str
    to_peer: str
    kind: str
    content_type: str = "text/plain"
    payload: bytes = b""
    in_reply_to: str = ""
    supersedes: str = ""
    context_patch: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _check_id(self.msg_id, "msg_id")
        _check_id(self.session, "session")
        _check_id(self.from_peer, "from_peer")
        _check_id(self.to_peer, "to_peer")
        if self.from_peer == self.to_peer:
            raise ProtocolError("from_peer and to_peer must differ")
        if (
            type(self.stream_seq) is not int
            or self.stream_seq < 1
            or self.stream_seq > 9_007_199_254_740_991
        ):
            raise ProtocolError("stream_seq must be a safe positive integer (1..2^53-1)")
        if self.kind not in CAUSAL_KINDS:
            raise ProtocolError(f"unsupported causal kind '{self.kind}'")
        _check_media_type(self.content_type)
        if not isinstance(self.payload, bytes) or len(self.payload) > MAX_NCBF_PAYLOAD_BYTES:
            raise ProtocolError("payload must be bytes within MAX_NCBF_PAYLOAD_BYTES")
        if self.in_reply_to:
            _check_id(self.in_reply_to, "in_reply_to")
        if self.supersedes:
            _check_id(self.supersedes, "supersedes")
        for k, v in self.context_patch.items():
            _check_id(k, "context_patch key")
            if not isinstance(v, str) or not v.strip() or "\x00" in v:
                raise ProtocolError("context_patch values must be non-blank NUL-free strings")
            try:
                v.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise ProtocolError("unpaired UTF-16 surrogate forbidden in context_patch") from exc

    @property
    def payload_sha256(self) -> str:
        return hashlib.sha256(self.payload).hexdigest()

    @property
    def semantic_digest(self) -> str:
        """Wire-independent semantic digest—identical whether carried over JSON or Binary NCBF-v1!"""
        meta = {
            "content_type": self.content_type,
            "context_patch": dict(sorted(self.context_patch.items())),
            "from": self.from_peer,
            "in_reply_to": self.in_reply_to,
            "kind": self.kind,
            "msg_id": self.msg_id,
            "payload_sha256": self.payload_sha256,
            "payload_size": len(self.payload),
            "session": self.session,
            "stream_seq": self.stream_seq,
            "supersedes": self.supersedes,
            "to": self.to_peer,
        }
        return hashlib.sha256(
            b"NeuralClear/causal-envelope/v1\n" + _compact_utf8(meta)
        ).hexdigest()

    def text(self) -> str:
        return self.payload.decode("utf-8")


def encode_json_wire(env: CausalEnvelope) -> bytes:
    """Encode a ``CausalEnvelope`` as a single LF-terminated UTF-8 JSON frame."""
    is_utf8_text = env.content_type.startswith("text/") or env.content_type == "application/json"
    doc: dict[str, object] = {
        "content_type": env.content_type,
        "context_patch": dict(sorted(env.context_patch.items())),
        "from": env.from_peer,
        "in_reply_to": env.in_reply_to,
        "kind": env.kind,
        "msg_id": env.msg_id,
        "payload_sha256": env.payload_sha256,
        "session": env.session,
        "stream_seq": env.stream_seq,
        "supersedes": env.supersedes,
        "to": env.to_peer,
    }
    if is_utf8_text:
        try:
            doc["text"] = env.payload.decode("utf-8")
            doc["encoding"] = "utf-8"
        except UnicodeDecodeError:
            doc["payload_b64"] = base64.urlsafe_b64encode(env.payload).decode("ascii").rstrip("=")
            doc["encoding"] = "base64url"
    else:
        doc["payload_b64"] = base64.urlsafe_b64encode(env.payload).decode("ascii").rstrip("=")
        doc["encoding"] = "base64url"
    return _compact_utf8(doc) + b"\n"


def _require_str_field(doc: Mapping[str, object], key: str, *, allow_empty: bool = False) -> str:
    if key not in doc:
        raise ProtocolError(f"missing required causal envelope field '{key}'")
    val = doc[key]
    if not isinstance(val, str):
        raise ProtocolError(f"causal envelope field '{key}' must be string")
    if not allow_empty and not val.strip():
        raise ProtocolError(f"causal envelope field '{key}' must be non-blank")
    return val


def _envelope_from_doc(doc: Mapping[str, object], payload: bytes) -> CausalEnvelope:
    msg_id = _require_str_field(doc, "msg_id")
    session = _require_str_field(doc, "session")
    from_peer = _require_str_field(doc, "from")
    to_peer = _require_str_field(doc, "to")
    kind = _require_str_field(doc, "kind")
    content_type = _require_str_field(doc, "content_type")
    if "stream_seq" not in doc or type(doc["stream_seq"]) is not int:
        raise ProtocolError("causal envelope 'stream_seq' must be strict integer")
    stream_seq = doc["stream_seq"]
    in_reply_to = _require_str_field(doc, "in_reply_to", allow_empty=True) if "in_reply_to" in doc else ""
    supersedes = _require_str_field(doc, "supersedes", allow_empty=True) if "supersedes" in doc else ""

    ctx_raw = doc.get("context_patch", {})
    if not isinstance(ctx_raw, dict):
        raise ProtocolError("context_patch must be an object")
    clean_ctx: dict[str, str] = {}
    for k, v in ctx_raw.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise ProtocolError("context_patch keys and values must be strict strings")
        clean_ctx[k] = v

    return CausalEnvelope(
        msg_id=msg_id,
        session=session,
        stream_seq=stream_seq,
        from_peer=from_peer,
        to_peer=to_peer,
        kind=kind,
        content_type=content_type,
        payload=payload,
        in_reply_to=in_reply_to,
        supersedes=supersedes,
        context_patch=clean_ctx,
    )


def decode_json_wire(raw: bytes, *, max_bytes: int = MAX_NCBF_PAYLOAD_BYTES) -> CausalEnvelope:
    if not isinstance(raw, (bytes, bytearray)) or not bytes(raw).endswith(b"\n"):
        raise ProtocolError("JSON causal frame must end with LF")
    body = bytes(raw)[:-1]
    if b"\n" in body or b"\r" in body:
        raise ProtocolError("embedded CR/LF forbidden in JSON causal frame")
    doc = load_strict_json(body, max_bytes=max_bytes)
    if not isinstance(doc, dict):
        raise ProtocolError("JSON causal frame must be an object")
    enc = doc.get("encoding")
    if enc == "utf-8":
        t = doc.get("text")
        if not isinstance(t, str):
            raise ProtocolError("missing text field for utf-8 causal frame")
        payload = t.encode("utf-8")
    elif enc == "base64url":
        b64 = doc.get("payload_b64")
        if not isinstance(b64, str):
            raise ProtocolError("payload_b64 must be string for base64url causal frame")
        try:
            b64_ascii = b64.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ProtocolError("non-ASCII character in payload_b64") from exc
        if any(
            not (
                (0x41 <= b <= 0x5A)
                or (0x61 <= b <= 0x7A)
                or (0x30 <= b <= 0x39)
                or b in (0x2D, 0x5F)
            )
            for b in b64_ascii
        ):
            raise ProtocolError("invalid base64url character in payload_b64")
        if len(b64_ascii) % 4 == 1:
            raise ProtocolError("invalid base64url length in payload_b64")
        pad = b"=" * ((4 - len(b64_ascii) % 4) % 4)
        payload = base64.urlsafe_b64decode(b64_ascii + pad)
    else:
        raise ProtocolError(f"unsupported causal encoding '{enc}'")

    if hashlib.sha256(payload).hexdigest() != doc.get("payload_sha256"):
        raise ProtocolError("JSON causal frame payload_sha256 mismatch")

    return _envelope_from_doc(doc, payload)


def encode_binary_ncbf(env: CausalEnvelope) -> bytes:
    """Encode a ``CausalEnvelope`` in zero-Base64 Binary Multiplexed Format (``NCBF-v1``)."""
    header_obj = {
        "content_type": env.content_type,
        "context_patch": dict(sorted(env.context_patch.items())),
        "from": env.from_peer,
        "in_reply_to": env.in_reply_to,
        "kind": env.kind,
        "msg_id": env.msg_id,
        "payload_sha256": env.payload_sha256,
        "session": env.session,
        "stream_seq": env.stream_seq,
        "supersedes": env.supersedes,
        "to": env.to_peer,
    }
    header_bytes = _compact_utf8(header_obj)
    if len(header_bytes) > MAX_NCBF_HEADER_BYTES:
        raise ProtocolError("NCBF header exceeds 65536 bytes")
    prefix = struct.pack(">5sBII", NCBF_MAGIC, 0, len(header_bytes), len(env.payload))
    core = prefix + header_bytes + env.payload
    trailer_sha256 = hashlib.sha256(core).digest()
    return core + trailer_sha256


def decode_binary_ncbf(
    frame: bytes, *, max_payload_bytes: int = MAX_NCBF_PAYLOAD_BYTES
) -> CausalEnvelope:
    """Decode and verify a ``NCBF-v1`` binary frame into an identical ``CausalEnvelope``."""
    if not isinstance(frame, (bytes, bytearray)) or len(frame) < 14 + 32:
        raise ProtocolError("NCBF frame truncated below minimum header+trailer length")
    raw = bytes(frame)
    magic, flags, h_len, p_len = struct.unpack(">5sBII", raw[:14])
    if magic != NCBF_MAGIC or flags != 0:
        raise ProtocolError("unsupported NCBF magic or flags")
    if h_len == 0 or h_len > MAX_NCBF_HEADER_BYTES or p_len > max_payload_bytes:
        raise ProtocolError("NCBF header or payload length out of bounds")
    expected_total = 14 + h_len + p_len + 32
    if len(raw) != expected_total:
        raise ProtocolError("NCBF frame length mismatch")

    core = raw[:-32]
    trailer = raw[-32:]
    if hashlib.sha256(core).digest() != trailer:
        raise ProtocolError("NCBF binary frame SHA-256 trailer integrity failure")

    header_bytes = raw[14 : 14 + h_len]
    payload = raw[14 + h_len : 14 + h_len + p_len]
    doc = load_strict_json(header_bytes, max_bytes=MAX_NCBF_HEADER_BYTES)
    if not isinstance(doc, dict):
        raise ProtocolError("NCBF header must decode to JSON object")
    if hashlib.sha256(payload).hexdigest() != doc.get("payload_sha256"):
        raise ProtocolError("NCBF payload_sha256 mismatch")

    return _envelope_from_doc(doc, payload)
