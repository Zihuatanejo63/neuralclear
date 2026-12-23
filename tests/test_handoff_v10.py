from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Thread
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

from neuralclear.ed25519 import public_key as ed_pub
from neuralclear.handoff import Handoff, PROFILE
from neuralclear.handoff_commerce import CommercialHandoffCoordinator, create_commercial_binding
from neuralclear.handoff_resumable import PeerKeyPair, sign_http_request
from neuralclear.handoff_transport import (
    ArtifactStore,
    ContextPolicy,
    HEADER_PROFILE,
    HEADER_VERSION,
    HTTPHandoffClient,
    HTTPHandoffServer,
    TransportLimits,
)
from neuralclear.mandates import issue_mandate
from neuralclear.strict_escrow import StrictEscrowLedger

ROOT = Path(__file__).resolve().parents[1]
JS_SDK = ROOT / "sdk_js" / "neuralclear_v1.mjs"
ESCROW_FIXTURE = ROOT / "tests" / "fixtures" / "escrow_v1.json"


def _signed_raw_http(
    method: str,
    base_url: str,
    path: str,
    *,
    kp: PeerKeyPair | None,
    version: str = "1.0",
    body: bytes | None = None,
    extra_headers: dict[str, str] | None = None,
    include_version_headers: bool = True,
) -> tuple[int, dict[str, object]]:
    headers: dict[str, str] = {}
    if include_version_headers:
        headers[HEADER_PROFILE] = PROFILE
        headers[HEADER_VERSION] = version
    if kp is not None:
        headers.update(
            sign_http_request(
                kp, method=method, path=path, version=version, body=body or b""
            )
        )
    if body is not None:
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = str(len(body))
    for k, v in (extra_headers or {}).items():
        headers[k] = v
    req = urllib.request.Request(f"{base_url}{path}", data=body, method=method, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@unittest.skipIf(shutil.which("node") is None, "Node.js runtime not installed")
class HandoffV10CrossLanguageAndRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.py_editor_kp = PeerKeyPair.from_seed("py_editor", "ed_k1", b"\x61" * 32)
        self.node_writer_seed = b"\x62" * 32
        self.node_writer_kp = PeerKeyPair.from_seed("node_writer", "nw_k1", self.node_writer_seed)
        self.node_init_seed = b"\x63" * 32
        self.node_init_kp = PeerKeyPair.from_seed("node_initiator", "ni_k1", self.node_init_seed)
        self.mallory_kp = PeerKeyPair.from_seed("mallory", "ma_k1", b"\x64" * 32)
        self.owner_seed = b"\x65" * 32
        self.owner_pub = ed_pub(self.owner_seed)
        self.arb_kp = PeerKeyPair.from_seed("arb", "arb_k1", b"\x66" * 32)

    def _start_node_server(self) -> tuple[subprocess.Popen[str], str]:
        env = dict(os.environ)
        env["NC_PY_PUB_HEX"] = self.py_editor_kp.public.hex()
        env["NC_NODE_SEED_HEX"] = self.node_writer_seed.hex()
        env["NC_MALLORY_PUB_HEX"] = self.mallory_kp.public.hex()
        proc = subprocess.Popen(
            ["node", str(JS_SDK), "--serve-demo"],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        assert proc.stdout is not None
        line = proc.stdout.readline()
        if not line:
            err = proc.stderr.read() if proc.stderr else ""
            proc.kill()
            raise RuntimeError(f"Node server failed to start: {err}")
        info = json.loads(line)
        return proc, str(info["base_url"])

    def test_nodejs_verifies_frozen_escrow_v1_vectors(self) -> None:
        run = subprocess.run(
            ["node", str(JS_SDK), "--verify-escrow-vectors", str(ESCROW_FIXTURE)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("ESCROW_VECTORS_OK", run.stdout)

    def test_bidirectional_v10_python_to_node_and_node_to_python_plus_commerce(self) -> None:
        # Direction 1: Python HTTPHandoffClient -> Node.js NodeHandoffServer (with V0.9 settlement!)
        node_proc, node_url = self._start_node_server()
        try:
            art_store = ArtifactStore()
            hb_ref = art_store.register(
                "handbook", "跨语言手册摘录 v1.0\n".encode("utf-8"), media_type="text/markdown"
            )
            policy = ContextPolicy(
                allowed_keys={"node_writer": ("room", "transaction_id", "artifact.handbook")},
                allowed_artifacts={"node_writer": ("handbook",)},
            )
            client = HTTPHandoffClient(
                "py_editor",
                node_url,
                keypair=self.py_editor_kp,
                version="1.0",
                capabilities=("turn.jsonl", "context.explicit", "artifact.sha256", "context.snapshot"),
                modalities=("text/plain", "text/markdown"),
                context_policy=policy,
                artifact_store=art_store,
            )
            ch = client.connect(expected_peer_id="node_writer")
            sid = client.handoff.session

            # Set up V0.9 StrictEscrowLedger bound to this cross-language session!
            ledger = StrictEscrowLedger(
                currency="usd",
                arbitrator_keys={"arb_k1": ("Ed25519", self.arb_kp.public)},
                provider_keys={"node_writer": {"nw_k1": ("Ed25519", self.node_writer_kp.public)}},
                mandate_keys={"owner_k1": ("alice", "Ed25519", self.owner_pub)},
            )
            ledger.open_account("alice", 500)
            ledger.open_account("node_writer", 0)
            coord = CommercialHandoffCoordinator(
                ledger,
                trusted_peer_keys={"py_editor": {"ed_k1": self.py_editor_kp.public}},
            )
            mandate = issue_mandate(
                {
                    "mandate_id": "m_xlang_1",
                    "owner": "alice",
                    "agent": "py_editor",
                    "currency": "usd",
                    "allowed_capabilities": ["notice.write"],
                    "max_per_task": 200,
                    "max_daily": 500,
                    "max_total": 1000,
                    "valid_until": int(time.time()) + 3600,
                    "requires_human_approval_above": 300,
                },
                self.owner_seed,
                "owner_k1",
                algorithm="Ed25519",
            )
            binding = create_commercial_binding(
                transaction_id="tx_xlang_1",
                session_id=sid,
                mandate_id="m_xlang_1",
                buyer="alice",
                buyer_agent="py_editor",
                provider="node_writer",
                capability="notice.write",
                buyer_agent_keypair=self.py_editor_kp,
            )
            coord.bind_and_fund_session(
                quote={"transaction_id": "tx_xlang_1", "buyer": "alice", "provider": "node_writer", "amount": 100, "fee": 5},
                mandate=mandate,
                binding=binding,
            )

            ch.send(
                "handoff",
                "请先核实场地再出通知。",
                context={
                    "room": "B12",
                    "transaction_id": "tx_xlang_1",
                    "artifact.handbook": hb_ref.to_context_value(),
                },
            )
            q = ch.receive()
            self.assertEqual(q["kind"], "question")
            self.assertIn("跨语言手册摘录 v1.0", str(q["text"]))

            # Capture Node's Ed25519 delivery proof header on Turn 3 -> Turn 4!
            f3 = ch.handoff.send("answer", "场地已改为 C08。", context={"room": "C08"})
            _, hdrs, raw_reply = client._request(
                "POST",
                f"{client.endpoint_url}/sessions/{sid}/frames",
                body=f3,
                content_type="application/x-ndjson; charset=utf-8",
            )
            d = ch.handoff.receive(raw_reply)
            self.assertEqual(d["kind"], "deliver")
            self.assertIn("C08", str(d["text"]))

            proof_bundle = json.loads(hdrs["X-NeuralClear-Delivery-Proof"])
            coord.meter_signed_delivery(
                transaction_id="tx_xlang_1",
                session_id=sid,
                delivery_seq=int(d["seq"]),
                actual_delivered_bytes=str(d["text"]).encode("utf-8"),
                units=80,
                result_record=proof_bundle["record"],
                proof=proof_bundle["proof"],
            )
            ch.send("accept", "跨语言交付与签名核验通过。")
            settled = coord.settle_explicitly("tx_xlang_1", amount=80, fee=5)
            self.assertEqual(settled["state"], "SETTLED")
            self.assertEqual(ledger.snapshot()["balances"]["node_writer"], 80)
        finally:
            node_proc.terminate()
            node_proc.wait(timeout=5)
            if node_proc.stdout:
                node_proc.stdout.close()
            if node_proc.stderr:
                node_proc.stderr.close()

        # Direction 2: Node.js Client -> Python HTTPHandoffServer (with fault-injecting dropped response!)
        py_model_calls = [0]

        def py_turn(view, msg):
            py_model_calls[0] += 1
            if msg["kind"] == "handoff":
                return ("question", "场地 B12 是否有变？", None)
            return ("deliver", f"通知：改至 {view.context['room']} 举行。", None)

        with HTTPHandoffServer(
            "py_responder",
            peer_public_keys={"node_initiator": {"ni_k1": self.node_init_kp.public}},
            turn_handler=py_turn,
        ) as py_srv:
            # Fault-injecting proxy that drops the HTTP connection ONCE right after forwarding frame seq=1!
            dropped_once = [False]
            target_url = py_srv.base_url

            class DropOnceProxy(BaseHTTPRequestHandler):
                def _proxy(self, method: str) -> None:
                    length = int(self.headers.get("Content-Length", "0"))
                    body = self.rfile.read(length) if length else None
                    fwd_headers = {
                        k: v
                        for k, v in self.headers.items()
                        if k.lower() not in ("host", "connection")
                    }
                    req = urllib.request.Request(
                        f"{target_url}{self.path}",
                        data=body,
                        method=method,
                        headers=fwd_headers,
                    )
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    try:
                        with opener.open(req, timeout=5) as resp:
                            resp_body = resp.read()
                            resp_status = resp.status
                            resp_hdrs = list(resp.headers.items())
                    except urllib.error.HTTPError as exc:
                        resp_body = exc.read()
                        resp_status = exc.code
                        resp_hdrs = list(exc.headers.items())

                    # Rewrite descriptor endpoint to proxy_url so all session & frame requests traverse DropOnceProxy!
                    if method == "GET" and self.path.startswith("/.well-known/"):
                        resp_body = resp_body.replace(
                            target_url.encode("utf-8"),
                            f"http://127.0.0.1:{self.server.server_address[1]}".encode("utf-8"),
                        )

                    # Drop the response on the first POST to /frames AFTER server already processed it!
                    if method == "POST" and self.path.endswith("/frames") and not dropped_once[0]:
                        dropped_once[0] = True
                        self.connection.close()
                        return

                    self.send_response(resp_status)
                    for k, v in resp_hdrs:
                        if k.lower() not in (
                            "transfer-encoding",
                            "connection",
                            "server",
                            "date",
                            "content-length",
                        ):
                            self.send_header(k, v)
                    self.send_header("Content-Length", str(len(resp_body)))
                    self.end_headers()
                    self.wfile.write(resp_body)

                def do_GET(self) -> None:
                    self._proxy("GET")

                def do_POST(self) -> None:
                    self._proxy("POST")

                def log_message(self, *args: object) -> None:
                    return None

            with ThreadingHTTPServer(("127.0.0.1", 0), DropOnceProxy) as proxy:
                proxy_thread = Thread(target=proxy.serve_forever, daemon=True)
                proxy_thread.start()
                proxy_url = f"http://127.0.0.1:{proxy.server_address[1]}"
                try:
                    # 2A. Node.js client recovers across dropped message to Python server:
                    node_client_run = subprocess.run(
                        ["node", str(JS_SDK), "--client-v10", proxy_url, self.node_init_seed.hex()],
                        cwd=ROOT,
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    self.assertEqual(node_client_run.returncode, 0, node_client_run.stderr)
                    self.assertTrue(dropped_once[0], "DropOnceProxy never fired for Node client!")
                    self.assertIn("NODE_V10_CLIENT_OK seq=5", node_client_run.stdout)
                    # Model ran exactly TWICE (question + deliver), NOT 3 times despite dropped Turn 1 response!
                    self.assertEqual(py_model_calls[0], 2)

                    # 2B. Python client with auto_retry_on_drop=True also recovers cleanly across dropped response!
                    dropped_once[0] = False
                    py_model_calls[0] = 0
                    py_srv._peer_public_keys["py_editor"] = {"ed_k1": self.py_editor_kp.public}
                    rec_client = HTTPHandoffClient(
                        "py_editor",
                        proxy_url,
                        keypair=self.py_editor_kp,
                        version="1.0",
                        capabilities=("turn.jsonl", "context.explicit", "context.snapshot"),
                        auto_retry_on_drop=True,
                        max_retries=2,
                    )
                    rec_ch = rec_client.connect(expected_peer_id="py_responder")
                    rec_ch.send("handoff", "测试断包自动恢复", context={"room": "B12"})
                    self.assertTrue(dropped_once[0], "DropOnceProxy never fired for Python client!")
                    q2 = rec_ch.receive()
                    self.assertEqual(q2["kind"], "question")
                    rec_ch.send("answer", "改为 C08", context={"room": "C08"})
                    d2 = rec_ch.receive()
                    self.assertIn("C08", str(d2["text"]))
                    rec_ch.send("accept", "恢复完成")
                    self.assertEqual(py_model_calls[0], 2)
                finally:
                    proxy.shutdown()
                    proxy_thread.join()

    def test_cross_language_compatible_error_handling_matrix(self) -> None:
        node_proc, node_url = self._start_node_server()
        limits = TransportLimits(max_frame_bytes=1024, max_inline_context_bytes=256)
        try:
            with HTTPHandoffServer(
                "py_writer",
                peer_public_keys={
                    "py_editor": {"ed_k1": self.py_editor_kp.public},
                    "mallory": {"ma_k1": self.mallory_kp.public},
                },
                turn_handler=lambda _v, _m: ("question", "ok?", None),
                limits=limits,
            ) as py_srv:
                def collect_error_matrix(base_url: str, responder_id: str) -> dict[str, tuple[int, str]]:
                    results: dict[str, tuple[int, str]] = {}

                    # 1. Missing auth -> 401 UNAUTHORIZED
                    st, doc = _signed_raw_http(
                        "POST", base_url, "/neuralclear/handoff/sessions", kp=None, body=b"{}"
                    )
                    results["unauthenticated"] = (st, doc["error"]["code"])

                    # 2. Unsupported version 0.5 -> 406 UNSUPPORTED_VERSION
                    v_body = json.dumps(
                        {
                            "profile": PROFILE,
                            "version": "0.5",
                            "session": "s_v05",
                            "initiator": "py_editor",
                            "responder": responder_id,
                            "capabilities": ["turn.jsonl"],
                            "modalities": ["text/plain"],
                        }
                    ).encode("utf-8")
                    st, doc = _signed_raw_http(
                        "POST",
                        base_url,
                        "/neuralclear/handoff/sessions",
                        kp=self.py_editor_kp,
                        version="0.5",
                        body=v_body,
                    )
                    results["unsupported_version"] = (st, doc["error"]["code"])

                    # 3. Unsupported capability -> 406 UNSUPPORTED_CAPABILITY
                    c_body = json.dumps(
                        {
                            "profile": PROFILE,
                            "version": "1.0",
                            "session": "s_cap",
                            "initiator": "py_editor",
                            "responder": responder_id,
                            "capabilities": ["unknown.cap"],
                            "modalities": ["text/plain"],
                        }
                    ).encode("utf-8")
                    st, doc = _signed_raw_http(
                        "POST",
                        base_url,
                        "/neuralclear/handoff/sessions",
                        kp=self.py_editor_kp,
                        version="1.0",
                        body=c_body,
                    )
                    results["unsupported_capability"] = (st, doc["error"]["code"])

                    # 4. Spoofed initiator peer binding -> 403 FORBIDDEN_PEER
                    sp_body = json.dumps(
                        {
                            "profile": PROFILE,
                            "version": "1.0",
                            "session": "s_spoof",
                            "initiator": "py_editor",
                            "responder": responder_id,
                            "capabilities": ["turn.jsonl"],
                            "modalities": ["text/plain"],
                        }
                    ).encode("utf-8")
                    st, doc = _signed_raw_http(
                        "POST",
                        base_url,
                        "/neuralclear/handoff/sessions",
                        kp=self.mallory_kp,
                        version="1.0",
                        body=sp_body,
                    )
                    results["forbidden_peer"] = (st, doc["error"]["code"])

                    # Create valid session to probe session-level errors:
                    cl = HTTPHandoffClient(
                        "py_editor",
                        base_url,
                        keypair=self.py_editor_kp,
                        version="1.0",
                        capabilities=("turn.jsonl", "context.explicit", "context.snapshot"),
                    )
                    ch = cl.connect(expected_peer_id=responder_id)
                    sid = cl.handoff.session

                    # 5. Duplicate session ID -> 409 SESSION_CONFLICT
                    dup_body = json.dumps(
                        {
                            "profile": PROFILE,
                            "version": "1.0",
                            "session": sid,
                            "initiator": "py_editor",
                            "responder": responder_id,
                            "capabilities": ["turn.jsonl"],
                            "modalities": ["text/plain"],
                        }
                    ).encode("utf-8")
                    st, doc = _signed_raw_http(
                        "POST",
                        base_url,
                        "/neuralclear/handoff/sessions",
                        kp=self.py_editor_kp,
                        version="1.0",
                        body=dup_body,
                    )
                    results["session_conflict"] = (st, doc["error"]["code"])

                    f1 = ch.send("handoff", "开始测试", context={"room": "B12"})
                    _ = ch.receive()

                    # 6. Unflagged frame replay -> 409 REPLAY_OR_SEQUENCE_ERROR
                    st, doc = _signed_raw_http(
                        "POST",
                        base_url,
                        f"/neuralclear/handoff/sessions/{sid}/frames",
                        kp=self.py_editor_kp,
                        version="1.0",
                        body=f1,
                        extra_headers={"Content-Type": "application/x-ndjson"},
                    )
                    results["replay"] = (st, doc["error"]["code"])

                    # 7. Stale context version -> 409 STALE_CONTEXT_VERSION
                    h_tmp = Handoff("py_editor", responder_id, initiator=True)
                    h_tmp.session = sid
                    h_tmp.seq = 2
                    h_tmp.kind = "question"
                    h_tmp.my_turn = True
                    f3_stale = h_tmp.send("answer", "更新", context={"room": "C08"})
                    st, doc = _signed_raw_http(
                        "POST",
                        base_url,
                        f"/neuralclear/handoff/sessions/{sid}/frames",
                        kp=self.py_editor_kp,
                        version="1.0",
                        body=f3_stale,
                        extra_headers={
                            "Content-Type": "application/x-ndjson",
                            "X-NeuralClear-If-Context-Version": "0",
                        },
                    )
                    results["stale_context"] = (st, doc["error"]["code"])

                    # 8. Cancel then post -> 409 SESSION_CLOSED
                    cl.cancel_session("done")
                    st, doc = _signed_raw_http(
                        "POST",
                        base_url,
                        f"/neuralclear/handoff/sessions/{sid}/frames",
                        kp=self.py_editor_kp,
                        version="1.0",
                        body=f3_stale,
                        extra_headers={"Content-Type": "application/x-ndjson"},
                    )
                    results["session_closed"] = (st, doc["error"]["code"])
                    return results

                py_matrix = collect_error_matrix(py_srv.base_url, "py_writer")
                node_matrix = collect_error_matrix(node_url, "node_writer")
                self.assertEqual(py_matrix, node_matrix)
                self.assertEqual(
                    py_matrix,
                    {
                        "unauthenticated": (401, "UNAUTHORIZED"),
                        "unsupported_version": (406, "UNSUPPORTED_VERSION"),
                        "unsupported_capability": (406, "UNSUPPORTED_CAPABILITY"),
                        "forbidden_peer": (403, "FORBIDDEN_PEER"),
                        "session_conflict": (409, "SESSION_CONFLICT"),
                        "replay": (409, "REPLAY_OR_SEQUENCE_ERROR"),
                        "stale_context": (409, "STALE_CONTEXT_VERSION"),
                        "session_closed": (409, "SESSION_CLOSED"),
                    },
                )
        finally:
            node_proc.terminate()
            node_proc.wait(timeout=5)
            if node_proc.stdout:
                node_proc.stdout.close()
            if node_proc.stderr:
                node_proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
