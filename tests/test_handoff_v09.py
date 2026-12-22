import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from neuralclear.core import ProtocolError
from neuralclear.ed25519 import public_key as ed_pub
from neuralclear.handoff_commerce import (
    CommercialHandoffCoordinator,
    create_commercial_binding,
    sign_handoff_delivery,
)
from neuralclear.handoff_resumable import PeerKeyPair
from neuralclear.handoff_transport import (
    ArtifactStore,
    ContextPolicy,
    HTTPHandoffClient,
    HTTPHandoffServer,
)
from neuralclear.mandates import issue_mandate
from neuralclear.strict_escrow import StrictEscrowLedger

ROOT = Path(__file__).resolve().parents[1]


class HandoffV09CommerceBindingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.owner_seed = b"\x51" * 32
        self.owner_pub = ed_pub(self.owner_seed)
        self.buyer_agent_kp = PeerKeyPair.from_seed("buyer_agent", "ba_k1", b"\x52" * 32)
        self.provider_kp = PeerKeyPair.from_seed("design_agent", "da_k1", b"\x53" * 32)
        self.arb_kp = PeerKeyPair.from_seed("arb_1", "arb_k1", b"\x54" * 32)
        self.receipt_seed = b"\x55" * 32
        self.receipt_pub = ed_pub(self.receipt_seed)

        self.trusted_peer_keys = {
            "buyer_agent": {"ba_k1": self.buyer_agent_kp.public},
            "design_agent": {"da_k1": self.provider_kp.public},
        }

    def _new_ledger_and_coordinator(self) -> tuple[StrictEscrowLedger, CommercialHandoffCoordinator]:
        ledger = StrictEscrowLedger(
            currency="jpy",
            arbitrator_keys={"arb_k1": ("Ed25519", self.arb_kp.public)},
            provider_keys={
                "design_agent": {"da_k1": ("Ed25519", self.provider_kp.public)}
            },
            quorum=1,
            mandate_keys={"owner_k1": ("owner_alice", "Ed25519", self.owner_pub)},
        )
        ledger.open_account("owner_alice", 10_000)
        ledger.open_account("design_agent", 0)
        coord = CommercialHandoffCoordinator(
            ledger, trusted_peer_keys=self.trusted_peer_keys
        )
        return ledger, coord

    def _issue_mandate(self, mandate_id: str = "m_v09_1") -> dict[str, object]:
        return issue_mandate(
            {
                "mandate_id": mandate_id,
                "owner": "owner_alice",
                "agent": "buyer_agent",
                "currency": "jpy",
                "allowed_capabilities": ["cafe.floorplan"],
                "max_per_task": 2000,
                "max_daily": 5000,
                "max_total": 10000,
                "valid_until": int(time.time()) + 3600,
                "requires_human_approval_above": 3000,
            },
            self.owner_seed,
            "owner_k1",
            algorithm="Ed25519",
        )

    def _verify_receipt_via_cli(self, receipt: dict, chain: list) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            r_path = Path(tmp) / "receipt.json"
            c_path = Path(tmp) / "chain.json"
            k_path = Path(tmp) / "receipt.pub"
            r_path.write_text(json.dumps(receipt), encoding="utf-8")
            c_path.write_text(json.dumps(chain), encoding="utf-8")
            k_path.write_bytes(self.receipt_pub)
            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "neuralclear.verify",
                    str(r_path),
                    str(c_path),
                    "--algorithm",
                    "Ed25519",
                    "--key-id",
                    "rcpt_k1",
                    "--key-file",
                    str(k_path),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(proc.stdout.strip(), "VALID")

    def test_normal_paid_handoff_chat_accept_never_settles_and_cli_verifies(self) -> None:
        ledger, coord = self._new_ledger_and_coordinator()
        mandate = self._issue_mandate("m_normal")
        delivered_plan = "代官山咖啡店平面方案 v1：吧台18㎡ + 客座27㎡".encode("utf-8")

        def provider_handler(_view, _msg):
            return ("deliver", delivered_plan.decode("utf-8"), None)

        with HTTPHandoffServer(
            "design_agent",
            peer_public_keys={"buyer_agent": {"ba_k1": self.buyer_agent_kp.public}},
            turn_handler=provider_handler,
        ) as server:
            client = HTTPHandoffClient(
                "buyer_agent",
                server.base_url,
                keypair=self.buyer_agent_kp,
                version="0.7",
                context_policy=ContextPolicy(allowed_keys={"design_agent": ("area_sqm",)}),
            )
            channel = client.connect(expected_peer_id="design_agent")
            sid = client.handoff.session

            # 1. Bind quote + signed mandate + session BEFORE billable work.
            quote = {
                "transaction_id": "tx_cafe_normal",
                "buyer": "owner_alice",
                "provider": "design_agent",
                "amount": 1000,
                "fee": 50,
            }
            binding = create_commercial_binding(
                transaction_id="tx_cafe_normal",
                session_id=sid,
                mandate_id="m_normal",
                buyer="owner_alice",
                buyer_agent="buyer_agent",
                provider="design_agent",
                capability="cafe.floorplan",
                buyer_agent_keypair=self.buyer_agent_kp,
            )
            coord.bind_and_fund_session(quote=quote, mandate=mandate, binding=binding)
            self.assertEqual(ledger.get("tx_cafe_normal")["state"], "TASK_RUNNING")
            self.assertEqual(ledger.snapshot()["balances"]["owner_alice"], 8950)

            # 2. Execute Handoff delivery and send chat 'accept'.
            channel.send("handoff", "请出具45平米咖啡店平面布局", context={"area_sqm": "45"})
            delivery_msg = channel.receive()
            self.assertEqual(delivery_msg["kind"], "deliver")
            channel.send("accept", "平面方案已确认。")

            # CRITICAL INVARIANT: Handoff 'accept' alone NEVER settles or releases escrow!
            self.assertEqual(ledger.get("tx_cafe_normal")["state"], "TASK_RUNNING")
            self.assertEqual(ledger.snapshot()["balances"]["design_agent"], 0)

            # 3. Provider signs exact delivered bytes; tampering or session splice fails closed!
            rec, proof = sign_handoff_delivery(
                transaction_id="tx_cafe_normal",
                session_id=sid,
                provider_keypair=self.provider_kp,
                delivery_seq=int(delivery_msg["seq"]),
                delivered_bytes=delivered_plan,
            )
            with self.assertRaises(ProtocolError):
                coord.meter_signed_delivery(
                    transaction_id="tx_cafe_normal",
                    session_id=sid,
                    delivery_seq=int(delivery_msg["seq"]),
                    actual_delivered_bytes=delivered_plan + b"-tampered",
                    units=800,
                    result_record=rec,
                    proof=proof,
                )
            with self.assertRaises(ProtocolError):
                coord.meter_signed_delivery(
                    transaction_id="tx_cafe_normal",
                    session_id="wrong_session_id",
                    delivery_seq=int(delivery_msg["seq"]),
                    actual_delivered_bytes=delivered_plan,
                    units=800,
                    result_record=rec,
                    proof=proof,
                )

            # 4. Valid signed delivery meters 800 units; explicit settlement pays 800 + 50 fee, refunds 200!
            coord.meter_signed_delivery(
                transaction_id="tx_cafe_normal",
                session_id=sid,
                delivery_seq=int(delivery_msg["seq"]),
                actual_delivered_bytes=delivered_plan,
                units=800,
                result_record=rec,
                proof=proof,
            )
            settled = coord.settle_explicitly("tx_cafe_normal", amount=800, fee=50)
            self.assertEqual(settled["state"], "SETTLED")
            snap = ledger.snapshot()
            self.assertEqual(snap["balances"]["owner_alice"], 9150)
            self.assertEqual(snap["balances"]["design_agent"], 800)
            self.assertEqual(snap["fee_pool"], 50)

            receipt = ledger.receipt(
                "tx_cafe_normal",
                key=self.receipt_seed,
                key_id="rcpt_k1",
                algorithm="Ed25519",
            )
            self._verify_receipt_via_cli(receipt, ledger.chain("tx_cafe_normal"))

    def test_disputed_partial_and_zero_delivery_refund_verifies_independently(self) -> None:
        ledger, coord = self._new_ledger_and_coordinator()
        mandate = self._issue_mandate("m_dispute")

        # Case A: Partial metered delivery (300 of 1000) -> dispute -> arbitrator awards 300, refunds 750.
        quote_a = {
            "transaction_id": "tx_partial",
            "buyer": "owner_alice",
            "provider": "design_agent",
            "amount": 1000,
            "fee": 50,
        }
        bind_a = create_commercial_binding(
            transaction_id="tx_partial",
            session_id="sess_partial",
            mandate_id="m_dispute",
            buyer="owner_alice",
            buyer_agent="buyer_agent",
            provider="design_agent",
            capability="cafe.floorplan",
            buyer_agent_keypair=self.buyer_agent_kp,
        )
        coord.bind_and_fund_session(quote=quote_a, mandate=mandate, binding=bind_a)
        milestone_bytes = b"milestone-1-zoning-check-complete"
        rec, proof = sign_handoff_delivery(
            transaction_id="tx_partial",
            session_id="sess_partial",
            provider_keypair=self.provider_kp,
            delivery_seq=2,
            delivered_bytes=milestone_bytes,
        )
        coord.meter_signed_delivery(
            transaction_id="tx_partial",
            session_id="sess_partial",
            delivery_seq=2,
            actual_delivered_bytes=milestone_bytes,
            units=300,
            result_record=rec,
            proof=proof,
        )
        res_a = coord.dispute_and_resolve(
            "tx_partial", decision_id="dec_partial_1", arbitrator_signers=[self.arb_kp]
        )
        self.assertEqual(res_a["state"], "SETTLED")
        self.assertEqual(res_a["amount"], 300)
        rcpt_a = ledger.receipt(
            "tx_partial", key=self.receipt_seed, key_id="rcpt_k1", algorithm="Ed25519"
        )
        self._verify_receipt_via_cli(rcpt_a, ledger.chain("tx_partial"))

        # Case B: Zero delivery (peer cancelled/timed out) -> dispute -> full refund (REFUNDED).
        quote_b = {
            "transaction_id": "tx_empty",
            "buyer": "owner_alice",
            "provider": "design_agent",
            "amount": 500,
            "fee": 20,
        }
        bind_b = create_commercial_binding(
            transaction_id="tx_empty",
            session_id="sess_empty",
            mandate_id="m_dispute",
            buyer="owner_alice",
            buyer_agent="buyer_agent",
            provider="design_agent",
            capability="cafe.floorplan",
            buyer_agent_keypair=self.buyer_agent_kp,
        )
        coord.bind_and_fund_session(quote=quote_b, mandate=mandate, binding=bind_b)
        res_b = coord.dispute_and_resolve(
            "tx_empty", decision_id="dec_empty_1", arbitrator_signers=[self.arb_kp]
        )
        self.assertEqual(res_b["state"], "REFUNDED")
        self.assertEqual(ledger.snapshot()["balances"]["owner_alice"], 9700)
        rcpt_b = ledger.receipt(
            "tx_empty", key=self.receipt_seed, key_id="rcpt_k1", algorithm="Ed25519"
        )
        self._verify_receipt_via_cli(rcpt_b, ledger.chain("tx_empty"))


if __name__ == "__main__":
    unittest.main()
