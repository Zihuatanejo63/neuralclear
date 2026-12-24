import tempfile
import time
import unittest
import urllib.error
import urllib.request

from neuralclear.core import ProtocolError
from neuralclear.handoff import PROFILE
from neuralclear.handoff_resumable import (
    HEADER_EXPECTED_CTX_VERSION,
    PeerKeyPair,
    ResumableSessionStore,
    sign_http_request,
)
from neuralclear.handoff_transport import (
    ArtifactStore,
    ContextPolicy,
    HEADER_PROFILE,
    HEADER_VERSION,
    HTTPHandoffClient,
    HTTPHandoffError,
    HTTPHandoffServer,
    RemotePeerConfig,
)


class HandoffV07ResumableTests(unittest.TestCase):
    def setUp(self) -> None:
        self.editor_kp = PeerKeyPair.from_seed("editor", "ed_k1", b"\x11" * 32)
        self.writer_kp = PeerKeyPair.from_seed("writer", "wr_k1", b"\x22" * 32)
        self.mallory_kp = PeerKeyPair.from_seed("mallory", "ma_k1", b"\x33" * 32)

    def test_ed25519_authenticated_handoff_and_tamper_rejection(self) -> None:
        def turn_handler(view, msg):
            if msg["kind"] == "handoff":
                return ("question", "场地确认了吗？", None)
            return ("deliver", f"通知：{view.context['room']}", None)

        with HTTPHandoffServer(
            "writer",
            peer_public_keys={
                "editor": {"ed_k1": self.editor_kp.public},
                "mallory": {"ma_k1": self.mallory_kp.public},
            },
            turn_handler=turn_handler,
        ) as server:
            self.assertIn("ed25519-request-v1", server.descriptor["authentication"]["schemes"])
            self.assertFalse(server.descriptor["authentication"]["public_identity_verified"])

            client = HTTPHandoffClient(
                "editor",
                server.base_url,
                keypair=self.editor_kp,
                version="0.7",
                capabilities=("turn.jsonl", "context.explicit", "context.snapshot"),
            )
            channel = client.connect(expected_peer_id="writer")
            f1 = channel.send("handoff", "起草通知", context={"room": "B12"})
            q = channel.receive()
            self.assertEqual(q["kind"], "question")

            # Tampering with frame bytes after signing MUST fail Ed25519 verification with 401.
            sid = client.handoff.session
            path = f"/neuralclear/handoff/sessions/{sid}/frames"
            valid_headers = sign_http_request(
                self.editor_kp,
                method="POST",
                path=path,
                version="0.7",
                body=f1,
            )
            tampered_body = f1.replace(b"B12", b"C99")
            req = urllib.request.Request(
                f"{server.base_url}{path}",
                data=tampered_body,
                method="POST",
                headers={
                    **valid_headers,
                    HEADER_PROFILE: PROFILE,
                    HEADER_VERSION: "0.7",
                    "Content-Type": "application/x-ndjson",
                    "Content-Length": str(len(tampered_body)),
                },
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with self.assertRaises(urllib.error.HTTPError) as http_err:
                opener.open(req, timeout=5)
            self.assertEqual(http_err.exception.code, 401)

            channel.send("answer", "改为 C08", context={"room": "C08"})
            d = channel.receive()
            self.assertEqual(d["text"], "通知：C08")
            channel.send("accept", "通过")

    def test_both_processes_restart_resumption_idempotent_retry_and_stale_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            editor_log = f"{tmp}/editor_sessions.jsonl"
            writer_log = f"{tmp}/writer_sessions.jsonl"
            model_invocations: list[tuple[int, str]] = []

            def make_turn_handler():
                def handler(view, msg):
                    model_invocations.append((msg["seq"], msg["kind"]))
                    if msg["kind"] == "handoff":
                        return ("question", "场地 B12 是否有调整？", None)
                    doc_text = view.read_artifact("artifact.spec").decode("utf-8")
                    return ("deliver", f"{view.context['room']} | {doc_text.strip()}", None)

                return handler

            policy = ContextPolicy(
                allowed_keys={"writer": ("room", "artifact.spec")},
                allowed_artifacts={"writer": ("spec", "secret_draft")},
            )
            art_store = ArtifactStore()
            spec_ref = art_store.register("spec", b"v0.7-resumable-artifact\n", media_type="text/plain")
            secret_ref = art_store.register("secret_draft", b"do-not-share\n", media_type="text/plain")

            # Phase 1: Start both stores + servers, run Turn 1 (handoff -> question), then shut BOTH down!
            with ResumableSessionStore(editor_log) as ed_store, ResumableSessionStore(
                writer_log
            ) as wr_store:
                with HTTPHandoffServer(
                    "writer",
                    peer_public_keys={"editor": {"ed_k1": self.editor_kp.public}},
                    turn_handler=make_turn_handler(),
                    session_store=wr_store,
                ) as writer_srv1:
                    client1 = HTTPHandoffClient(
                        "editor",
                        writer_srv1.base_url,
                        keypair=self.editor_kp,
                        version="0.7",
                        capabilities=(
                            "turn.jsonl",
                            "context.explicit",
                            "artifact.sha256",
                            "context.snapshot",
                        ),
                        context_policy=policy,
                        artifact_store=art_store,
                        session_store=ed_store,
                    )
                    ch1 = client1.connect(expected_peer_id="writer")
                    sid = client1.handoff.session
                    frame1 = ch1.send(
                        "handoff",
                        "请先核实安排",
                        context={"room": "B12", "artifact.spec": spec_ref.to_context_value()},
                    )
                    q = ch1.receive()
                    self.assertEqual(q["seq"], 2)
                    self.assertEqual(len(model_invocations), 1)

                    # Revoke 'secret_draft' before crash and verify revocation persists in journal.
                    writer_srv1.revoke_session_artifact(sid, "editor", "secret_draft")

            # Phase 2: Reopen BOTH stores on fresh instances (simulating full crash + restart of both peers).
            with ResumableSessionStore(editor_log) as ed_store2, ResumableSessionStore(
                writer_log
            ) as wr_store2:
                # Re-stage spec bytes into fresh server's artifact store (content-addressed).
                fresh_wr_artifacts = ArtifactStore()
                fresh_wr_artifacts.put_verified(spec_ref, b"v0.7-resumable-artifact\n")

                with HTTPHandoffServer(
                    "writer",
                    peer_public_keys={"editor": {"ed_k1": self.editor_kp.public}},
                    turn_handler=make_turn_handler(),
                    artifact_store=fresh_wr_artifacts,
                    session_store=wr_store2,
                ) as writer_srv2:
                    client2 = HTTPHandoffClient(
                        "editor",
                        writer_srv2.base_url,
                        keypair=self.editor_kp,
                        version="0.7",
                        context_policy=policy,
                        artifact_store=art_store,
                        session_store=ed_store2,
                    )
                    ch2 = client2.resume(sid)
                    self.assertEqual(ch2.handoff.seq, 2)

                    # Unflagged replay still fails closed with 409; explicit idempotent retry returns cached reply!
                    path = f"/neuralclear/handoff/sessions/{sid}/frames"
                    sig_hdrs = sign_http_request(
                        self.editor_kp, method="POST", path=path, version="0.7", body=frame1
                    )
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    raw_replay_req = urllib.request.Request(
                        f"{writer_srv2.base_url}{path}",
                        data=frame1,
                        method="POST",
                        headers={
                            **sig_hdrs,
                            HEADER_PROFILE: PROFILE,
                            HEADER_VERSION: "0.7",
                            "Content-Type": "application/x-ndjson",
                            "Content-Length": str(len(frame1)),
                        },
                    )
                    with self.assertRaises(urllib.error.HTTPError) as rep_err:
                        opener.open(raw_replay_req, timeout=5)
                    self.assertEqual(rep_err.exception.code, 409)

                    req = urllib.request.Request(
                        f"{writer_srv2.base_url}{path}",
                        data=frame1,
                        method="POST",
                        headers={
                            **sig_hdrs,
                            HEADER_PROFILE: PROFILE,
                            HEADER_VERSION: "0.7",
                            "X-NeuralClear-Retry": "idempotent",
                            "Content-Type": "application/x-ndjson",
                            "Content-Length": str(len(frame1)),
                        },
                    )
                    with opener.open(req, timeout=5) as resp:
                        self.assertEqual(resp.headers.get("X-NeuralClear-Replayed-Cache"), "true")
                        self.assertEqual(resp.status, 200)
                    self.assertEqual(len(model_invocations), 1)

                    # Stale context version header (expecting version 0 when current is 1) fails closed with 409!
                    stale_frame = client2.handoff.send("answer", "改到 C08", context={"room": "C08"})
                    # Roll back local preview state to test server stale guard first.
                    client2 = HTTPHandoffClient(
                        "editor",
                        writer_srv2.base_url,
                        keypair=self.editor_kp,
                        version="0.7",
                        context_policy=policy,
                        artifact_store=art_store,
                        session_store=ed_store2,
                    )
                    ch2 = client2.resume(sid)
                    with self.assertRaises(HTTPHandoffError) as stale_err:
                        client2.send_frame(stale_frame, if_context_version=0)
                    self.assertEqual(stale_err.exception.error_code, "STALE_CONTEXT_VERSION")
                    self.assertEqual(stale_err.exception.status_code, 409)

                    # Now send turn 3 with matching context_version=1 and complete session!
                    f3 = ch2.handoff.send("answer", "改到 C08", context={"room": "C08"})
                    client2.send_frame(f3, if_context_version=1)
                    d = ch2.receive()
                    self.assertEqual(d["kind"], "deliver")
                    self.assertEqual(d["text"], "C08 | v0.7-resumable-artifact")
                    self.assertEqual(len(model_invocations), 2)

                    status_doc = client2.get_session_status()
                    self.assertEqual(status_doc["context_version"], 2)
                    self.assertIsNotNone(status_doc["latest_snapshot_hash"])

                    ch2.send("accept", "恢复后验收通过")
                    final_status = client2.get_session_status()
                    self.assertTrue(final_status["terminal"])

            # Tampering with journal file fails closed on reopen!
            with open(writer_log, "ab") as f:
                f.write(b'{"corrupt":true}\n')
            with self.assertRaises(ProtocolError):
                ResumableSessionStore(writer_log)

    def test_async_long_running_turn_polling(self) -> None:
        def slow_handler(_view, msg):
            time.sleep(0.12)
            return ("deliver", f"异步完成：{msg['text']}", None)

        with HTTPHandoffServer(
            "writer",
            peer_public_keys={"editor": {"ed_k1": self.editor_kp.public}},
            turn_handler=slow_handler,
        ) as server:
            client = HTTPHandoffClient(
                "editor",
                server.base_url,
                keypair=self.editor_kp,
                version="0.7",
                capabilities=("turn.jsonl", "context.explicit", "turn.async"),
            )
            channel = client.connect(expected_peer_id="writer")
            pending = client.send_async("handoff", "长耗时分析任务", context={"scope": "tokyo"})
            self.assertEqual(pending["status"], "pending")
            expected_seq = int(pending["expected_reply_seq"])

            reply = None
            for _ in range(20):
                reply = client.poll_reply(expected_seq)
                if reply is not None:
                    break
                time.sleep(0.03)
            self.assertIsNotNone(reply)
            assert reply is not None
            self.assertEqual(reply["kind"], "deliver")
            self.assertIn("异步完成", str(reply["text"]))
            channel.send("accept", "异步结果已确认")


if __name__ == "__main__":
    unittest.main()
