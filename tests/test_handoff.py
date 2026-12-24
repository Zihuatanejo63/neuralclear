import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import subprocess
import sys
from threading import Thread
import unittest

from examples.agent_handoff import PROJECT
from neuralclear.core import ProtocolError
from neuralclear.handoff import Handoff, LIMIT


class HandoffTests(unittest.TestCase):
    def test_spec_transcript(self):
        spec = (Path(__file__).resolve().parents[1] / "SPEC.md").read_text(encoding="utf-8")
        frames = spec.split("```jsonl\n", 1)[1].split("```", 1)[0].splitlines(True)
        self.assertEqual(len(frames), 5)
        for raw in frames:
            msg = json.loads(raw)
            if self.b.my_turn:
                sent = self.b.send(msg["kind"], msg["text"], context=msg["context"])
                self.assertEqual(json.loads(sent), msg)
            else:
                self.assertEqual(self.b.receive(raw.encode()), msg)
        self.assertEqual(msg["kind"], "accept")
        self.assertEqual(self.b.seq, 5)

    def setUp(self):
        self.a = Handoff("a", "b", initiator=True)
        self.b = Handoff("b", "a", initiator=False)

    def test_utf8_turns_and_revision(self):
        for kind in ("handoff", "question", "answer", "deliver", "revise", "deliver", "accept"):
            sender, receiver = (self.a, self.b) if self.a.my_turn else (self.b, self.a)
            msg = receiver.receive(sender.send(kind, "请继续\n上一项工作"))
            self.assertEqual(msg["text"], "请继续\n上一项工作")
        with self.assertRaises(ProtocolError):
            self.b.send("deliver", "extra")

    def test_invalid_frames_do_not_advance_or_bind(self):
        frame = self.a.send("handoff", "hello")
        for change in (
            {"seq": True},
            {"from": "x"},
            {"to": "x"},
            {"profile": "v2"},
            {"grant": "admin"},
            {"kind": "accept"},
            {"context": {"x": 1}},
            {"session": ""},
            {"text": " "},
        ):
            with self.subTest(change=change), self.assertRaises(ProtocolError):
                self.b.receive(json.dumps(dict(json.loads(frame), **change)).encode() + b"\n")
        for bad in (
            b"\xff\n",
            frame[:-1],
            frame + frame,
            b'{"seq":1,' + frame[1:],
            b"a" * LIMIT + b"\n",
        ):
            with self.assertRaises(ProtocolError):
                self.b.receive(bad)
        self.assertIsNone(self.b.session)
        self.b.receive(frame)
        with self.assertRaises(ProtocolError):
            self.b.receive(frame)
        with self.assertRaises(ProtocolError):
            self.b.send("deliver", "ok", context={"x": "y"})
        reply = self.b.send("deliver", "ok")
        with self.assertRaises(ProtocolError):
            self.a.receive(reply.replace(self.a.session.encode(), b"other"))
        self.a.receive(reply)

    def test_cancel_is_terminal(self):
        self.b.receive(self.a.send("handoff", "draft"))
        self.a.receive(self.b.send("cancel", "not available"))
        with self.assertRaises(ProtocolError):
            self.a.send("handoff", "again")

    def test_process_exchange_with_stub_models(self):
        calls = []
        replies = iter(
            [
                "写通知，先核实安排",
                "地点有变化吗？",
                "改到 C08，需自带电脑",
                "星港工作坊，周六 14:00，B12",
                "星港工作坊，周六 14:00，C08，自带电脑",
            ]
        )

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((body["model"], body["messages"][0]["content"]))
                response = {
                    "model": body["model"],
                    "choices": [{"finish_reason": "stop", "message": {"content": next(replies)}}],
                }
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(response).encode())

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = server.server_port
            try:
                run = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "examples/agent_handoff.py",
                        "--editor",
                        f"{port}:alpha",
                        "--writer",
                        f"{port}:beta",
                    ],
                    cwd=Path(__file__).resolve().parents[1],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("验收通过", run.stdout)
        self.assertEqual([name for name, _ in calls], ["alpha", "beta", "alpha", "beta", "beta"])
        self.assertNotIn(PROJECT["internal"], str(calls))
        self.assertNotIn("C08", calls[1][1])
        self.assertIn("地点有变化吗", calls[2][1])
        self.assertIn("C08", calls[3][1])
        self.assertNotIn("B12", calls[3][1])
        self.assertIn("请修改", calls[4][1])
