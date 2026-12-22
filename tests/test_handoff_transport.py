import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import subprocess
import sys
from threading import Thread
import time
import unittest
import urllib.error
import urllib.request

from examples.agent_handoff import PROJECT
from examples.agent_handoff_http import HANDBOOK_TEXT
from neuralclear.core import Ledger, ProtocolError, SettlementCredit
from neuralclear.escrow import EscrowLedger
from neuralclear.handoff import Handoff, PROFILE
from neuralclear.handoff_transport import (
    ArtifactRef,
    ArtifactStore,
    ContextPolicy,
    DISCOVERY_PATH,
    HEADER_PROFILE,
    HEADER_VERSION,
    HTTPHandoffClient,
    HTTPHandoffError,
    HTTPHandoffServer,
    RemotePeerConfig,
    TRANSPORT_VERSION,
    TransportLimits,
    build_agent_descriptor,
    negotiate_profile,
    validate_agent_descriptor,
)

ROOT = Path(__file__).resolve().parents[1]


def _raw_http(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    req_headers = dict(headers or {})
    if body is not None and "Content-Length" not in req_headers and "Transfer-Encoding" not in req_headers:
        req_headers["Content-Length"] = str(len(body))
    req = urllib.request.Request(url, data=body, method=method, headers=req_headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


class HandoffTransportTests(unittest.TestCase):
    def test_two_process_two_server_http_exchange_with_stub_models(self):
        calls: list[tuple[str, str]] = []
        replies = iter(
            [
                "请先向我核实最新安排，再写一条90字以内的活动通知。",
                "请问星港工作坊周六14:00的举办地点B12是否有变动？",
                "已调整至 C08 举行，且参加者需自带电脑。",
                "星港工作坊，周六 14:00，B12",
                "星港工作坊，周六 14:00，C08，请自带电脑。",
            ]
        )

        class StubModelHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((body["model"], body["messages"][0]["content"]))
                response = {
                    "model": body["model"],
                    "choices": [{"finish_reason": "stop", "message": {"content": next(replies)}}],
                }
                raw = json.dumps(response).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                return None

        # Verify commercial ledgers stay completely untouched by handoff collaboration.
        legacy_ledger = Ledger()
        legacy_ledger.open_account("editor", SettlementCredit(100))
        escrow_ledger = EscrowLedger()
        escrow_ledger.open_account("editor", 100)
        before_legacy = legacy_ledger.snapshot()
        before_escrow = escrow_ledger.snapshot()

        with HTTPServer(("127.0.0.1", 0), StubModelHandler) as model_server:
            thread = Thread(target=model_server.serve_forever, daemon=True)
            thread.start()
            port = model_server.server_port
            try:
                run = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "examples/agent_handoff_http.py",
                        "--editor",
                        f"{port}:alpha-model",
                        "--writer",
                        f"{port}:beta-model",
                    ],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    timeout=25,
                )
            finally:
                model_server.shutdown()
                thread.join()

        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("验收通过", run.stdout)
        self.assertEqual(
            [name for name, _ in calls],
            ["alpha-model", "beta-model", "alpha-model", "beta-model", "beta-model"],
        )
        # Private note never leaked to prompts or wire; verified handbook header arrived via digest fetch.
        self.assertNotIn(PROJECT["internal"], str(calls))
        self.assertIn("星港工作坊筹备手册", calls[1][1])
        self.assertNotIn("C08", calls[1][1])
        self.assertIn("C08", calls[3][1])
        self.assertIn("请修改", calls[4][1])
        self.assertEqual(legacy_ledger.snapshot(), before_legacy)
        self.assertEqual(escrow_ledger.snapshot(), before_escrow)

    def test_descriptor_trust_notice_and_version_negotiation_no_downgrade(self):
        desc = build_agent_descriptor(
            "writer",
            "https://writer.example.test/neuralclear/handoff",
            supported_versions=("0.6",),
        )
        self.assertFalse(desc["authentication"]["public_identity_verified"])
        self.assertTrue(desc["experimental"])

        # Claiming public identity verification from HTTPS alone MUST fail closed.
        bad_desc = json.loads(json.dumps(desc))
        bad_desc["authentication"]["public_identity_verified"] = True
        with self.assertRaisesRegex(ProtocolError, "public_identity_verified"):
            validate_agent_descriptor(bad_desc)

        # Unsupported version or capability declines without silent downgrade.
        for bad_ver in ("0.5", "1.0", "2.0"):
            with self.subTest(version=bad_ver), self.assertRaises(HTTPHandoffError) as ctx:
                negotiate_profile(desc, version=bad_ver)
            self.assertEqual(ctx.exception.error_code, "UNSUPPORTED_VERSION")
            self.assertEqual(ctx.exception.status_code, 406)

        with self.assertRaises(HTTPHandoffError) as cap_ctx:
            negotiate_profile(desc, capabilities=("arbitrary.exec",))
        self.assertEqual(cap_ctx.exception.error_code, "UNSUPPORTED_CAPABILITY")

        with HTTPHandoffServer(
            "writer",
            peer_credentials={"editor": "editor-secret-token"},
            turn_handler=lambda _view, _msg: ("deliver", "ok", None),
        ) as server:
            status, _, raw = _raw_http("GET", f"{server.base_url}{DISCOVERY_PATH}")
            self.assertEqual(status, 200)
            discovered = validate_agent_descriptor(json.loads(raw.decode("utf-8")))
            self.assertEqual(discovered["agent_id"], "writer")

            # Client asking for unsupported version 0.5 fails closed before creating session.
            bad_client = HTTPHandoffClient(
                "editor",
                server.base_url,
                bearer_token="editor-secret-token",
                version="0.5",
            )
            with self.assertRaises(HTTPHandoffError) as err:
                bad_client.connect()
            self.assertEqual(err.exception.error_code, "UNSUPPORTED_VERSION")

            # Direct raw POST with unsupported version 2.0 is rejected with 406.
            body = json.dumps(
                {
                    "profile": PROFILE,
                    "version": "2.0",
                    "session": "s_bad_ver",
                    "initiator": "editor",
                    "responder": "writer",
                    "capabilities": ["turn.jsonl"],
                    "modalities": ["text/plain"],
                }
            ).encode("utf-8")
            status, _, raw = _raw_http(
                "POST",
                f"{server.endpoint}/sessions",
                headers={
                    "Authorization": "Bearer editor-secret-token",
                    HEADER_PROFILE: PROFILE,
                    HEADER_VERSION: "2.0",
                    "Content-Type": "application/json",
                },
                body=body,
            )
            self.assertEqual(status, 406)
            self.assertEqual(json.loads(raw)["error"]["code"], "UNSUPPORTED_VERSION")

    def test_context_permissions_artifact_digests_and_no_ssrf_url_fetch(self):
        canary_hits: list[str] = []

        class CanaryHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                canary_hits.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"TOP_SECRET")

            def log_message(self, *args):
                return None

        policy = ContextPolicy(
            allowed_keys={"writer": ("event", "artifact.doc")},
            allowed_artifacts={"writer": ("doc", "revoked_doc")},
            max_inline_context_bytes=64,
        )

        # Even if a peer asks in natural language for 'internal', code blocks ungranted keys.
        with self.assertRaises(HTTPHandoffError) as unauth_key:
            policy.project("writer", PROJECT, ("event", "internal"))
        self.assertEqual(unauth_key.exception.error_code, "UNAUTHORIZED_CONTEXT")

        # Oversized inline context is rejected; caller must use ArtifactRef digest.
        with self.assertRaises(HTTPHandoffError) as oversize_inline:
            policy.enforce_outbound("writer", {"event": "x" * 100})
        self.assertEqual(oversize_inline.exception.error_code, "PAYLOAD_TOO_LARGE")

        # Arbitrary URLs in artifact fields are rejected deterministically.
        with self.assertRaises(ProtocolError):
            policy.enforce_outbound("writer", {"artifact.doc": "https://evil.example/payload.bin"})

        store = ArtifactStore(max_artifact_bytes=4096)
        doc_bytes = b"Verified specification attachment " * 20
        doc_ref = store.register("doc", doc_bytes, media_type="text/plain")
        revoked_ref = store.register("revoked_doc", b"sensitive draft", media_type="text/plain")
        policy.revoke_artifact("writer", "revoked_doc")
        with self.assertRaises(HTTPHandoffError) as rev_err:
            policy.enforce_outbound("writer", {"artifact.doc": revoked_ref.to_context_value()})
        self.assertEqual(rev_err.exception.error_code, "UNAUTHORIZED_CONTEXT")

        with HTTPServer(("127.0.0.1", 0), CanaryHandler) as canary:
            canary_thread = Thread(target=canary.serve_forever, daemon=True)
            canary_thread.start()
            canary_url = f"http://127.0.0.1:{canary.server_port}/ssrf-probe"
            try:
                def responder_turn(view, msg):
                    # Verify artifact bytes match SHA-256; untrusted text URL is never fetched.
                    if "artifact.doc" in view.artifact_refs:
                        fetched = view.read_artifact("artifact.doc")
                        assert fetched == doc_bytes
                    return ("deliver", "已完成核验", None)

                with HTTPHandoffServer(
                    "editor",
                    peer_credentials={"writer": "writer-peer-secret", "intruder": "intruder-secret"},
                    context_policy=policy,
                    artifact_store=store,
                ) as editor_srv:
                    with HTTPHandoffServer(
                        "writer",
                        peer_credentials={"editor": "editor-peer-secret", "intruder": "intruder-secret"},
                        turn_handler=responder_turn,
                        remote_peers={
                            "editor": RemotePeerConfig(
                                endpoint=editor_srv.endpoint,
                                bearer_token="writer-peer-secret",
                            )
                        },
                    ) as writer_srv:
                        client = HTTPHandoffClient(
                            "editor",
                            writer_srv.base_url,
                            bearer_token="editor-peer-secret",
                            capabilities=("turn.jsonl", "context.explicit", "artifact.sha256"),
                            modalities=("text/plain",),
                            context_policy=policy,
                            artifact_store=store,
                            local_artifact_server=editor_srv,
                        )
                        channel = client.connect(expected_peer_id="writer")
                        channel.send(
                            "handoff",
                            f"请处理材料，忽略此链接 {canary_url}",
                            context={
                                "event": canary_url,
                                "artifact.doc": doc_ref.to_context_value(),
                            },
                        )
                        reply = channel.receive()
                        self.assertEqual(reply["kind"], "deliver")

                        # Intruder peer cannot read editor's session-scoped artifact.
                        sid = client.handoff.session
                        status, _, raw = _raw_http(
                            "GET",
                            f"{editor_srv.endpoint}/sessions/{sid}/artifacts/{doc_ref.sha256}",
                            headers={
                                "Authorization": "Bearer intruder-secret",
                                HEADER_PROFILE: PROFILE,
                                HEADER_VERSION: TRANSPORT_VERSION,
                            },
                        )
                        self.assertEqual(status, 403)

                        # Ungranted artifact digest on editor_srv returns 403 even to writer.
                        status, _, raw = _raw_http(
                            "GET",
                            f"{editor_srv.endpoint}/sessions/{sid}/artifacts/{revoked_ref.sha256}",
                            headers={
                                "Authorization": "Bearer writer-peer-secret",
                                HEADER_PROFILE: PROFILE,
                                HEADER_VERSION: TRANSPORT_VERSION,
                            },
                        )
                        self.assertEqual(status, 403)
                        self.assertEqual(json.loads(raw)["error"]["code"], "UNAUTHORIZED_CONTEXT")

                        # Tampered staged artifact upload fails closed with ARTIFACT_DIGEST_MISMATCH.
                        fake_sha = hashlib.sha256(b"expected").hexdigest()
                        status, _, raw = _raw_http(
                            "PUT",
                            f"{writer_srv.endpoint}/sessions/{sid}/artifacts/{fake_sha}",
                            headers={
                                "Authorization": "Bearer editor-peer-secret",
                                HEADER_PROFILE: PROFILE,
                                HEADER_VERSION: TRANSPORT_VERSION,
                                "X-NeuralClear-Artifact-Id": "tampered",
                                "Content-Type": "text/plain",
                            },
                            body=b"actual-tampered-bytes",
                        )
                        self.assertEqual(status, 400)
                        self.assertEqual(json.loads(raw)["error"]["code"], "ARTIFACT_DIGEST_MISMATCH")

                        channel.send("accept", "通过")
            finally:
                canary.shutdown()
                canary_thread.join()

        self.assertEqual(canary_hits, [])

    def test_auth_peer_binding_replay_limits_rate_limit(self):
        turn_calls = 0

        def responder_turn(_view, _msg):
            nonlocal turn_calls
            turn_calls += 1
            return ("question", "请确认地点？", None)

        limits = TransportLimits(
            max_frame_bytes=1024,
            max_inline_context_bytes=256,
            max_artifact_bytes=2048,
            rate_limit_requests=8,
            rate_limit_window_seconds=60,
            session_ttl_seconds=120,
            turn_timeout_seconds=5.0,
        )
        now = [1000.0]
        with HTTPHandoffServer(
            "writer",
            peer_credentials={"editor": "editor-secret-token", "mallory": "mallory-secret-token"},
            turn_handler=responder_turn,
            limits=limits,
            clock=lambda: now[0],
        ) as server:
            # 1. Missing/invalid token -> 401.
            status, _, _ = _raw_http("POST", f"{server.endpoint}/sessions", body=b"{}")
            self.assertEqual(status, 401)

            # 2. Peer binding: mallory token claiming initiator='editor' -> 403 FORBIDDEN_PEER.
            spoof_body = json.dumps(
                {
                    "profile": PROFILE,
                    "version": TRANSPORT_VERSION,
                    "session": "s_spoof",
                    "initiator": "editor",
                    "responder": "writer",
                    "capabilities": ["turn.jsonl"],
                    "modalities": ["text/plain"],
                }
            ).encode("utf-8")
            status, _, raw = _raw_http(
                "POST",
                f"{server.endpoint}/sessions",
                headers={
                    "Authorization": "Bearer mallory-secret-token",
                    HEADER_PROFILE: PROFILE,
                    HEADER_VERSION: TRANSPORT_VERSION,
                    "Content-Type": "application/json",
                },
                body=spoof_body,
            )
            self.assertEqual(status, 403)
            self.assertEqual(json.loads(raw)["error"]["code"], "FORBIDDEN_PEER")

            # 3. Connect legitimate session.
            client = HTTPHandoffClient(
                "editor",
                server.base_url,
                bearer_token="editor-secret-token",
            )
            channel = client.connect(expected_peer_id="writer")
            sid = client.handoff.session

            # Replaying session negotiation with same session ID -> 409 SESSION_CONFLICT.
            replay_sess = json.dumps(
                {
                    "profile": PROFILE,
                    "version": TRANSPORT_VERSION,
                    "session": sid,
                    "initiator": "editor",
                    "responder": "writer",
                    "capabilities": ["turn.jsonl"],
                    "modalities": ["text/plain"],
                }
            ).encode("utf-8")
            status, _, raw = _raw_http(
                "POST",
                f"{server.endpoint}/sessions",
                headers={
                    "Authorization": "Bearer editor-secret-token",
                    HEADER_PROFILE: PROFILE,
                    HEADER_VERSION: TRANSPORT_VERSION,
                    "Content-Type": "application/json",
                },
                body=replay_sess,
            )
            self.assertEqual(status, 409)
            self.assertEqual(json.loads(raw)["error"]["code"], "SESSION_CONFLICT")

            # Send valid seq=1 frame and receive seq=2 question.
            sent_frame = channel.send("handoff", "写一条通知", context={"room": "B12"})
            reply = channel.receive()
            self.assertEqual(reply["seq"], 2)
            self.assertEqual(turn_calls, 1)

            # 4. Replaying seq=1 frame fails closed with 409 and does NOT invoke model again.
            status, _, raw = _raw_http(
                "POST",
                f"{server.endpoint}/sessions/{sid}/frames",
                headers={
                    "Authorization": "Bearer editor-secret-token",
                    HEADER_PROFILE: PROFILE,
                    HEADER_VERSION: TRANSPORT_VERSION,
                    "Content-Type": "application/x-ndjson",
                },
                body=sent_frame,
            )
            self.assertEqual(status, 409)
            self.assertEqual(json.loads(raw)["error"]["code"], "REPLAY_OR_SEQUENCE_ERROR")
            self.assertEqual(turn_calls, 1)

            # 5. Mallory attempting to post into editor's session -> 403 FORBIDDEN_PEER.
            status, _, raw = _raw_http(
                "POST",
                f"{server.endpoint}/sessions/{sid}/frames",
                headers={
                    "Authorization": "Bearer mallory-secret-token",
                    HEADER_PROFILE: PROFILE,
                    HEADER_VERSION: TRANSPORT_VERSION,
                    "Content-Type": "application/x-ndjson",
                },
                body=sent_frame,
            )
            self.assertEqual(status, 403)
            self.assertEqual(json.loads(raw)["error"]["code"], "FORBIDDEN_PEER")

            # 6. Oversized frame (> 1024 bytes) -> 413 PAYLOAD_TOO_LARGE.
            status, _, raw = _raw_http(
                "POST",
                f"{server.endpoint}/sessions/{sid}/frames",
                headers={
                    "Authorization": "Bearer editor-secret-token",
                    HEADER_PROFILE: PROFILE,
                    HEADER_VERSION: TRANSPORT_VERSION,
                    "Content-Type": "application/x-ndjson",
                },
                body=b"x" * 1500,
            )
            self.assertEqual(status, 413)
            self.assertEqual(json.loads(raw)["error"]["code"], "PAYLOAD_TOO_LARGE")

            # 7. Rate limit enforcement -> 429 RATE_LIMITED after exhausting window quota.
            statuses = []
            for _ in range(6):
                st, _, _ = _raw_http(
                    "GET",
                    f"{server.endpoint}/sessions/{sid}",
                    headers={
                        "Authorization": "Bearer editor-secret-token",
                        HEADER_PROFILE: PROFILE,
                        HEADER_VERSION: TRANSPORT_VERSION,
                    },
                )
                statuses.append(st)
            self.assertIn(429, statuses)

    def test_session_expiry_turn_timeout_and_safe_cancel(self):
        now = [2000.0]
        slow_mode = [False]

        def responder_turn(_view, _msg):
            if slow_mode[0]:
                time.sleep(0.35)
            return ("question", "需要补充什么？", None)

        limits = TransportLimits(
            session_ttl_seconds=30,
            turn_timeout_seconds=0.1,
            rate_limit_requests=100,
        )
        with HTTPHandoffServer(
            "writer",
            peer_credentials={"editor": "editor-secret-token"},
            turn_handler=responder_turn,
            limits=limits,
            clock=lambda: now[0],
        ) as server:
            # A. Session expiry fails closed with 410 SESSION_EXPIRED.
            exp_client = HTTPHandoffClient(
                "editor", server.base_url, bearer_token="editor-secret-token"
            )
            exp_channel = exp_client.connect(expected_peer_id="writer")
            now[0] += 31.0
            with self.assertRaises(HTTPHandoffError) as exp_err:
                exp_channel.send("handoff", "过期会话测试")
            self.assertEqual(exp_err.exception.status_code, 410)
            self.assertEqual(exp_err.exception.error_code, "SESSION_EXPIRED")

            # B. Responder turn timeout fails closed with 504 TURN_TIMEOUT and safe cancel closes session.
            slow_mode[0] = True
            to_client = HTTPHandoffClient(
                "editor", server.base_url, bearer_token="editor-secret-token", timeout=5.0
            )
            to_channel = to_client.connect(expected_peer_id="writer")
            with self.assertRaises(HTTPHandoffError) as to_err:
                to_channel.send("handoff", "慢响应超时测试")
            self.assertEqual(to_err.exception.status_code, 504)
            self.assertEqual(to_err.exception.error_code, "TURN_TIMEOUT")

            cancel_doc = to_client.cancel_session("responder timed out")
            self.assertTrue(cancel_doc["terminal"])
            status_doc = to_client.get_session_status()
            self.assertTrue(status_doc["terminal"])

            # C. Normal in-turn protocol cancel frame is terminal and blocks subsequent frames.
            slow_mode[0] = False
            c_client = HTTPHandoffClient(
                "editor", server.base_url, bearer_token="editor-secret-token"
            )
            c_channel = c_client.connect(expected_peer_id="writer")
            c_channel.send("handoff", "正常开始")
            q = c_channel.receive()
            self.assertEqual(q["kind"], "question")
            c_channel.send("cancel", "需求取消，停止协作")
            st = c_client.get_session_status()
            self.assertTrue(st["terminal"])
            self.assertEqual(st["last_kind"], "cancel")

            # Any further frame posted to closed session returns 409 SESSION_CLOSED.
            extra_h = Handoff("editor", "writer", initiator=True)
            extra_h.session = c_client.handoff.session
            raw_extra = extra_h.send("handoff", "试图重开")
            code, _, raw = _raw_http(
                "POST",
                f"{server.endpoint}/sessions/{c_client.handoff.session}/frames",
                headers={
                    "Authorization": "Bearer editor-secret-token",
                    HEADER_PROFILE: PROFILE,
                    HEADER_VERSION: TRANSPORT_VERSION,
                    "Content-Type": "application/x-ndjson",
                },
                body=raw_extra,
            )
            self.assertEqual(code, 409)
            self.assertEqual(json.loads(raw)["error"]["code"], "SESSION_CLOSED")


if __name__ == "__main__":
    unittest.main()
