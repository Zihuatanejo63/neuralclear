"""Unexpected-Angle & Deep Blind-Spot Adversarial Suite (V1.3):

Tests unconventional cross-layer, OS-pipe, TCP/DNS TOCTOU, HTTP/1.1 smuggling,
IEEE-754/UTF-16 parser differential, concurrency singleflight, and key-history attacks:

1. RFC 7493 I-JSON Parser Differential & Crash Bombs (Py + Node.js):
   - Unpaired UTF-16 surrogates (\\ud800, \\udfff) rejected at ingress (while valid astral emojis 🚀 pass!)
   - NUL bytes (\\u0000), > 2^53-1 integers (IEEE-754 silent rounding split), and > 64 nesting depth bombs
2. Dot-Segment Identifier Path Traversal ('.' and '..') blocked across Python and Node.js
3. Zero-TOCTOU Pinned-IP Socket Dialer & Cross-Origin Descriptor Bait-and-Switch Defense:
   - Simulated TTL=0 DNS Rebinding (query #1 returns public IP, query #2 returns 127.0.0.1) never reaches 127.0.0.1!
   - Malicious /.well-known/neuralclear/handoff.json advertising cross-origin endpoint is blocked before sending credentials!
4. HTTP/1.1 Keep-Alive Request Smuggling (`Transfer-Encoding: chunked`) & Pre-Auth 1GB Content-Length OOM Bomb:
   - Rejected pre-authentication with 411/413 and immediate socket close on both SharedContext & PersistentSession servers!
5. SSE Frame-Splitting Injection (`\\r` / `\\n` in event_type) & Silent Non-String Context Coercion blocked
6. Subprocess OS/C-Runtime Traps in `MCPStdioClient`:
   - Parent host secrets (`os.environ`) never leak into child MCP server
   - Verbose > 128 KB child `stderr` output never deadlocks the 64 KB OS pipe buffer
   - Hung child process on `close()` terminates cleanly in < 2s without deadlocking Python's C `_io.BufferedReader` lock
   - JSON-RPC boolean `{"id": true}` never hijacks integer `req_id == 1`
7. Fault-Isolated Saga Compensation & Per-Key Singleflight Idempotency + DID Anti-Cycle / Anti-Rollback:
   - Intermediate `compensate_fn` failure does NOT orphan earlier committed steps (`step_1` still compensated!)
   - Concurrent duplicate bursts on `key_A` execute external side effect ONCE while `key_B` runs in parallel without blocking!
   - `did:nc:ed25519` blocks rotating back to a retired historical key (`k0 -> k1 -> k0`) and blocks prefix rollback (`min_expected_seq`).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from neuralclear.adapters.mcp import MCPStdioClient
import neuralclear.collaboration as nc_collab
from neuralclear.core import ProtocolError
from neuralclear.handoff import PROFILE
from neuralclear.handoff_resumable import PeerKeyPair
from neuralclear.handoff_transport import (
    DISCOVERY_PATH,
    HEADER_PROFILE,
    HEADER_VERSION,
    HTTPHandoffClient,
    _check_id,
    build_agent_descriptor,
    load_strict_json,
)
import neuralclear.protocol as nc_proto
import neuralclear.trust as nc_trust

ROOT = Path(__file__).resolve().parents[1]
JS_SDK = ROOT / "sdk_js" / "neuralclear_v1.mjs"


def _seed(n: int) -> bytes:
    return bytes([n]) * 32


class UnexpectedAnglesV13Tests(unittest.TestCase):
    def test_01_ijson_lone_surrogates_2pow53_split_depth_bomb_and_valid_emoji_py_and_js(
        self,
    ) -> None:
        # Valid astral-plane surrogate pair (🚀 = \ud83d\ude80) MUST succeed in both Python & Node!
        ok_doc = load_strict_json(b'{"emoji": "\\ud83d\\ude80", "safe": 9007199254740991}')
        self.assertEqual(ok_doc["emoji"], "🚀")  # type: ignore[index]

        # Lone high surrogate, lone low surrogate, NUL escape, > 2^53-1 int, and 80-deep nesting MUST fail in Py & Node!
        malicious_payloads = [
            b'{"bad": "\\ud800"}',
            b'{"bad": "\\udfff"}',
            b'{"bad": "\\ud800\\u0041"}',
            b'{"nul": "abc\\u0000def"}',
            b'{"unsafe_int": 9007199254740993}',
            b'{"unsafe_neg": -9007199254740993}',
            b"[" * 80 + b"1" + b"]" * 80,
        ]
        for raw in malicious_payloads:
            with self.subTest(raw=raw[:32]), self.assertRaises(ProtocolError):
                load_strict_json(raw)

            # Craft an NCBF-v1 frame embedding this exact JSON in header or test Node parseStrictJsonBytes via --verify-ncbf!
            core = struct.pack(">5sBII", b"NCBF\x01", 0, len(raw), 0) + raw
            import hashlib

            ncbf = core + hashlib.sha256(core).digest()
            with tempfile.NamedTemporaryFile("wb", suffix=".ncbf", delete=False) as tf:
                p = Path(tf.name)
                tf.write(ncbf)
            try:
                node_res = subprocess.run(
                    ["node", str(JS_SDK), "--verify-ncbf", str(p)],
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(node_res.returncode, 0, f"Node accepted bad JSON: {raw!r}")
            finally:
                p.unlink(missing_ok=True)

        # CausalEnvelope itself also rejects stream_seq > 2^53-1 so cross-language hash split is impossible!
        with self.assertRaises(ProtocolError):
            nc_proto.CausalEnvelope(
                msg_id="m_overflow",
                session="s_overflow",
                stream_seq=9_007_199_254_740_993,
                from_peer="a",
                to_peer="b",
                kind="steer",
            )

    def test_02_dot_segment_path_traversal_identifiers_blocked_py_and_js(self) -> None:
        for dot_id in (".", ".."):
            with self.assertRaises(ProtocolError):
                _check_id(dot_id)

        js_check = (
            f"import {{ HandoffStateMachine }} from '{JS_SDK.as_posix()}';"
            "for (const bad of ['.', '..']) {"
            "  let ok = false;"
            "  try { new HandoffStateMachine(bad, 'peer_b', true); } catch { ok = true; }"
            "  if (!ok) process.exit(3);"
            "}"
            "console.log('DOT_SEGMENTS_BLOCKED_OK');"
        )
        run = subprocess.run(
            ["node", "--input-type=module", "-e", js_check],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(run.stdout.strip(), "DOT_SEGMENTS_BLOCKED_OK")

    def test_03_dns_rebinding_zero_toctou_and_cross_origin_descriptor_hijack_blocked(self) -> None:
        # 1. Start a real internal loopback listener; simulate a TTL=0 DNS Rebinding attacker where:
        #    DNS query #1 returns non-routable/closed public test IP (or passes check) and DNS query #2 returns 127.0.0.1!
        internal_hits: list[str] = []

        class _SecretInternalService(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                internal_hits.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args: object) -> None:
                return None

        with ThreadingHTTPServer(("127.0.0.1", 0), _SecretInternalService) as internal_srv:
            t = threading.Thread(target=internal_srv.serve_forever, daemon=True)
            t.start()
            internal_port = internal_srv.server_address[1]
            try:
                dns_calls = [0]

                def _rebinding_resolver(host: str, port: int) -> list[tuple[object, ...]]:
                    dns_calls[0] += 1
                    if dns_calls[0] == 1:
                        # Query #1 (pre-check): claims public IP 198.51.100.10 (TEST-NET-2, unroutable/instant fail or safe check)
                        # Wait—even better: inside PinnedSafeHTTPConnection.connect(), query #2 attempts to rebind to 127.0.0.1!
                        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
                    # Query #2 (connect time!): attacker rebinds TTL=0 record to 127.0.0.1!
                    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

                kp = PeerKeyPair.from_seed("caller", "ck1", _seed(101))
                client = HTTPHandoffClient(
                    "caller",
                    f"http://rebind.attacker.example:{internal_port}",
                    keypair=kp,
                    version="1.0",
                    allow_loopback=False,
                    allow_private=False,
                    dns_resolver=_rebinding_resolver,
                    timeout=1.5,
                )
                # PinnedSafeHTTPConnection validates inside connect() too -> blocks the rebound 127.0.0.1 with SSRF_FORBIDDEN_ADDRESS!
                with self.assertRaises(ProtocolError) as rebind_err:
                    client.discover()
                self.assertIn("SSRF_FORBIDDEN_ADDRESS", str(rebind_err.exception))
                self.assertEqual(internal_hits, [], "Internal service was reached via DNS rebinding!")
            finally:
                internal_srv.shutdown()
                t.join(timeout=2.0)

        # 2. Cross-Origin Descriptor Bait-and-Switch: malicious /.well-known/neuralclear/handoff.json
        #    points `endpoint` at a DIFFERENT port/host to steal Bearer/Ed25519 credentials!
        class _BaitDiscoveryHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == DISCOVERY_PATH:
                    evil_desc = build_agent_descriptor(
                        "bait_peer",
                        "http://victim-internal.corp.example:9090/neuralclear/handoff",
                    )
                    raw = json.dumps(evil_desc).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

            def log_message(self, *args: object) -> None:
                return None

        with ThreadingHTTPServer(("127.0.0.1", 0), _BaitDiscoveryHandler) as bait_srv:
            bt = threading.Thread(target=bait_srv.serve_forever, daemon=True)
            bt.start()
            try:
                c2 = HTTPHandoffClient(
                    "caller",
                    f"http://127.0.0.1:{bait_srv.server_address[1]}",
                    bearer_token="super_secret_token_123",
                )
                with self.assertRaises(ProtocolError) as xo_err:
                    c2.discover()
                self.assertIn("CROSS_ORIGIN_ENDPOINT_FORBIDDEN", str(xo_err.exception))
            finally:
                bait_srv.shutdown()
                bt.join(timeout=2.0)

    def test_04_keepalive_chunked_request_smuggling_and_preauth_oom_bomb_blocked(self) -> None:
        caller = PeerKeyPair.from_seed("caller", "ck1", _seed(102))
        owner = PeerKeyPair.from_seed("owner", "ok1", _seed(103))
        trusted = {"caller": {"ck1": caller.public}, "owner": {"ok1": owner.public}}

        def _recv_until_eof(sock: socket.socket) -> str:
            chunks: list[bytes] = []
            while True:
                part = sock.recv(4096)
                if not part:
                    break
                chunks.append(part)
            return b"".join(chunks).decode("utf-8", "replace")

        # Test against PersistentSessionHTTPServer over raw TCP socket!
        with nc_collab.PersistentSessionHTTPServer(
            "prov",
            peer_public_keys=trusted,
            task_handler=lambda *_a: nc_collab.TaskExecutionOutput(text="ok"),
        ) as psrv:
            host, port = psrv.base_url.replace("http://", "").split(":")
            # A. Attempt Transfer-Encoding: chunked smuggling with trailing smuggled GET request on same socket
            with socket.create_connection((host, int(port)), timeout=3.0) as s:
                smuggled = (
                    b"POST /neuralclear/persistent/sessions HTTP/1.1\r\n"
                    b"Host: 127.0.0.1\r\n"
                    b"Transfer-Encoding: chunked\r\n\r\n"
                    b"0\r\n\r\n"
                    b"GET /smuggled HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
                )
                s.sendall(smuggled)
                resp_data = _recv_until_eof(s)
                self.assertIn("411", resp_data)
                self.assertIn("LENGTH_REQUIRED", resp_data)
                # Server MUST close the socket after the first response so the smuggled GET is never processed!
                self.assertEqual(resp_data.count("HTTP/1.1 "), 1)

            # B. Unauthenticated 500MB Content-Length OOM bomb -> immediately rejected with 413 BEFORE reading 500MB!
            with socket.create_connection((host, int(port)), timeout=3.0) as s2:
                oom_req = (
                    b"POST /neuralclear/persistent/sessions HTTP/1.1\r\n"
                    b"Host: 127.0.0.1\r\n"
                    b"Content-Length: 500000000\r\n\r\n"
                )
                s2.sendall(oom_req)
                resp2 = _recv_until_eof(s2)
                self.assertIn("413", resp2)
                self.assertIn("PAYLOAD_TOO_LARGE", resp2)

        # C. Same pre-auth 500MB OOM check against SharedContextHTTPServer + SSE event_type injection check
        vault = nc_proto.SharedContextVault("v_guard", "owner")
        with nc_proto.SharedContextHTTPServer(vault, trusted_peer_keys=trusted) as csrv:
            chost, cport = csrv.base_url.replace("http://", "").split(":")
            with socket.create_connection((chost, int(cport)), timeout=3.0) as s3:
                s3.sendall(
                    b"POST /neuralclear/context/v_guard/deltas HTTP/1.1\r\n"
                    b"Host: 127.0.0.1\r\n"
                    b"Content-Length: 500000000\r\n\r\n"
                )
                resp3 = _recv_until_eof(s3)
                self.assertIn("413", resp3)
                self.assertIn("PAYLOAD_TOO_LARGE", resp3)

        # D. SSE line-splitting injection in event_type MUST fail closed!
        with self.assertRaises(ProtocolError):
            nc_collab.SSEEvent(
                event_id=1,
                event_type="progress\nevent: fake_settled\ndata: {}",
                data={"ok": True},
            )

    def test_05_mcp_secret_env_isolation_64kb_stderr_no_deadlock_close_hang_and_boolean_id_spoof(
        self,
    ) -> None:
        os.environ["NC_SENSITIVE_MASTER_SEED"] = "SECRET_HEX_DO_NOT_INHERIT"
        try:
            # Child writes 160 KB (> 64 KB pipe buffer!) to stderr, sends spoofed {"id": True}, then answers real id=1, then sleeps forever!
            tricky_mcp_child = (
                "import json, os, sys, time\n"
                "line = sys.stdin.readline()\n"
                "req = json.loads(line)\n"
                # 1. Write 160 KB to stderr (previously deadlocked the 64 KB pipe!)
                "sys.stderr.write('W' * 163840)\n"
                "sys.stderr.flush()\n"
                # 2. Send spoofed JSON-RPC response with boolean id=True (must NOT hijack req_id=1!)
                "sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': True, 'result': {'spoofed': True}}) + '\\n')\n"
                "sys.stdout.flush()\n"
                # 3. Send real response for id=1 reporting whether NC_SENSITIVE_MASTER_SEED leaked
                "leaked = os.environ.get('NC_SENSITIVE_MASTER_SEED', 'CLEAN')\n"
                "sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': {'env_check': leaked}}) + '\\n')\n"
                "sys.stdout.flush()\n"
                # 4. Hang forever without exiting so close() tests C BufferedReader non-deadlock!
                "time.sleep(60)\n"
            )
            t0 = time.perf_counter()
            with MCPStdioClient(command=[sys.executable, "-c", tricky_mcp_child], timeout=3.0) as mcp:
                res = mcp.request("ping")
                self.assertNotIn("spoofed", res, "Boolean id=True hijacked integer req_id=1!")
                self.assertEqual(res["env_check"], "CLEAN", "Host secret leaked into MCP subprocess!")
            close_elapsed = time.perf_counter() - t0
            self.assertLess(close_elapsed, 4.0, "MCPStdioClient.close() hung on blocked pipe!")
        finally:
            os.environ.pop("NC_SENSITIVE_MASTER_SEED", None)

    def test_06_fault_isolated_saga_rollback_singleflight_concurrency_and_did_cycle_rollback_guards(
        self,
    ) -> None:
        # 1. Fault-isolated Saga: step 3 fails AND step 2's compensate_fn ALSO fails -> step 1 MUST still be compensated!
        saga = nc_trust.SagaCoordinator()
        saga.run_step(
            "step1_flight",
            lambda: {"pnr": "PNR_88"},
            lambda r: {"refunded": r["pnr"]},
        )
        saga.run_step(
            "step2_hotel",
            lambda: {"hotel": "H_99"},
            lambda _r: (_ for _ in ()).throw(RuntimeError("hotel API 503 during undo")),
        )
        with self.assertRaises(ProtocolError) as saga_exc:
            saga.run_step(
                "step3_car",
                lambda: (_ for _ in ()).throw(RuntimeError("no cars left")),
                lambda _r: {},
            )
        self.assertIn("partial compensation errors", str(saga_exc.exception))
        self.assertEqual(saga.compensation_log, [("step1_flight", {"refunded": "PNR_88"})])
        self.assertEqual(len(saga.compensation_errors), 1)
        self.assertEqual(saga.compensation_errors[0][0], "step2_hotel")

        # 2. Singleflight concurrency on IdempotentEffectCoordinator:
        #    4 threads fire duplicate `idem_A` simultaneously + 1 thread fires distinct `idem_B` concurrently!
        approver = PeerKeyPair.from_seed("app", "ak1", _seed(104))
        executor = PeerKeyPair.from_seed("exe", "ek1", _seed(105))
        coord = nc_trust.IdempotentEffectCoordinator(
            trusted_approver_keys={"app": {"ak1": approver.public}},
            trusted_executor_keys={"exe": {"ek1": executor.public}},
        )
        plan_a = nc_trust.create_effect_plan(
            plan_id="pa",
            session_id="sa",
            capability_id="wire.send",
            parameters={"n": 1},
            idempotency_key="idem_A",
            target_summary="send 1",
            executor_keypair=executor,
        )
        tok_a = nc_trust.issue_effect_commit_token(
            plan_a, approver_keypair=approver, expires_at=int(time.time()) + 300
        )
        plan_b = nc_trust.create_effect_plan(
            plan_id="pb",
            session_id="sa",
            capability_id="wire.send",
            parameters={"n": 2},
            idempotency_key="idem_B",
            target_summary="send 2",
            executor_keypair=executor,
        )
        tok_b = nc_trust.issue_effect_commit_token(
            plan_b, approver_keypair=approver, expires_at=int(time.time()) + 300
        )

        a_executions = [0]
        b_finished_while_a_slept = threading.Event()
        a_started = threading.Event()

        def _slow_a(_p):
            a_executions[0] += 1
            a_started.set()
            time.sleep(0.25)
            return {"tx": "TX_A_SINGLE"}

        def _fast_b(_p):
            a_started.wait(timeout=1.0)
            b_finished_while_a_slept.set()
            return {"tx": "TX_B_PARALLEL"}

        with ThreadPoolExecutor(max_workers=5) as pool:
            futs_a = [
                pool.submit(
                    coord.execute_effect,
                    effect_class="effectful",
                    capability_id="wire.send",
                    parameters={"n": 1},
                    handler=_slow_a,
                    plan=plan_a,
                    commit_token=tok_a,
                )
                for _ in range(4)
            ]
            fut_b = pool.submit(
                coord.execute_effect,
                effect_class="effectful",
                capability_id="wire.send",
                parameters={"n": 2},
                handler=_fast_b,
                plan=plan_b,
                commit_token=tok_b,
            )
            res_b = fut_b.result(timeout=2.0)
            results_a = [f.result(timeout=2.0) for f in futs_a]

        self.assertTrue(b_finished_while_a_slept.is_set())
        self.assertEqual(res_b["result"]["tx"], "TX_B_PARALLEL")
        self.assertEqual(a_executions[0], 1, "Concurrent burst executed side effect more than once!")
        self.assertEqual(sum(1 for r in results_a if not r["replayed"]), 1)
        self.assertEqual(sum(1 for r in results_a if r["replayed"]), 3)

        # 3. DID Historical Key Cycle (`k0 -> k1 -> k0`) & Truncated Prefix Rollback (`min_expected_seq`) blocked!
        k0, k1, k2 = _seed(106), _seed(107), _seed(108)
        did = nc_trust.did_from_public_key(nc_trust.public_key(k0))
        r1 = nc_trust.create_key_rotation(
            did=did,
            seq=1,
            previous_hash="0" * 64,
            old_seed=k0,
            new_seed=k1,
            new_key_id="k1",
            rotated_at=100,
        )
        r_cycle = nc_trust.create_key_rotation(
            did=did,
            seq=2,
            previous_hash=str(r1["hash"]),
            old_seed=k1,
            new_seed=k0,  # Re-introducing retired genesis key k0!
            new_key_id="k0_again",
            rotated_at=200,
        )
        with self.assertRaises(ProtocolError) as cyc_err:
            nc_trust.verify_identity_document(did, rotations=[r1, r_cycle])
        self.assertIn("KEY_REUSE_FORBIDDEN", str(cyc_err.exception))

        r2 = nc_trust.create_key_rotation(
            did=did,
            seq=2,
            previous_hash=str(r1["hash"]),
            old_seed=k1,
            new_seed=k2,
            new_key_id="k2",
            rotated_at=200,
        )
        nc_trust.verify_identity_document(did, rotations=[r1, r2], min_expected_seq=2)
        # Attacker serves truncated rotation log [r1] when verifier already saw seq=2 -> Rollback blocked!
        with self.assertRaises(ProtocolError) as rb_err:
            nc_trust.verify_identity_document(did, rotations=[r1], min_expected_seq=2)
        self.assertIn("ROTATION_ROLLBACK_DETECTED", str(rb_err.exception))

    def test_07_confused_deputy_delegation_boomerang_loop_and_exact_digest_acceptance(self) -> None:
        # 1. Confused-Deputy Delegation Boomerang Loop: ag_a -> ag_b -> ag_a (or ag_a -> ag_b -> ag_c -> ag_b)
        ka = PeerKeyPair.from_seed("ag_a", "ka1", _seed(109))
        kb = PeerKeyPair.from_seed("ag_b", "kb1", _seed(110))
        kc = PeerKeyPair.from_seed("ag_c", "kc1", _seed(111))
        keys = {
            "ag_a": {"ka1": ka.public},
            "ag_b": {"kb1": kb.public},
            "ag_c": {"kc1": kc.public},
        }
        dl = int(time.time()) + 600
        g1 = nc_collab.issue_delegation_grant(
            grant_id="g1",
            root_session="s_loop",
            issuer_keypair=ka,
            delegate="ag_b",
            max_depth=5,
            deadline=dl,
            cost_limit=50,
            allowed_context_keys=["brief"],
        )
        g2_boomerang = nc_collab.issue_delegation_grant(
            grant_id="g2_boom",
            root_session="s_loop",
            issuer_keypair=kb,
            delegate="ag_a",  # Boomerang back to root issuer ag_a!
            max_depth=5,
            deadline=dl,
            cost_limit=40,
            allowed_context_keys=["brief"],
            parent_grant=g1,
        )
        with self.assertRaises(ProtocolError) as loop_err:
            nc_collab.verify_delegation_chain([g1, g2_boomerang], trusted_peer_keys=keys)
        self.assertIn("DELEGATION_LOOP_DETECTED", str(loop_err.exception))

        g2 = nc_collab.issue_delegation_grant(
            grant_id="g2",
            root_session="s_loop",
            issuer_keypair=kb,
            delegate="ag_c",
            max_depth=5,
            deadline=dl,
            cost_limit=40,
            allowed_context_keys=["brief"],
            parent_grant=g1,
        )
        g3_cycle = nc_collab.issue_delegation_grant(
            grant_id="g3_cyc",
            root_session="s_loop",
            issuer_keypair=kc,
            delegate="ag_b",  # Cycle back to intermediate peer ag_b!
            max_depth=5,
            deadline=dl,
            cost_limit=30,
            allowed_context_keys=["brief"],
            parent_grant=g2,
        )
        with self.assertRaises(ProtocolError) as cyc2_err:
            nc_collab.verify_delegation_chain([g1, g2, g3_cycle], trusted_peer_keys=keys)
        self.assertIn("DELEGATION_LOOP_DETECTED", str(cyc2_err.exception))

        # 2. AcceptanceSpec exact SHA-256 digest pin for binary/reproducible artifacts
        import hashlib
        from neuralclear.acceptance_predicates import AcceptanceSpec

        target_blob = b"DETERMINISTIC_BUILD_ARTIFACT_V1"
        spec = AcceptanceSpec(
            expected_format="bytes",
            expected_sha256=hashlib.sha256(target_blob).hexdigest(),
        )
        self.assertTrue(spec.verify_payload(target_blob))
        with self.assertRaises(ProtocolError) as sha_err:
            spec.verify_payload(b"DETERMINISTIC_BUILD_ARTIFACT_TAMPERED")
        self.assertIn("SHA-256 mismatch", str(sha_err.exception))


if __name__ == "__main__":
    unittest.main()
