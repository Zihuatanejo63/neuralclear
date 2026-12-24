"""Integration and security tests for the Pure Inter-Agent Substrate (V1.1):
- 3-Tier Progressive Capability Disclosure + ETag 304 + Ed25519 schema signatures
- Real MCP JSON-RPC 2.0 subprocess server/client bridge + DelegationGrant guards
- Fan-out SharedContextVault + revocable/expiring ContextGrants + delta sync + Node.js interop
- Persistent HTTP/1.1 Keep-Alive AgentSessions + SSE Last-Event-ID replay + Multi-task netted escrow
- L1-L5 layered package facades & 4-way empirical benchmark invariants
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from benchmarks.run_four_way_benchmark import run_benchmark
import neuralclear.adapters as nc_adapters
import neuralclear.collaboration as nc_collaboration
import neuralclear.commerce as nc_commerce
import neuralclear.discovery as nc_discovery
import neuralclear.protocol as nc_protocol
import neuralclear.trust as nc_trust
from neuralclear.core import ProtocolError
from neuralclear.handoff_transport import HTTPHandoffError

ROOT = Path(__file__).resolve().parents[1]


def _seed(n: int) -> bytes:
    return bytes([n]) * 32


class PureSubstrateV11Tests(unittest.TestCase):
    def test_layered_package_facades_and_vision_scope(self) -> None:
        # Verify all L1-L5 subpackages expose their core primitives cleanly
        self.assertTrue(hasattr(nc_protocol, "SharedContextVault"))
        self.assertTrue(hasattr(nc_discovery, "ProgressiveCatalog"))
        self.assertTrue(hasattr(nc_collaboration, "PersistentSessionHTTPServer"))
        self.assertTrue(hasattr(nc_trust, "verify_receipt"))
        self.assertTrue(hasattr(nc_commerce, "StrictEscrowLedger"))
        self.assertTrue(hasattr(nc_adapters, "MCPCapabilityBridge"))

        # Verify VISION.md strictly scopes NeuralClear to pure inter-agent infrastructure
        vision_text = (ROOT / "VISION.md").read_text(encoding="utf-8")
        self.assertNotIn("build The One afterward", vision_text)
        self.assertIn("Pure Underlying Infrastructure", vision_text)

    def test_progressive_disclosure_tiers_etag_304_and_ed25519_verification(self) -> None:
        signer = nc_trust.PeerKeyPair.from_seed("provider_hub", "ph_k1", _seed(41))
        specs = [
            nc_discovery.CapabilitySpec(
                capability_id=f"domain_{i % 4}.skill_{i:03d}",
                domain=f"domain_{i % 4}",
                summary=(
                    "三维 Blender 工业渲染与材质校准"
                    if i == 7
                    else f"Automated capability #{i:03d} for structured tasks."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "scene_ref": {"type": "string"},
                        "samples": {"type": "integer", "default": 256},
                    },
                    "required": ["scene_ref"],
                },
            )
            for i in range(60)
        ]
        full_dump_bytes = len(
            json.dumps([s.unsigned_detail_payload() for s in specs], ensure_ascii=False).encode(
                "utf-8"
            )
        )
        catalog = nc_discovery.ProgressiveCatalog(
            "provider_hub",
            "http://127.0.0.1:9999/neuralclear/handoff",
            specs=specs,
            signer=signer,
        )

        with nc_discovery.ProgressiveDiscoveryHTTPServer(catalog) as srv:
            client = nc_discovery.ProgressiveDiscoveryClient(
                srv.base_url, trusted_public_key=signer.public
            )
            t0 = client.fetch_tier0_summary()
            t0_bytes = len(json.dumps(t0).encode("utf-8"))
            self.assertLess(t0_bytes, 450)
            self.assertLess(t0_bytes, full_dump_bytes * 0.05)
            self.assertEqual(t0["capability_count"], 60)
            self.assertFalse(t0["public_identity_verified"])

            t1 = client.search_tier1(query="Blender 渲染", limit=5)
            self.assertEqual(t1["total_matched"], 1)
            matched_id = t1["items"][0]["capability_id"]
            self.assertEqual(matched_id, "domain_3.skill_007")
            self.assertNotIn("input_schema", t1["items"][0])

            t2 = client.fetch_tier2_schema(matched_id)
            self.assertIn("input_schema", t2)
            bytes_after_first = client.wire_bytes_received

            # Repeat fetch must hit HTTP 304 Not Modified with 0 body bytes added
            t2_cached = client.fetch_tier2_schema(matched_id)
            self.assertEqual(t2, t2_cached)
            self.assertEqual(client.cache_hits_304, 1)
            self.assertEqual(client.wire_bytes_received, bytes_after_first)

            # Tampered Tier 2 schema must fail Ed25519 / sha256 verification
            tampered = dict(t2)
            tampered["summary"] = "Tampered summary"
            with self.assertRaises(ProtocolError):
                nc_discovery.verify_capability_detail(tampered, trusted_public_key=signer.public)

    def test_real_mcp_jsonrpc_subprocess_bridge_and_delegation_guard(self) -> None:
        root_kp = nc_trust.PeerKeyPair.from_seed("alice_agent", "al_k1", _seed(51))
        mid_kp = nc_trust.PeerKeyPair.from_seed("coord_agent", "co_k1", _seed(52))
        exec_kp = nc_trust.PeerKeyPair.from_seed("worker_agent", "wo_k1", _seed(53))
        trusted_keys = {
            "alice_agent": {"al_k1": root_kp.public},
            "coord_agent": {"co_k1": mid_kp.public},
            "worker_agent": {"wo_k1": exec_kp.public},
        }

        with nc_adapters.MCPStdioClient(
            command=[sys.executable, "-m", "neuralclear.adapters.mcp", "--demo-server"],
            cwd=str(ROOT),
        ) as mcp_client:
            init_res = mcp_client.initialize()
            self.assertEqual(init_res["serverInfo"]["name"], "neuralclear-demo-mcp")

            resources = mcp_client.list_resources()
            self.assertEqual(len(resources), 1)
            res_body = mcp_client.read_resource("mcp://demo/zoning-rules")
            self.assertIn("Shibuya", res_body[0]["text"])

            # Only allowlist calc_unit_economics; internal_admin_wipe MUST remain unexposed
            catalog = nc_discovery.ProgressiveCatalog(
                "mcp_gateway", "http://127.0.0.1:9998/neuralclear/handoff"
            )
            bridge = nc_adapters.MCPCapabilityBridge(
                mcp_client,
                allowed_tools=["calc_unit_economics"],
                trusted_delegation_keys=trusted_keys,
            )
            registered = bridge.sync_into_catalog(catalog)
            self.assertEqual(registered, ["mcp.calc_unit_economics"])
            with self.assertRaises(ProtocolError):
                catalog.tier2_detail("mcp.internal_admin_wipe")

            # Valid 2-hop attenuated delegation chain permits scoped arguments
            now = int(time.time())
            g1 = nc_collaboration.issue_delegation_grant(
                grant_id="dg_1",
                root_session="sess_mcp_1",
                issuer_keypair=root_kp,
                delegate="coord_agent",
                max_depth=3,
                deadline=now + 600,
                cost_limit=100,
                allowed_context_keys=[
                    "monthly_revenue_jpy",
                    "monthly_opex_jpy",
                    "capex_jpy",
                    "extra_note",
                ],
            )
            g2 = nc_collaboration.issue_delegation_grant(
                grant_id="dg_2",
                root_session="sess_mcp_1",
                issuer_keypair=mid_kp,
                delegate="worker_agent",
                max_depth=2,
                deadline=now + 300,
                cost_limit=50,
                allowed_context_keys=[
                    "monthly_revenue_jpy",
                    "monthly_opex_jpy",
                    "capex_jpy",
                ],
                parent_grant=g1,
            )
            out = bridge.invoke_guarded(
                "mcp.calc_unit_economics",
                {
                    "monthly_revenue_jpy": 3_200_000,
                    "monthly_opex_jpy": 2_200_000,
                    "capex_jpy": 15_000_000,
                },
                executor_agent="worker_agent",
                delegation_chain=[g1, g2],
            )
            parsed = json.loads(out["content"][0]["text"])
            self.assertEqual(parsed["monthly_margin_jpy"], 1_000_000)
            self.assertEqual(parsed["payback_months"], 15.0)

            # Out-of-scope argument key rejected by attenuated delegation guard
            with self.assertRaises(ProtocolError):
                bridge.invoke_guarded(
                    "mcp.calc_unit_economics",
                    {
                        "monthly_revenue_jpy": 3_200_000,
                        "monthly_opex_jpy": 2_200_000,
                        "capex_jpy": 15_000_000,
                        "extra_note": "disallowed_in_hop_2",
                    },
                    executor_agent="worker_agent",
                    delegation_chain=[g1, g2],
                )

            # Unallowlisted internal tool rejected even if called directly
            with self.assertRaises(ProtocolError):
                bridge.invoke_guarded("mcp.internal_admin_wipe", {})

    def test_shared_context_vault_fanout_revocation_deltas_and_node_interop(self) -> None:
        orch_kp = nc_trust.PeerKeyPair.from_seed("orchestrator", "or_k1", _seed(61))
        design_kp = nc_trust.PeerKeyPair.from_seed("design_py", "de_k1", _seed(62))
        node_seed = _seed(63)
        node_kp = nc_trust.PeerKeyPair.from_seed("eng_node", "en_k1", node_seed)
        intruder_kp = nc_trust.PeerKeyPair.from_seed("intruder", "in_k1", _seed(64))

        trusted = {
            "orchestrator": {"or_k1": orch_kp.public},
            "design_py": {"de_k1": design_kp.public},
            "eng_node": {"en_k1": node_kp.public},
            "intruder": {"in_k1": intruder_kp.public},
        }
        now = 1_800_000_000.0
        clock_val = [now]

        vault = nc_protocol.SharedContextVault("vault_fanout", "orchestrator")
        vault.update_entries(
            {
                "project.title": "Tokyo Shibuya Flagship",
                "design.brief": "Minimalist hinoki wood + matte steel",
                "eng.stack": "Static HTML + edge worker",
                "owner.secret_key": "TOP_SECRET_NEVER_SHARE",
            }
        )
        blueprint_bytes = b"CAD_FLOORPLAN_V1_SHIBUYA_62SQM"
        vault.put_artifact("cad_plan", blueprint_bytes, media_type="application/octet-stream")

        g_design = nc_protocol.issue_context_grant(
            grant_id="g_design_1",
            vault_id="vault_fanout",
            issuer_keypair=orch_kp,
            grantee="design_py",
            allowed_keys=["project.title", "design.*"],
            allowed_artifacts=["cad_plan"],
            access="propose_delta",
            expires_at=int(now) + 600,
        )
        g_node = nc_protocol.issue_context_grant(
            grant_id="g_node_1",
            vault_id="vault_fanout",
            issuer_keypair=orch_kp,
            grantee="eng_node",
            allowed_keys=["project.title", "eng.*", "design.approved_layout"],
            allowed_artifacts=["cad_plan"],
            access="read",
            expires_at=int(now) + 600,
        )

        with nc_protocol.SharedContextHTTPServer(
            vault, trusted_peer_keys=trusted, clock=lambda: clock_val[0]
        ) as srv:
            design_client = nc_protocol.SharedContextHTTPClient(
                srv.base_url, "vault_fanout", keypair=design_kp, grant=g_design
            )
            s1 = design_client.sync_delta()
            self.assertEqual(
                set(s1["entries"].keys()), {"project.title", "design.brief"}
            )
            self.assertNotIn("owner.secret_key", design_client.local_entries)
            self.assertEqual(design_client.fetch_artifact("cad_plan"), blueprint_bytes)

            # Requesting ungranted key explicitly must return 403 UNAUTHORIZED_CONTEXT
            with self.assertRaises(HTTPHandoffError) as ctx_err:
                design_client.sync_delta(keys=["owner.secret_key"])
            self.assertEqual(ctx_err.exception.status_code, 403)
            self.assertEqual(ctx_err.exception.error_code, "UNAUTHORIZED_CONTEXT")

            # Stolen grant token used by intruder with intruder's own Ed25519 key -> 403
            stolen_client = nc_protocol.SharedContextHTTPClient(
                srv.base_url, "vault_fanout", keypair=intruder_kp, grant=g_design
            )
            with self.assertRaises(HTTPHandoffError) as st_err:
                stolen_client.sync_delta()
            self.assertEqual(st_err.exception.status_code, 403)
            self.assertEqual(st_err.exception.error_code, "UNAUTHORIZED_CONTEXT")

            # Stale base_revision delta rejected with 409 STALE_CONTEXT_VERSION
            with self.assertRaises(HTTPHandoffError) as stale_err:
                design_client.propose_delta(
                    {"design.approved_layout": "bar_counter_north"}, base_revision=0
                )
            self.assertEqual(stale_err.exception.status_code, 409)
            self.assertEqual(stale_err.exception.error_code, "STALE_CONTEXT_VERSION")

            # Valid delta from design_py advances vault revision
            delta_res = design_client.propose_delta(
                {"design.approved_layout": "bar_counter_north"}
            )
            self.assertTrue(delta_res["accepted"])

            # Real Node.js client (sdk_js/neuralclear_v1.mjs) pulls authorized slice + artifact + delta!
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
                cfg_path = Path(tf.name)
                json.dump(
                    {
                        "base_url": srv.base_url,
                        "vault_id": "vault_fanout",
                        "peer_id": "eng_node",
                        "key_id": "en_k1",
                        "seed_hex": node_seed.hex(),
                        "issuer_id": "orchestrator",
                        "issuer_key_id": "or_k1",
                        "issuer_pub_hex": orch_kp.public.hex(),
                        "now_sec": int(now),
                        "grant": g_node,
                        "artifact_id": "cad_plan",
                    },
                    tf,
                )
            try:
                proc = subprocess.run(
                    ["node", str(ROOT / "sdk_js/neuralclear_v1.mjs"), "--shared-context-client", str(cfg_path)],
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    check=True,
                )
                node_out = json.loads(proc.stdout.strip())
                self.assertTrue(node_out["ok"])
                self.assertTrue(node_out["second_unchanged"])
                self.assertEqual(
                    node_out["entries"]["design.approved_layout"], "bar_counter_north"
                )
                self.assertNotIn("owner.secret_key", node_out["entries"])
                self.assertEqual(node_out["artifact_text"], blueprint_bytes.decode("utf-8"))
            finally:
                cfg_path.unlink(missing_ok=True)

            # Grant expiry -> 403 GRANT_EXPIRED
            clock_val[0] = now + 700
            with self.assertRaises(HTTPHandoffError) as exp_err:
                design_client.sync_delta()
            self.assertEqual(exp_err.exception.error_code, "GRANT_EXPIRED")

            # Grant revocation -> 403 GRANT_REVOKED
            clock_val[0] = now + 10
            vault.revoke_grant("g_design_1")
            with self.assertRaises(HTTPHandoffError) as rev_err:
                design_client.sync_delta()
            self.assertEqual(rev_err.exception.error_code, "GRANT_REVOKED")

    def test_persistent_keepalive_sse_and_multitask_netted_escrow(self) -> None:
        owner_kp = nc_trust.PeerKeyPair.from_seed("owner_alice", "oa_k1", _seed(71))
        buyer_kp = nc_trust.PeerKeyPair.from_seed("buyer_agent", "ba_k1", _seed(72))
        prov_kp = nc_trust.PeerKeyPair.from_seed("provider_agent", "pa_k1", _seed(73))
        arb_kp = nc_trust.PeerKeyPair.from_seed("arb_node", "an_k1", _seed(74))
        rcpt_seed = _seed(75)
        rcpt_pub = nc_trust.PeerKeyPair.from_seed("clearing", "cl_k1", rcpt_seed).public

        trusted = {
            "owner_alice": {"oa_k1": owner_kp.public},
            "buyer_agent": {"ba_k1": buyer_kp.public},
            "provider_agent": {"pa_k1": prov_kp.public},
        }
        ledger = nc_commerce.StrictEscrowLedger(
            currency="CC",
            arbitrator_keys={"an_k1": ("Ed25519", arb_kp.public)},
            provider_keys={"provider_agent": {"pa_k1": ("Ed25519", prov_kp.public)}},
            mandate_keys={"oa_k1": ("owner_alice", "Ed25519", owner_kp.public)},
        )
        ledger.open_account("owner_alice", 1000)
        ledger.open_account("provider_agent", 0)

        mandate = nc_trust.issue_mandate(
            {
                "mandate_id": "m_persistent_1",
                "owner": "owner_alice",
                "agent": "buyer_agent",
                "currency": "CC",
                "allowed_capabilities": ["code.module"],
                "max_per_task": 300,
                "max_daily": 1000,
                "max_total": 1000,
                "valid_until": 2_000_000_000,
                "requires_human_approval_above": 300,
            },
            owner_kp.seed,
            owner_kp.key_id,
            algorithm="Ed25519",
        )
        quote = {
            "transaction_id": "tx_net_session_1",
            "buyer": "owner_alice",
            "provider": "provider_agent",
            "amount": 200,  # Reserve 200 CC + 5 fee; actual 4 tasks = 120 CC + 2 fee -> 83 CC refunded!
            "fee": 5,
        }

        def _handler(
            _cid: str,
            task_id: str,
            t_seq: int,
            prompt: str,
            ctx: dict[str, str],
            emit_progress,
        ) -> nc_collaboration.TaskExecutionOutput:
            emit_progress(f"analyzing {task_id}")
            return nc_collaboration.TaskExecutionOutput(
                text=f"Completed {task_id} (seq={t_seq}, lang={ctx.get('lang', 'py')}): {prompt}",
                units=30,
                context_updates={"last_completed": task_id},
            )

        with nc_collaboration.PersistentSessionHTTPServer(
            "provider_agent",
            peer_public_keys=trusted,
            task_handler=_handler,
            signing_keypair=prov_kp,
        ) as srv:
            client = nc_collaboration.PersistentSessionClient(
                srv.base_url, responder_id="provider_agent", keypair=buyer_kp
            )
            client.open_channel(
                "chan_net_01",
                initial_context={"lang": "python3"},
                ledger=ledger,
                quote=quote,
                mandate=mandate,
                capability_for_mandate="code.module",
                trusted_peer_keys=trusted,
            )

            # Start a concurrent live SSE follower starting after event 1
            live_events: list[nc_collaboration.SSEEvent] = []
            sse_thread = threading.Thread(
                target=lambda: live_events.extend(client.stream_sse_live(last_event_id=1)),
                daemon=True,
            )
            sse_thread.start()

            for i in range(1, 5):
                client.run_task(f"mod_{i}", f"Build submodule {i}")

            # Poll SSE cursor twice over the Keep-Alive socket to verify Last-Event-ID deduplication
            first_batch = client.poll_sse_events(since_event_id=0)
            second_batch = client.poll_sse_events()  # uses updated self.last_event_id
            self.assertGreaterEqual(len(first_batch), 9)
            self.assertEqual(second_batch, [])

            settled_res = client.close_and_settle_net(
                fee=2, receipt_key=rcpt_seed, receipt_key_id="cl_k1"
            )
            sse_thread.join(timeout=3.0)

            # 1 connection for Keep-Alive client (open + 4 tasks + 2 SSE polls + close = 8 HTTP requests!)
            # + 1 connection for dedicated live SSE follower = 2 total TCP connections!
            self.assertEqual(client.http_requests_made, 8)
            self.assertEqual(srv.tcp_connections_accepted, 2)
            self.assertTrue(any(ev.event_type == "session_closed" for ev in live_events))

            settlement = settled_res["settlement"]
            self.assertEqual(settlement["task_count_metered"], 4)
            self.assertEqual(settlement["net_amount"], 120)
            snap = ledger.snapshot()
            self.assertEqual(snap["balances"]["provider_agent"], 120)
            self.assertEqual(snap["fee_pool"], 2)
            self.assertEqual(snap["balances"]["owner_alice"], 1000 - 122)
            self.assertEqual(snap["held"], 0)

            # Verify netted 4-task receipt in both Python CLI verifier and Node.js SDK verifier!
            rcpt = settlement["receipt"]
            chain = settlement["chain"]
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                r_file = td_path / "receipt.json"
                c_file = td_path / "chain.json"
                k_file = td_path / "pub.key"
                r_file.write_text(json.dumps(rcpt), encoding="utf-8")
                c_file.write_text(json.dumps(chain), encoding="utf-8")
                k_file.write_bytes(rcpt_pub)

                py_ver = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "neuralclear.verify",
                        str(r_file),
                        str(c_file),
                        "--key-id",
                        "cl_k1",
                        "--algorithm",
                        "Ed25519",
                        "--key-file",
                        str(k_file),
                    ],
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(py_ver.stdout.strip(), "VALID")

                js_check = (
                    "import fs from 'node:fs';"
                    f"import {{ verifyEscrowReceipt }} from '{(ROOT / 'sdk_js/neuralclear_v1.mjs').as_posix()}';"
                    f"const r = JSON.parse(fs.readFileSync('{r_file.as_posix()}', 'utf8'));"
                    f"const c = JSON.parse(fs.readFileSync('{c_file.as_posix()}', 'utf8'));"
                    f"const k = fs.readFileSync('{k_file.as_posix()}');"
                    "verifyEscrowReceipt(r, c, { cl_k1: ['Ed25519', k] });"
                    "console.log('JS_NETTED_RECEIPT_VALID');"
                )
                js_ver = subprocess.run(
                    ["node", "--input-type=module", "-e", js_check],
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(js_ver.stdout.strip(), "JS_NETTED_RECEIPT_VALID")

    def test_four_way_empirical_benchmark_invariants(self) -> None:
        report = run_benchmark(tasks_per_specialist=2)
        modes = report["modes"]
        m1 = modes["mode1_ui_polling"]
        m2 = modes["mode2_stateless_full_context"]
        m3 = modes["mode3_plain_a2a_forwarding"]
        m4 = modes["mode4_neuralclear_substrate"]

        self.assertLess(m4["wire_bytes_total"], m2["wire_bytes_total"] * 0.20)
        self.assertLess(m4["wire_bytes_total"], m3["wire_bytes_total"] * 0.50)
        self.assertLess(m4["schema_or_dom_prompt_bytes"], m1["schema_or_dom_prompt_bytes"] * 0.10)
        self.assertLess(m4["schema_or_dom_prompt_bytes"], m2["schema_or_dom_prompt_bytes"] * 0.05)
        self.assertEqual(m4["private_keys_exposed_to_peers"], 0)
        self.assertTrue(m4["cryptographic_receipt_verified"])


if __name__ == "__main__":
    unittest.main()
