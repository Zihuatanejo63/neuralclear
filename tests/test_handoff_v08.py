import time
import unittest

from neuralclear.core import ProtocolError
from neuralclear.handoff_delegation import (
    CandidatePeer,
    DelegationCoordinator,
    SubtaskSpec,
    from_a2a_agent_card,
    issue_delegation_grant,
    select_peers,
    to_a2a_agent_card,
    verify_delegation_chain,
)
from neuralclear.handoff_resumable import PeerKeyPair
from neuralclear.handoff_transport import (
    HTTPHandoffError,
    HTTPHandoffServer,
    TransportLimits,
    build_agent_descriptor,
)


class HandoffV08DelegationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.owner_kp = PeerKeyPair.from_seed("planner", "pl_k1", b"\x41" * 32)
        self.coord_kp = PeerKeyPair.from_seed("architect", "ar_k1", b"\x42" * 32)
        self.site_kp = PeerKeyPair.from_seed("site_agent", "si_k1", b"\x43" * 32)
        self.budget_kp = PeerKeyPair.from_seed("budget_agent", "bu_k1", b"\x44" * 32)
        self.slow_kp = PeerKeyPair.from_seed("slow_agent", "sl_k1", b"\x45" * 32)
        self.trusted_keys = {
            "planner": {"pl_k1": self.owner_kp.public},
            "architect": {"ar_k1": self.coord_kp.public},
            "site_agent": {"si_k1": self.site_kp.public},
            "budget_agent": {"bu_k1": self.budget_kp.public},
            "slow_agent": {"sl_k1": self.slow_kp.public},
        }

    def test_signed_delegation_chain_attenuation_and_depth_bounds(self) -> None:
        now = 1_800_000_000
        root_grant = issue_delegation_grant(
            grant_id="g_root",
            root_session="sess_tokyo_cafe",
            issuer_keypair=self.owner_kp,
            delegate="architect",
            max_depth=2,
            deadline=now + 600,
            cost_limit=2000,
            allowed_context_keys=("city", "budget_jpy", "style"),
        )
        sub_grant = issue_delegation_grant(
            grant_id="g_site",
            root_session="sess_tokyo_cafe",
            issuer_keypair=self.coord_kp,
            delegate="site_agent",
            max_depth=2,
            deadline=now + 300,
            cost_limit=800,
            allowed_context_keys=("city", "style"),
            parent_grant=root_grant,
        )
        leaf = verify_delegation_chain(
            [root_grant, sub_grant], trusted_peer_keys=self.trusted_keys, now=now + 10
        )
        self.assertEqual(leaf["depth"], 2)
        self.assertEqual(leaf["allowed_context_keys"], ["city", "style"])

        # Attempting a 3rd hop when max_depth=2 MUST fail closed.
        with self.assertRaisesRegex(ProtocolError, "depth limit exceeded"):
            issue_delegation_grant(
                grant_id="g_too_deep",
                root_session="sess_tokyo_cafe",
                issuer_keypair=self.site_kp,
                delegate="budget_agent",
                max_depth=2,
                deadline=now + 100,
                cost_limit=100,
                allowed_context_keys=("city",),
                parent_grant=sub_grant,
            )

        # Attempting to widen context permissions ('private_passport') or deadline or cost MUST fail closed.
        with self.assertRaisesRegex(ProtocolError, "widen allowed_context_keys"):
            issue_delegation_grant(
                grant_id="g_widen",
                root_session="sess_tokyo_cafe",
                issuer_keypair=self.coord_kp,
                delegate="budget_agent",
                max_depth=2,
                deadline=now + 300,
                cost_limit=500,
                allowed_context_keys=("city", "private_passport"),
                parent_grant=root_grant,
            )
        with self.assertRaisesRegex(ProtocolError, "extend parent deadline"):
            issue_delegation_grant(
                grant_id="g_late",
                root_session="sess_tokyo_cafe",
                issuer_keypair=self.coord_kp,
                delegate="budget_agent",
                max_depth=2,
                deadline=now + 900,
                cost_limit=500,
                allowed_context_keys=("city",),
                parent_grant=root_grant,
            )

        # Expired grant fails verification.
        with self.assertRaisesRegex(ProtocolError, "expired"):
            verify_delegation_chain(
                [root_grant, sub_grant], trusted_peer_keys=self.trusted_keys, now=now + 301
            )

    def test_a2a_agent_card_roundtrip_and_peer_selection(self) -> None:
        desc_a = build_agent_descriptor(
            "site_agent",
            "https://site.example.test/neuralclear/handoff",
            supported_versions=("0.6", "0.7"),
        )
        card = to_a2a_agent_card(desc_a, name="Tokyo Site Analyst")
        self.assertEqual(card["name"], "Tokyo Site Analyst")
        recovered = from_a2a_agent_card(card)
        self.assertEqual(recovered["agent_id"], "site_agent")
        self.assertFalse(recovered["authentication"]["public_identity_verified"])

        # Plain A2A card without extensions.neuralclear fails closed without downgrade.
        with self.assertRaises(HTTPHandoffError) as err:
            from_a2a_agent_card({"name": "Foreign Agent", "url": "https://other.example.test"})
        self.assertEqual(err.exception.error_code, "UNSUPPORTED_VERSION")

        desc_b = build_agent_descriptor(
            "high_evidence_agent",
            "https://best.example.test/neuralclear/handoff",
            supported_versions=("0.7",),
        )
        ranked = select_peers(
            [
                CandidatePeer("https://down.example.test", desc_a, available=False, evidence_score=0.99),
                CandidatePeer("https://site.example.test", desc_a, available=True, evidence_score=0.75),
                CandidatePeer("https://best.example.test", desc_b, available=True, evidence_score=0.92),
            ],
            version="0.7",
        )
        self.assertEqual([c.descriptor["agent_id"] for c in ranked], ["high_evidence_agent", "site_agent"])

    def test_multi_operator_fanout_slow_peer_isolation_and_no_lock_held(self) -> None:
        def site_handler(view, _msg):
            assert "private_bank_pin" not in view.context
            return ("deliver", f"选址建议：{view.context['city']} 代官山 45㎡ 店铺", None)

        def budget_handler(view, _msg):
            assert "private_bank_pin" not in view.context
            return ("deliver", f"预算拆分：{view.context['budget_jpy']} 日元（装修800万/设备500万/备用700万）", None)

        def slow_handler(_view, _msg):
            time.sleep(0.45)
            return ("deliver", "不应按时返回", None)

        slow_limits = TransportLimits(turn_timeout_seconds=0.12)
        peer_keys = {"architect": {"ar_k1": self.coord_kp.public}}

        with (
            HTTPHandoffServer("site_agent", peer_public_keys=peer_keys, turn_handler=site_handler) as site_srv,
            HTTPHandoffServer("budget_agent", peer_public_keys=peer_keys, turn_handler=budget_handler) as budget_srv,
            HTTPHandoffServer(
                "slow_agent",
                peer_public_keys=peer_keys,
                turn_handler=slow_handler,
                limits=slow_limits,
            ) as slow_srv,
        ):
            now = int(time.time())
            root = issue_delegation_grant(
                grant_id="g_cafe_root",
                root_session="sess_cafe_01",
                issuer_keypair=self.owner_kp,
                delegate="architect",
                max_depth=2,
                deadline=now + 120,
                cost_limit=1500,
                allowed_context_keys=("city", "budget_jpy"),
            )
            g_site = issue_delegation_grant(
                grant_id="g_cafe_site",
                root_session="sess_cafe_01",
                issuer_keypair=self.coord_kp,
                delegate="site_agent",
                max_depth=2,
                deadline=now + 60,
                cost_limit=400,
                allowed_context_keys=("city",),
                parent_grant=root,
            )
            g_budget = issue_delegation_grant(
                grant_id="g_cafe_budget",
                root_session="sess_cafe_01",
                issuer_keypair=self.coord_kp,
                delegate="budget_agent",
                max_depth=2,
                deadline=now + 60,
                cost_limit=400,
                allowed_context_keys=("budget_jpy",),
                parent_grant=root,
            )
            g_slow = issue_delegation_grant(
                grant_id="g_cafe_slow",
                root_session="sess_cafe_01",
                issuer_keypair=self.coord_kp,
                delegate="slow_agent",
                max_depth=2,
                deadline=now + 60,
                cost_limit=300,
                allowed_context_keys=("city",),
                parent_grant=root,
            )

            source_facts = {
                "city": "东京",
                "budget_jpy": "20000000",
                "private_bank_pin": "SECRET_9999",
            }
            coord = DelegationCoordinator(
                self.coord_kp, trusted_peer_keys=self.trusted_keys
            )
            outcomes = coord.fan_out(
                "tenant_tokyo_cafe",
                1500,
                source_facts,
                [
                    SubtaskSpec(
                        task_id="t_site",
                        peer_id="site_agent",
                        peer_base_url=site_srv.base_url,
                        prompt="分析商圈选址",
                        context_keys=("city",),
                        cost_budget=400,
                        timeout_seconds=3.0,
                        grant_chain=(root, g_site),
                    ),
                    SubtaskSpec(
                        task_id="t_budget",
                        peer_id="budget_agent",
                        peer_base_url=budget_srv.base_url,
                        prompt="拆分开店预算",
                        context_keys=("budget_jpy",),
                        cost_budget=400,
                        timeout_seconds=3.0,
                        grant_chain=(root, g_budget),
                    ),
                    SubtaskSpec(
                        task_id="t_slow",
                        peer_id="slow_agent",
                        peer_base_url=slow_srv.base_url,
                        prompt="慢速分析节点",
                        context_keys=("city",),
                        cost_budget=300,
                        timeout_seconds=1.0,
                        grant_chain=(root, g_slow),
                    ),
                ],
            )

            by_id = {o.task_id: o for o in outcomes}
            self.assertTrue(by_id["t_site"].ok)
            self.assertIn("代官山", str(by_id["t_site"].delivery))
            self.assertTrue(by_id["t_budget"].ok)
            self.assertIn("20000000", str(by_id["t_budget"].delivery))
            self.assertFalse(by_id["t_slow"].ok)
            self.assertIn("TURN_TIMEOUT", str(by_id["t_slow"].error))

            # Failed/timed-out slow_agent released its 300 reservation; only 400+400=800 remains reserved!
            self.assertEqual(coord.reserved_cost("tenant_tokyo_cafe"), 800)
            # Coordinator state lock was NEVER held during remote HTTP inference (< 5ms vs 120ms+ I/O).
            self.assertLess(coord.lock_hold_max_seconds, 0.02)


if __name__ == "__main__":
    unittest.main()
