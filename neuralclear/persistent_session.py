"""Persistent AgentSession Channel, Server-Sent Events (SSE) Progress Streaming, and Session Netting.

Turns per-call handshakes into a persistent collaboration channel:
1. Single handshake over persistent HTTP/1.1 Keep-Alive sockets: authenticate, negotiate, and
   optionally bind a session budget ONCE, then execute ``Task 001 ... Task N`` over the same
   TCP connection and session state without re-sending unchanged context.
2. Real-time Server-Sent Events (``text/event-stream``) with ``id: <seq>`` and ``Last-Event-ID``
   reconnection replay so callers stream progress milestones without blind polling loops.
3. Optional Multi-Task Netted Clearing: free persistent channels require zero ledger; paid
   channels append each task's Ed25519-signed delivery record (``NeuralClear/result/v1``) to a
   single ``StrictEscrowLedger`` hash chain and settle NET ONCE at session close, emitting one
   public-key-verifiable receipt + Merkle inclusion proofs across all N tasks.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
from typing import Callable, Mapping
import urllib.parse

from .core import ProtocolError
from .handoff import PROFILE
from .handoff_commerce import (
    CommercialHandoffCoordinator,
    create_commercial_binding,
    sign_handoff_delivery,
)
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
    HEADER_PROFILE,
    HEADER_VERSION,
    HTTPHandoffError,
    _check_endpoint_url,
    _check_id,
    load_strict_json,
)
from .merkle import inclusion
from .strict_escrow import StrictEscrowLedger

PERSISTENT_SESSIONS_PATH = "/neuralclear/persistent/sessions"
HEADER_LAST_EVENT_ID = "Last-Event-ID"


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _check_ctx_dict(raw_map: object, label: str = "context") -> dict[str, str]:
    if not isinstance(raw_map, dict):
        raise HTTPHandoffError("INVALID_REQUEST", f"{label} must be JSON object", status_code=400)
    clean: dict[str, str] = {}
    for k, v in raw_map.items():
        ck = _check_id(k, f"{label} key")
        if not isinstance(v, str) or not v.strip() or "\x00" in v:
            raise HTTPHandoffError(
                "INVALID_REQUEST",
                f"{label} value for '{ck}' must be non-blank string",
                status_code=400,
            )
        try:
            v.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise HTTPHandoffError(
                "INVALID_REQUEST",
                f"unpaired UTF-16 surrogate in {label}['{ck}']",
                status_code=400,
            ) from exc
        clean[ck] = v
    return clean


@dataclass(frozen=True)
class SSEEvent:
    """Single Server-Sent Event recorded on an AgentSession channel."""

    event_id: int
    event_type: str
    data: dict[str, object]

    def __post_init__(self) -> None:
        if type(self.event_id) is not int or self.event_id < 1:
            raise ProtocolError("SSE event_id must be a positive integer")
        # Prevent \r / \n SSE frame-splitting injection!
        _check_id(self.event_type, "SSE event_type")

    def to_sse_bytes(self) -> bytes:
        payload = json.dumps(self.data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return f"id: {self.event_id}\nevent: {self.event_type}\ndata: {payload}\n\n".encode(
            "utf-8"
        )


@dataclass
class TaskExecutionOutput:
    """Structured task output returned by a persistent session responder handler."""

    text: str
    units: int = 1
    context_updates: dict[str, str] = field(default_factory=dict)
    progress_notes: list[str] = field(default_factory=list)


PersistentTaskHandler = Callable[
    [str, str, int, str, dict[str, str], Callable[[str], None]],
    TaskExecutionOutput,
]


@dataclass
class _PersistentChannelState:
    channel_id: str
    initiator: str
    responder: str
    capabilities: tuple[str, ...]
    transaction_id: str | None = None
    created_at: float = field(default_factory=time.time)
    closed: bool = False
    task_seq: int = 0
    shared_context: dict[str, str] = field(default_factory=dict)
    events: list[SSEEvent] = field(default_factory=list)
    steers: list[dict[str, object]] = field(default_factory=list)
    cond: threading.Condition = field(default_factory=threading.Condition)
    deliveries: dict[int, dict[str, object]] = field(default_factory=dict)

    def append_event_locked(self, event_type: str, data: dict[str, object]) -> SSEEvent:
        ev = SSEEvent(event_id=len(self.events) + 1, event_type=event_type, data=data)
        self.events.append(ev)
        self.cond.notify_all()
        return ev


class _TaskSteerHandle:
    """Callable progress emitter that also exposes live mid-flight ``steer`` updates to an active task."""

    def __init__(self, ch: _PersistentChannelState, cid: str, task_id: str, t_seq: int, base_steer_idx: int):
        self._ch = ch
        self._cid = cid
        self._task_id = task_id
        self._t_seq = t_seq
        self._base_steer_idx = base_steer_idx

    def __call__(self, note: str) -> None:
        with self._ch.cond:
            self._ch.append_event_locked(
                "progress",
                {
                    "channel_id": self._cid,
                    "note": note,
                    "task_id": self._task_id,
                    "task_seq": self._t_seq,
                },
            )

    def steers(self) -> list[dict[str, object]]:
        with self._ch.cond:
            return deepcopy(self._ch.steers[self._base_steer_idx :])

    def wait_for_steer(self, *, timeout: float = 2.0) -> list[dict[str, object]]:
        deadline = time.time() + timeout
        with self._ch.cond:
            while len(self._ch.steers) <= self._base_steer_idx and time.time() < deadline:
                self._ch.cond.wait(timeout=max(0.01, deadline - time.time()))
            return deepcopy(self._ch.steers[self._base_steer_idx :])

    def live_context(self) -> dict[str, str]:
        with self._ch.cond:
            return dict(self._ch.shared_context)


class _KeepAliveHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer counting real accepted OS TCP connections."""

    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], handler_cls: type[BaseHTTPRequestHandler]):
        super().__init__(server_address, handler_cls)
        self._conn_lock = threading.Lock()
        self.tcp_connections_accepted = 0

    def get_request(self):  # type: ignore[override]
        sock, addr = super().get_request()
        with self._conn_lock:
            self.tcp_connections_accepted += 1
        return sock, addr


class PersistentSessionHTTPServer:
    """HTTP/1.1 Keep-Alive + SSE server executing multi-task AgentSessions with optional signed deliveries."""

    def __init__(
        self,
        agent_id: str,
        *,
        peer_public_keys: Mapping[str, Mapping[str, bytes]],
        task_handler: PersistentTaskHandler,
        signing_keypair: PeerKeyPair | None = None,
        host: str = "127.0.0.1",
        port: int = 0,
        replay_clock: Callable[[], float] = time.time,
        require_anti_replay: bool = True,
    ):
        self.agent_id = _check_id(agent_id, "agent_id")
        if signing_keypair is not None and signing_keypair.peer_id != self.agent_id:
            raise ValueError("signing_keypair.peer_id must equal server agent_id")
        self.signing_keypair = signing_keypair
        self.peer_public_keys = {p: dict(km) for p, km in peer_public_keys.items()}
        self.task_handler = task_handler
        self.require_anti_replay = require_anti_replay
        self._replay_guard = ReplayWindowGuard(clock=replay_clock)
        self._lock = threading.Lock()
        self._channels: dict[str, _PersistentChannelState] = {}
        self.tasks_executed = 0

        outer = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True
            timeout = 15.0

            def do_GET(self) -> None:
                outer._dispatch(self, "GET")

            def do_POST(self) -> None:
                outer._dispatch(self, "POST")

            def log_message(self, fmt: str, *args: object) -> None:
                return None

        self._httpd = _KeepAliveHTTPServer((host, port), _Handler)
        b_host, b_port = self._httpd.server_address[:2]
        disp = "127.0.0.1" if b_host in ("0.0.0.0", "") else b_host
        self.base_url = f"http://{disp}:{b_port}"
        self.host = disp
        self.port = b_port
        self._thread: threading.Thread | None = None

    @property
    def tcp_connections_accepted(self) -> int:
        return self._httpd.tcp_connections_accepted

    def start(self) -> "PersistentSessionHTTPServer":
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

    def __enter__(self) -> "PersistentSessionHTTPServer":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _send_json(
        self,
        handler: BaseHTTPRequestHandler,
        status: int,
        payload: Mapping[str, object],
        *,
        close_conn: bool = False,
    ) -> None:
        raw = _json_bytes(payload)
        handler.send_response(status)
        handler.send_header(HEADER_PROFILE, PROFILE)
        handler.send_header(HEADER_VERSION, "1.0")
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(raw)))
        if close_conn:
            handler.send_header("Connection", "close")
            handler.close_connection = True
        handler.end_headers()
        handler.wfile.write(raw)
        handler.wfile.flush()

    def _authenticate(self, handler: BaseHTTPRequestHandler, method: str, body: bytes) -> str:
        if handler.headers.get(HEADER_PROFILE) != PROFILE:
            raise HTTPHandoffError("UNSUPPORTED_VERSION", "invalid profile header", status_code=406)
        ver = handler.headers.get(HEADER_VERSION, "")
        if ver != "1.0":
            raise HTTPHandoffError("UNSUPPORTED_VERSION", "persistent session requires 1.0", status_code=406)
        ident = handler.headers.get(HEADER_IDENTITY, "")
        sig = handler.headers.get(HEADER_SIGNATURE, "")
        if not ident or not sig:
            raise HTTPHandoffError("UNAUTHORIZED", "missing Ed25519 request headers", status_code=401)
        try:
            return verify_http_request_signature(
                identity_header=ident,
                signature_header=sig,
                method=method,
                path=handler.path,
                version=ver,
                body=body,
                trusted_peer_keys=self.peer_public_keys,
                timestamp_header=handler.headers.get(HEADER_TIMESTAMP),
                nonce_header=handler.headers.get(HEADER_NONCE),
                replay_guard=self._replay_guard,
                require_anti_replay=self.require_anti_replay,
            )
        except ProtocolError as exc:
            raise HTTPHandoffError("UNAUTHORIZED", str(exc), status_code=401) from exc

    def _read_bounded_body(
        self, handler: BaseHTTPRequestHandler, method: str, max_bytes: int = 65536
    ) -> bytes:
        if handler.headers.get("Transfer-Encoding") is not None:
            # Close Keep-Alive socket immediately to prevent HTTP/1.1 chunked request smuggling!
            handler.close_connection = True
            raise HTTPHandoffError(
                "LENGTH_REQUIRED",
                "chunked transfer encoding is rejected; explicit Content-Length required",
                status_code=411,
            )
        raw_len = handler.headers.get("Content-Length")
        if method in ("GET", "HEAD", "DELETE"):
            if raw_len not in (None, "0"):
                handler.close_connection = True
                raise HTTPHandoffError("INVALID_REQUEST", "GET must not carry body", status_code=400)
            return b""
        if raw_len is None:
            handler.close_connection = True
            raise HTTPHandoffError("LENGTH_REQUIRED", "Content-Length required", status_code=411)
        if not raw_len.isdigit():
            handler.close_connection = True
            raise HTTPHandoffError("INVALID_REQUEST", "invalid Content-Length", status_code=400)
        length = int(raw_len)
        if length < 0:
            handler.close_connection = True
            raise HTTPHandoffError("INVALID_REQUEST", "negative Content-Length", status_code=400)
        if length > max_bytes:
            handler.close_connection = True
            raise HTTPHandoffError(
                "PAYLOAD_TOO_LARGE",
                f"payload length {length} exceeds limit {max_bytes}",
                status_code=413,
            )
        body = handler.rfile.read(length) if length > 0 else b""
        if len(body) != length:
            handler.close_connection = True
            raise HTTPHandoffError("INVALID_REQUEST", "truncated request body", status_code=400)
        return body

    def _dispatch(self, handler: BaseHTTPRequestHandler, method: str) -> None:
        try:
            body = self._read_bounded_body(handler, method, max_bytes=65536)
            caller = self._authenticate(handler, method, body)

            parsed = urllib.parse.urlsplit(handler.path)
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)

            # 1. Open Persistent Channel
            if method == "POST" and parsed.path == PERSISTENT_SESSIONS_PATH:
                doc = load_strict_json(body)
                if not isinstance(doc, dict):
                    raise HTTPHandoffError("INVALID_REQUEST", "body must be JSON object", status_code=400)
                cid = _check_id(doc.get("channel_id"), "channel_id")
                if doc.get("initiator") != caller or doc.get("responder") != self.agent_id:
                    raise HTTPHandoffError("UNAUTHORIZED", "channel peer mismatch", status_code=403)
                caps = tuple(_check_id(c, "capability") for c in (doc.get("capabilities") or ["turn.jsonl"]))
                tx_id_raw = doc.get("transaction_id")
                tx_id = _check_id(tx_id_raw, "transaction_id") if tx_id_raw else None
                init_ctx = _check_ctx_dict(doc.get("initial_context") or {}, "initial_context")

                with self._lock:
                    if cid in self._channels:
                        raise HTTPHandoffError("CONFLICT", "channel_id already exists", status_code=409)
                    ch = _PersistentChannelState(
                        channel_id=cid,
                        initiator=caller,
                        responder=self.agent_id,
                        capabilities=caps,
                        transaction_id=tx_id,
                        shared_context=init_ctx,
                    )
                    with ch.cond:
                        ch.append_event_locked(
                            "session_opened",
                            {
                                "channel_id": cid,
                                "initiator": caller,
                                "responder": self.agent_id,
                                "transaction_id": tx_id,
                            },
                        )
                    self._channels[cid] = ch

                self._send_json(
                    handler,
                    201,
                    {
                        "channel_id": cid,
                        "keep_alive": True,
                        "responder": self.agent_id,
                        "status": "OPEN",
                        "transaction_id": tx_id,
                    },
                )
                return

            prefix = f"{PERSISTENT_SESSIONS_PATH}/"
            if not parsed.path.startswith(prefix):
                raise HTTPHandoffError("NOT_FOUND", "unknown persistent session route", status_code=404)
            rest = parsed.path[len(prefix) :]
            parts = rest.split("/")
            cid = parts[0]
            with self._lock:
                ch = self._channels.get(cid)
            if ch is None:
                raise HTTPHandoffError("NOT_FOUND", f"unknown channel '{cid}'", status_code=404)
            if caller != ch.initiator:
                raise HTTPHandoffError("UNAUTHORIZED", "caller is not channel initiator", status_code=403)

            # 2. Submit Task on Persistent Channel
            if method == "POST" and len(parts) == 2 and parts[1] == "tasks":
                doc = load_strict_json(body)
                if not isinstance(doc, dict):
                    raise HTTPHandoffError("INVALID_REQUEST", "task body must be object", status_code=400)
                task_id = _check_id(doc.get("task_id"), "task_id")
                prompt_raw = doc.get("prompt")
                if not isinstance(prompt_raw, str) or not prompt_raw.strip():
                    raise HTTPHandoffError("INVALID_REQUEST", "prompt must be non-blank string", status_code=400)
                prompt = prompt_raw.strip()
                ctx_delta = _check_ctx_dict(doc.get("context_delta") or {}, "context_delta")

                with ch.cond:
                    if ch.closed:
                        raise HTTPHandoffError("SESSION_CLOSED", "channel is already closed", status_code=409)
                    ch.task_seq += 1
                    t_seq = ch.task_seq
                    ch.shared_context.update(ctx_delta)
                    ctx_snapshot = dict(ch.shared_context)
                    base_steer_idx = len(ch.steers)
                    ch.append_event_locked(
                        "task_started",
                        {"channel_id": cid, "task_id": task_id, "task_seq": t_seq},
                    )

                steer_handle = _TaskSteerHandle(ch, cid, task_id, t_seq, base_steer_idx)

                # Execute outside channel lock so SSE readers & concurrent /steer requests run full-duplex!
                out = self.task_handler(cid, task_id, t_seq, prompt, ctx_snapshot, steer_handle)
                for p_note in out.progress_notes:
                    steer_handle(p_note)
                self.tasks_executed += 1

                delivered_bytes = out.text.encode("utf-8")
                signed_delivery: dict[str, object] | None = None
                if ch.transaction_id is not None:
                    if self.signing_keypair is None:
                        raise HTTPHandoffError(
                            "INVALID_REQUEST",
                            "responder requires signing_keypair for commercially bound sessions",
                            status_code=400,
                        )
                    rec, proof = sign_handoff_delivery(
                        transaction_id=ch.transaction_id,
                        session_id=cid,
                        provider_keypair=self.signing_keypair,
                        delivery_seq=t_seq,
                        delivered_bytes=delivered_bytes,
                    )
                    signed_delivery = {"proof": proof, "result_record": rec}

                validated_out_ctx = _check_ctx_dict(out.context_updates, "context_updates")
                resp_payload: dict[str, object] = {
                    "channel_id": cid,
                    "context_updates": validated_out_ctx,
                    "output_text": out.text,
                    "signed_delivery": signed_delivery,
                    "task_id": task_id,
                    "task_seq": t_seq,
                    "units": out.units,
                }
                with ch.cond:
                    ch.shared_context.update(validated_out_ctx)
                    ch.deliveries[t_seq] = resp_payload
                    ch.append_event_locked(
                        "task_delivered",
                        {
                            "channel_id": cid,
                            "task_id": task_id,
                            "task_seq": t_seq,
                            "units": out.units,
                        },
                    )

                self._send_json(handler, 200, resp_payload)
                return

            # 3. Server-Sent Events Stream (with Last-Event-ID replay)
            if method == "GET" and len(parts) == 2 and parts[1] == "events":
                last_hdr = handler.headers.get(HEADER_LAST_EVENT_ID)
                after_q = params.get("after_id", [None])[0]
                last_id = 0
                if last_hdr and last_hdr.strip().isdigit():
                    last_id = int(last_hdr.strip())
                elif after_q and after_q.isdigit():
                    last_id = int(after_q)
                follow = params.get("follow", ["0"])[0] == "1"

                if not follow:
                    with ch.cond:
                        to_send = [ev.to_sse_bytes() for ev in ch.events if ev.event_id > last_id]
                    raw_sse = b"".join(to_send)
                    handler.send_response(200)
                    handler.send_header(HEADER_PROFILE, PROFILE)
                    handler.send_header(HEADER_VERSION, "1.0")
                    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    handler.send_header("Cache-Control", "no-cache")
                    handler.send_header("Content-Length", str(len(raw_sse)))
                    handler.end_headers()
                    if raw_sse:
                        handler.wfile.write(raw_sse)
                        handler.wfile.flush()
                    return

                # Live streaming mode until channel closes
                handler.send_response(200)
                handler.send_header(HEADER_PROFILE, PROFILE)
                handler.send_header(HEADER_VERSION, "1.0")
                handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
                handler.send_header("Cache-Control", "no-cache")
                handler.send_header("Connection", "close")
                handler.close_connection = True
                handler.end_headers()

                cursor = last_id
                deadline = time.time() + 10.0
                while time.time() < deadline:
                    with ch.cond:
                        pending = [ev for ev in ch.events if ev.event_id > cursor]
                        is_closed = ch.closed
                        if not pending and not is_closed:
                            ch.cond.wait(timeout=0.25)
                            pending = [ev for ev in ch.events if ev.event_id > cursor]
                            is_closed = ch.closed
                    for ev in pending:
                        handler.wfile.write(ev.to_sse_bytes())
                        handler.wfile.flush()
                        cursor = ev.event_id
                    if is_closed and cursor >= len(ch.events):
                        break
                return

            # 3b. Full-Duplex Mid-Flight Steer (non-destructive adjustment while task is running!)
            if method == "POST" and len(parts) == 2 and parts[1] == "steer":
                doc = load_strict_json(body)
                if not isinstance(doc, dict):
                    raise HTTPHandoffError("INVALID_REQUEST", "steer body must be object", status_code=400)
                adj_raw = doc.get("adjustment", "")
                if not isinstance(adj_raw, str):
                    raise HTTPHandoffError("INVALID_REQUEST", "adjustment must be string", status_code=400)
                adjustment = adj_raw.strip()
                validated_patch = _check_ctx_dict(doc.get("context_patch") or {}, "context_patch")
                if not adjustment and not validated_patch:
                    raise HTTPHandoffError("INVALID_REQUEST", "steer requires adjustment or context_patch", status_code=400)
                with ch.cond:
                    if ch.closed:
                        raise HTTPHandoffError("SESSION_CLOSED", "channel is already closed", status_code=409)
                    ch.shared_context.update(validated_patch)
                    steer_rec = {
                        "adjustment": adjustment,
                        "context_patch": validated_patch,
                        "steer_seq": len(ch.steers) + 1,
                    }
                    ch.steers.append(steer_rec)
                    ch.append_event_locked(
                        "task_steered",
                        {
                            "adjustment": adjustment,
                            "channel_id": cid,
                            "context_patch": validated_patch,
                            "steer_seq": steer_rec["steer_seq"],
                        },
                    )
                self._send_json(
                    handler,
                    200,
                    {"accepted": True, "channel_id": cid, "steer_seq": steer_rec["steer_seq"]},
                )
                return

            # 4. Close Persistent Channel
            if method == "POST" and len(parts) == 2 and parts[1] == "close":
                body_str = body.strip()
                if body_str and body_str != b"{}":
                    _ = load_strict_json(body)
                with ch.cond:
                    if not ch.closed:
                        ch.closed = True
                        ch.append_event_locked(
                            "session_closed",
                            {"channel_id": cid, "total_tasks": ch.task_seq},
                        )
                    total = ch.task_seq
                self._send_json(
                    handler,
                    200,
                    {"channel_id": cid, "status": "CLOSED", "total_tasks": total},
                )
                return

            raise HTTPHandoffError("NOT_FOUND", "unknown channel sub-route", status_code=404)
        except HTTPHandoffError as err:
            self._send_json(
                handler,
                err.status_code,
                {
                    "error": {"code": err.error_code, "detail": err.detail},
                    "profile": PROFILE,
                    "version": "1.0",
                },
                close_conn=bool(getattr(handler, "close_connection", False)),
            )
        except ProtocolError as err:
            self._send_json(
                handler,
                400,
                {
                    "error": {"code": "INVALID_REQUEST", "detail": str(err)},
                    "profile": PROFILE,
                    "version": "1.0",
                },
                close_conn=bool(getattr(handler, "close_connection", False)),
            )


def parse_sse_frames(raw: bytes) -> list[SSEEvent]:
    """Parse UTF-8 ``text/event-stream`` blocks into typed ``SSEEvent`` records."""
    text = raw.decode("utf-8")
    out: list[SSEEvent] = []
    for block in text.split("\n\n"):
        lines = [ln for ln in block.splitlines() if ln.strip() and not ln.startswith(":")]
        if not lines:
            continue
        ev_id = 0
        ev_type = "message"
        data_lines: list[str] = []
        for ln in lines:
            if ln.startswith("id:"):
                ev_id = int(ln[3:].strip())
            elif ln.startswith("event:"):
                ev_type = ln[6:].strip()
            elif ln.startswith("data:"):
                data_lines.append(ln[5:].strip())
        if data_lines:
            out.append(
                SSEEvent(
                    event_id=ev_id,
                    event_type=ev_type,
                    data=json.loads("\n".join(data_lines)),
                )
            )
    return out


class PersistentSessionClient:
    """HTTP/1.1 Keep-Alive persistent client with SSE replay, mid-flight steer, and netted clearing."""

    def __init__(
        self,
        base_url: str,
        *,
        responder_id: str,
        keypair: PeerKeyPair,
        timeout: float = 10.0,
        allow_loopback: bool = True,
        allow_private: bool = True,
        dns_resolver: Callable[[str, int], list[tuple[object, ...]]] | None = None,
    ):
        from .network_guard import create_pinned_http_connection

        self.base_url = _check_endpoint_url(base_url)
        parsed = urllib.parse.urlsplit(self.base_url)
        assert parsed.hostname is not None
        self.host = parsed.hostname
        self.port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self.responder_id = _check_id(responder_id, "responder_id")
        self.keypair = keypair
        self.timeout = timeout
        self.allow_loopback = allow_loopback
        self.allow_private = allow_private
        self.dns_resolver = dns_resolver
        self._conn = create_pinned_http_connection(
            self.base_url,
            timeout=self.timeout,
            allow_loopback=self.allow_loopback,
            allow_private=self.allow_private,
            resolver=self.dns_resolver,
        )
        self.channel_id: str | None = None
        self.transaction_id: str | None = None
        self._commerce: CommercialHandoffCoordinator | None = None
        self.metered_units_total = 0
        self.rate_per_unit = 0
        self.last_event_id = 0
        self.wire_bytes_transferred = 0
        self.http_requests_made = 0

    def _request(
        self,
        method: str,
        path: str,
        body: bytes = b"",
        *,
        extra_headers: Mapping[str, str] | None = None,
    ) -> tuple[int, bytes]:
        auth = sign_http_request(
            self.keypair, method=method, path=path, version="1.0", body=body
        )
        headers = {
            HEADER_PROFILE: PROFILE,
            HEADER_VERSION: "1.0",
            "Connection": "keep-alive",
            **auth,
        }
        if body:
            headers["Content-Type"] = "application/json; charset=utf-8"
            headers["Content-Length"] = str(len(body))
        if extra_headers:
            headers.update(extra_headers)

        self.http_requests_made += 1
        self.wire_bytes_transferred += len(body)
        self._conn.request(method, path, body=body if body else None, headers=headers)
        resp = self._conn.getresponse()
        raw = resp.read()
        self.wire_bytes_transferred += len(raw)
        if resp.status >= 400:
            try:
                doc = json.loads(raw.decode("utf-8"))
                raise HTTPHandoffError(
                    str(doc["error"]["code"]), str(doc["error"]["detail"]), status_code=resp.status
                )
            except HTTPHandoffError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise HTTPHandoffError(
                    f"HTTP_{resp.status}", raw.decode("utf-8", "replace"), status_code=resp.status
                ) from exc
        return resp.status, raw

    def open_channel(
        self,
        channel_id: str,
        *,
        initial_context: Mapping[str, str] | None = None,
        capabilities: tuple[str, ...] = ("turn.jsonl", "context.explicit"),
        ledger: StrictEscrowLedger | None = None,
        quote: Mapping[str, object] | None = None,
        mandate: Mapping[str, object] | None = None,
        capability_for_mandate: str | None = None,
        trusted_peer_keys: Mapping[str, Mapping[str, bytes]] | None = None,
        acceptance_spec: object | None = None,
    ) -> dict[str, object]:
        """Open a persistent Keep-Alive channel; optionally bind & reserve a netted session budget once."""
        _check_id(channel_id, "channel_id")
        tx_id: str | None = None
        if ledger is not None:
            if quote is None or mandate is None or capability_for_mandate is None or trusted_peer_keys is None:
                raise ProtocolError(
                    "paid persistent channel requires ledger, quote, mandate, capability_for_mandate, and trusted_peer_keys"
                )
            tx_id = str(quote["transaction_id"])
            binding = create_commercial_binding(
                transaction_id=tx_id,
                session_id=channel_id,
                mandate_id=str(mandate["mandate_id"]),
                buyer=str(quote["buyer"]),
                buyer_agent=self.keypair.peer_id,
                provider=self.responder_id,
                capability=capability_for_mandate,
                buyer_agent_keypair=self.keypair,
            )
            coord = CommercialHandoffCoordinator(ledger, trusted_peer_keys=trusted_peer_keys)
            coord.bind_and_fund_session(
                quote=quote,
                mandate=mandate,
                binding=binding,
                acceptance_spec=acceptance_spec,
            )
            self._commerce = coord
            self.transaction_id = tx_id
            self.rate_per_unit = int(quote.get("rate", 1))  # type: ignore[arg-type]

        payload: dict[str, object] = {
            "capabilities": list(capabilities),
            "channel_id": channel_id,
            "initial_context": dict(initial_context or {}),
            "initiator": self.keypair.peer_id,
            "responder": self.responder_id,
        }
        if tx_id is not None:
            payload["transaction_id"] = tx_id

        _, raw = self._request("POST", PERSISTENT_SESSIONS_PATH, _json_bytes(payload))
        self.channel_id = channel_id
        return json.loads(raw.decode("utf-8"))

    def steer_mid_flight(
        self,
        adjustment: str,
        *,
        context_patch: Mapping[str, str] | None = None,
    ) -> dict[str, object]:
        """Send a non-destructive mid-flight steering update concurrently over a sideband socket."""
        from .network_guard import create_pinned_http_connection

        if self.channel_id is None:
            raise ProtocolError("persistent channel is not open")
        path = f"{PERSISTENT_SESSIONS_PATH}/{self.channel_id}/steer"
        body = _json_bytes(
            {"adjustment": adjustment, "context_patch": dict(context_patch or {})}
        )
        auth = sign_http_request(
            self.keypair, method="POST", path=path, version="1.0", body=body
        )
        headers = {
            HEADER_PROFILE: PROFILE,
            HEADER_VERSION: "1.0",
            "Content-Type": "application/json; charset=utf-8",
            "Content-Length": str(len(body)),
            **auth,
        }
        side_conn = create_pinned_http_connection(
            self.base_url,
            timeout=self.timeout,
            allow_loopback=self.allow_loopback,
            allow_private=self.allow_private,
            resolver=self.dns_resolver,
        )
        try:
            side_conn.request("POST", path, body=body, headers=headers)
            resp = side_conn.getresponse()
            raw = resp.read()
            if resp.status >= 400:
                doc = json.loads(raw.decode("utf-8"))
                raise HTTPHandoffError(
                    str(doc["error"]["code"]), str(doc["error"]["detail"]), status_code=resp.status
                )
            return json.loads(raw.decode("utf-8"))
        finally:
            side_conn.close()

    def run_task(
        self,
        task_id: str,
        prompt: str,
        *,
        context_delta: Mapping[str, str] | None = None,
    ) -> dict[str, object]:
        """Run a task over the open Keep-Alive channel; verify & append to meter chain if paid."""
        if self.channel_id is None:
            raise ProtocolError("persistent channel is not open")
        payload: dict[str, object] = {
            "context_delta": dict(context_delta or {}),
            "prompt": prompt,
            "task_id": task_id,
        }
        path = f"{PERSISTENT_SESSIONS_PATH}/{self.channel_id}/tasks"
        _, raw = self._request("POST", path, _json_bytes(payload))
        doc = json.loads(raw.decode("utf-8"))

        if self._commerce is not None and self.transaction_id is not None:
            sd = doc.get("signed_delivery")
            if not isinstance(sd, dict):
                raise ProtocolError("missing signed_delivery on commercially bound task")
            actual_bytes = str(doc["output_text"]).encode("utf-8")
            units = int(doc["units"])
            self._commerce.meter_signed_delivery(
                transaction_id=self.transaction_id,
                session_id=self.channel_id,
                delivery_seq=int(doc["task_seq"]),
                actual_delivered_bytes=actual_bytes,
                units=units,
                result_record=sd["result_record"],
                proof=sd["proof"],
            )
            self.metered_units_total += units
        return doc

    def poll_sse_events(self, *, since_event_id: int | None = None) -> list[SSEEvent]:
        """Drain new SSE events over the Keep-Alive socket using ``Last-Event-ID`` cursor."""
        if self.channel_id is None:
            raise ProtocolError("persistent channel is not open")
        cursor = self.last_event_id if since_event_id is None else since_event_id
        path = f"{PERSISTENT_SESSIONS_PATH}/{self.channel_id}/events?follow=0"
        _, raw = self._request(
            "GET", path, extra_headers={HEADER_LAST_EVENT_ID: str(cursor)}
        )
        events = parse_sse_frames(raw)
        if events:
            self.last_event_id = events[-1].event_id
        return events

    def stream_sse_live(self, *, last_event_id: int = 0) -> list[SSEEvent]:
        """Open a dedicated streaming SSE connection (follow=1) until session_closed."""
        if self.channel_id is None:
            raise ProtocolError("persistent channel is not open")
        path = f"{PERSISTENT_SESSIONS_PATH}/{self.channel_id}/events?follow=1"
        auth = sign_http_request(
            self.keypair, method="GET", path=path, version="1.0", body=b""
        )
        headers = {
            HEADER_PROFILE: PROFILE,
            HEADER_VERSION: "1.0",
            HEADER_LAST_EVENT_ID: str(last_event_id),
            **auth,
        }
        stream_conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            stream_conn.request("GET", path, headers=headers)
            resp = stream_conn.getresponse()
            raw = resp.read()
            return parse_sse_frames(raw)
        finally:
            stream_conn.close()

    def close_and_settle_net(
        self,
        *,
        fee: int = 0,
        receipt_key: bytes | None = None,
        receipt_key_id: str = "clearing_k1",
    ) -> dict[str, object]:
        """Close the persistent channel and, if commercially bound, settle net once across all tasks."""
        if self.channel_id is None:
            raise ProtocolError("persistent channel is not open")
        path = f"{PERSISTENT_SESSIONS_PATH}/{self.channel_id}/close"
        _, raw = self._request("POST", path, _json_bytes({"reason": "completed"}))
        close_doc = json.loads(raw.decode("utf-8"))
        self._conn.close()

        result: dict[str, object] = {"channel": close_doc, "settlement": None}
        if self._commerce is not None and self.transaction_id is not None:
            net_amount = self.metered_units_total * self.rate_per_unit
            settled = self._commerce.settle_explicitly(
                self.transaction_id, amount=net_amount, fee=fee
            )
            chain = self._commerce.ledger.chain(self.transaction_id)
            receipt = None
            proofs = []
            if receipt_key is not None:
                receipt = self._commerce.ledger.receipt(
                    self.transaction_id,
                    key=receipt_key,
                    key_id=receipt_key_id,
                    algorithm="Ed25519",
                )
                proofs = [inclusion(chain, idx) for idx in range(len(chain))]
            result["settlement"] = {
                "chain": deepcopy(chain),
                "inclusion_proofs": proofs,
                "net_amount": net_amount,
                "receipt": receipt,
                "task_count_metered": len(chain),
                "transaction": settled,
            }
        return result
