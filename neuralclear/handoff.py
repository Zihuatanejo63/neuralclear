"""Bilateral, non-monetary collaboration over a trusted, ordered link."""

from __future__ import annotations

import json
import re
from uuid import uuid4

from .core import ProtocolError

PROFILE = "neuralclear-handoff-v1"
LIMIT = 65536
_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
_FIELDS = {"profile", "session", "seq", "from", "to", "kind", "text", "context"}
# Previous kind -> permitted next kinds. Only the initiator can accept work.
_NEXT = {
    None: ("handoff",),
    "handoff": ("question", "deliver", "cancel"),
    "question": ("answer", "cancel"),
    "answer": ("question", "deliver", "cancel"),
    "deliver": ("revise", "accept", "cancel"),
    "revise": ("question", "deliver", "cancel"),
    "accept": (),
    "cancel": (),
}


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ProtocolError("duplicate field")
    return result


def _identifier(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ProtocolError("invalid identifier")
    return value


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ProtocolError("expected nonempty text")
    value.encode("utf-8")
    return value


class Handoff:
    """One half of a turn-based exchange. Only explicit context values leave the caller."""

    def __init__(self, local: str, peer: str, *, initiator: bool):
        self.local = _identifier(local)
        self.peer = _identifier(peer)
        if local == peer:
            raise ProtocolError("distinct peers required")
        self.session = uuid4().hex if initiator else None
        self.my_turn = initiator
        self.seq = 0
        self.kind = None

    def send(self, kind: str, text: str, *, context: dict[str, str] | None = None) -> bytes:
        message = {
            "profile": PROFILE,
            "session": self.session,
            "seq": self.seq + 1,
            "from": self.local,
            "to": self.peer,
            "kind": kind,
            "text": text,
            "context": {} if context is None else context,
        }
        try:
            frame = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        except (ValueError, TypeError, RecursionError) as exc:
            raise ProtocolError("invalid message") from exc
        self._advance(frame, sending=True)
        return frame

    def receive(self, frame: bytes) -> dict:
        return self._advance(frame, sending=False)

    def _advance(self, frame, *, sending):
        if not isinstance(frame, bytes) or len(frame) > LIMIT or not frame.endswith(b"\n"):
            raise ProtocolError("invalid frame size or delimiter")
        if b"\n" in frame[:-1] or b"\r" in frame:
            raise ProtocolError("one frame required")
        try:
            msg = json.loads(frame.decode("utf-8"), object_pairs_hook=_unique)
            if not isinstance(msg, dict) or set(msg) != _FIELDS or msg["profile"] != PROFILE:
                raise ProtocolError("invalid envelope")
            sid = _identifier(msg["session"])
            if self.session is not None and sid != self.session:
                raise ProtocolError("session mismatch")
            if type(msg["seq"]) is not int or msg["seq"] != self.seq + 1:
                raise ProtocolError("out of order or replayed message")
            route = (self.local, self.peer) if sending else (self.peer, self.local)
            if (msg["from"], msg["to"]) != route or sending != self.my_turn:
                raise ProtocolError("wrong peer or turn")
            kind = msg["kind"]
            if kind not in _NEXT[self.kind]:
                raise ProtocolError("invalid transition")
            _text(msg["text"])
            context = msg["context"]
            if not isinstance(context, dict) or (
                context and kind not in ("handoff", "answer", "revise")
            ):
                raise ProtocolError("unexpected context")
            for name, value in context.items():
                _identifier(name)
                _text(value)
        except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ProtocolError("invalid UTF-8 JSON") from exc
        self.session, self.seq, self.kind = sid, msg["seq"], kind
        self.my_turn = not sending
        return msg
