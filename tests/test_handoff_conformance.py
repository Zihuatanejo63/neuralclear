import json
from pathlib import Path
import shutil
import subprocess
import unittest

from neuralclear.core import ProtocolError
from neuralclear.handoff import Handoff
from neuralclear.handoff_transport import (
    ArtifactRef,
    ArtifactStore,
    ContextPolicy,
    HTTPHandoffError,
    HTTPHandoffServer,
    negotiate_profile,
    validate_agent_descriptor,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "handoff_v06.json"
NODE_SCRIPT = ROOT / "tests" / "conformance" / "handoff_v06_node.mjs"


class HandoffV06ConformanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    def test_python_conformance_vectors(self) -> None:
        base_desc = self.fixture["descriptor_cases"][0]["descriptor"]

        for case in self.fixture["descriptor_cases"]:
            with self.subTest(descriptor=case["name"]):
                if case["valid"]:
                    validate_agent_descriptor(case["descriptor"])
                else:
                    with self.assertRaises(ProtocolError):
                        validate_agent_descriptor(case["descriptor"])

        for case in self.fixture["negotiation_cases"]:
            with self.subTest(negotiation=case["name"]):
                req = case["request"]
                if case["valid"]:
                    negotiate_profile(
                        base_desc,
                        profile=req["profile"],
                        version=req["version"],
                        capabilities=req["capabilities"],
                        modalities=req["modalities"],
                    )
                else:
                    with self.assertRaises(HTTPHandoffError) as err:
                        negotiate_profile(
                            base_desc,
                            profile=req["profile"],
                            version=req["version"],
                            capabilities=req["capabilities"],
                            modalities=req["modalities"],
                        )
                    self.assertEqual(err.exception.error_code, case["expected_code"])

        for case in self.fixture["transcript_cases"]:
            with self.subTest(transcript=case["name"]):
                responder = Handoff(case["responder"], case["initiator"], initiator=False)

                def replay_case() -> dict[str, object]:
                    last: dict[str, object] = {}
                    for raw_str in case["frames"]:
                        raw = raw_str.encode("utf-8")
                        if responder.my_turn:
                            parsed = responder.receive  # unused branch marker
                            del parsed
                            msg_in = json.loads(raw_str)
                            out = responder.send(
                                msg_in["kind"], msg_in["text"], context=msg_in["context"]
                            )
                            last = json.loads(out.decode("utf-8"))
                        else:
                            last = responder.receive(raw)
                    return last

                if case["valid"]:
                    final_msg = replay_case()
                    self.assertEqual(final_msg["kind"], case["expected_final_kind"])
                    self.assertEqual(responder.seq, case["expected_seq"])
                else:
                    with self.assertRaises(ProtocolError):
                        replay_case()

        for case in self.fixture["artifact_policy_cases"]:
            with self.subTest(artifact_policy=case["name"]):
                policy = ContextPolicy(
                    allowed_keys={case["peer"]: case["allowed_keys"]},
                    allowed_artifacts={case["peer"]: case["allowed_artifacts"]},
                    max_inline_context_bytes=case["max_inline_context_bytes"],
                )
                for rev in case["revoked_artifacts"]:
                    policy.revoke_artifact(case["peer"], rev)
                store = ArtifactStore()

                def check_case() -> None:
                    refs = policy.enforce_outbound(case["peer"], case["context"])
                    for ref in refs:
                        assert isinstance(ref, ArtifactRef)
                        if case["artifact_utf8"] is None:
                            raise ProtocolError("missing artifact bytes")
                        store.verify_bytes(ref, case["artifact_utf8"].encode("utf-8"))

                if case["valid"]:
                    check_case()
                else:
                    with self.assertRaises(ProtocolError):
                        check_case()

    @unittest.skipIf(shutil.which("node") is None, "Node.js runtime not installed")
    def test_independent_nodejs_vector_and_live_http_interop(self) -> None:
        vec_run = subprocess.run(
            ["node", str(NODE_SCRIPT), "--vectors", str(FIXTURE_PATH)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(vec_run.returncode, 0, vec_run.stderr)
        self.assertIn("CONFORMANCE_OK cases=23", vec_run.stdout)

        seen_artifacts: list[str] = []

        def responder_turn(view, msg):
            if msg["kind"] == "handoff":
                raw = view.read_artifact("artifact.handbook")
                seen_artifacts.append(raw.decode("utf-8"))
                return ("question", "场地 B12 是否已确认？", None)
            room = view.context.get("room", "")
            return ("deliver", f"活动将于 {room} 举行。", None)

        with HTTPHandoffServer(
            "py_writer",
            peer_credentials={"node_editor": "node-to-python-token"},
            turn_handler=responder_turn,
        ) as server:
            live_run = subprocess.run(
                [
                    "node",
                    str(NODE_SCRIPT),
                    "--client-run",
                    server.base_url,
                    "node-to-python-token",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=15,
            )

        self.assertEqual(live_run.returncode, 0, live_run.stderr)
        self.assertIn("INTEROP_OK seq=5", live_run.stdout)
        self.assertEqual(len(seen_artifacts), 1)
        self.assertIn("cross-language verified handbook", seen_artifacts[0])


if __name__ == "__main__":
    unittest.main()
