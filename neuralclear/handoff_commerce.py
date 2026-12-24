"""V0.9 optional cryptographic binding between Handoff sessions and StrictEscrowLedger.

Key safety invariants:
1. Free handoff sessions never instantiate or require a ledger.
2. Accepting a handoff turn (``kind == "accept"``) NEVER by itself charges credits
   or releases escrow; settlement requires an explicit caller invocation backed by
   verified Ed25519 delivery signatures.
3. Each commercial transaction binds 1-to-1 with a single ``(transaction_id, session_id)``
   pair so deliveries from one collaboration cannot be replayed against another escrow.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
from typing import Mapping, Sequence

from .core import ProtocolError
from .handoff import PROFILE as HANDOFF_PROFILE
from .handoff_resumable import PeerKeyPair
from .proofs import verify_result
from .strict_escrow import StrictEscrowLedger
from .wire import PROFILE as ESCROW_PROFILE, canonical, sign as wire_sign, verify_signature

COMMERCE_BIND_DOMAIN = "commerce-bind"

_BINDING_UNSIGNED_FIELDS = {
    "escrow_profile",
    "handoff_profile",
    "transaction_id",
    "session",
    "mandate_id",
    "buyer",
    "buyer_agent",
    "provider",
    "capability",
}
_BINDING_SIGNED_FIELDS = _BINDING_UNSIGNED_FIELDS | {"algorithm", "key_id", "signature"}


def create_commercial_binding(
    *,
    transaction_id: str,
    session_id: str,
    mandate_id: str,
    buyer: str,
    buyer_agent: str,
    provider: str,
    capability: str,
    buyer_agent_keypair: PeerKeyPair,
) -> dict[str, object]:
    """Sign a deterministic 1-to-1 binding between an escrow transaction and a handoff session."""
    if buyer_agent_keypair.peer_id != buyer_agent:
        raise ProtocolError("buyer_agent_keypair.peer_id must equal buyer_agent")
    body: dict[str, object] = {
        "escrow_profile": ESCROW_PROFILE,
        "handoff_profile": HANDOFF_PROFILE,
        "transaction_id": transaction_id,
        "session": session_id,
        "mandate_id": mandate_id,
        "buyer": buyer,
        "buyer_agent": buyer_agent,
        "provider": provider,
        "capability": capability,
    }
    return wire_sign(
        body,
        buyer_agent_keypair.seed,
        buyer_agent_keypair.key_id,
        algorithm="Ed25519",
        domain=COMMERCE_BIND_DOMAIN,
    )


def verify_commercial_binding(
    binding: Mapping[str, object],
    *,
    trusted_peer_keys: Mapping[str, Mapping[str, bytes]],
) -> dict[str, object]:
    if not isinstance(binding, dict) or set(binding) != _BINDING_SIGNED_FIELDS:
        raise ProtocolError("invalid commercial binding envelope")
    if (
        binding["escrow_profile"] != ESCROW_PROFILE
        or binding["handoff_profile"] != HANDOFF_PROFILE
        or binding["algorithm"] != "Ed25519"
    ):
        raise ProtocolError("unsupported profile or algorithm in commercial binding")
    agent_id = str(binding["buyer_agent"])
    key_id = str(binding["key_id"])
    peer_keys = trusted_peer_keys.get(agent_id)
    if not peer_keys or key_id not in peer_keys:
        raise ProtocolError("untrusted buyer_agent key in commercial binding")
    verify_signature(
        binding,
        {key_id: ("Ed25519", peer_keys[key_id])},
        domain=COMMERCE_BIND_DOMAIN,
    )
    return deepcopy(dict(binding))


def build_delivery_result_record(
    *,
    transaction_id: str,
    session_id: str,
    provider: str,
    delivery_seq: int,
    delivered_bytes: bytes,
) -> dict[str, object]:
    """Build the canonical ASCII result record binding exact delivered bytes to (tx, session, seq)."""
    if not isinstance(delivered_bytes, (bytes, bytearray)) or len(delivered_bytes) == 0:
        raise ProtocolError("delivered_bytes must be non-empty bytes")
    if type(delivery_seq) is not int or delivery_seq <= 0:
        raise ProtocolError("delivery_seq must be a positive integer")
    return {
        "artifact_sha256": hashlib.sha256(bytes(delivered_bytes)).hexdigest(),
        "delivery_seq": delivery_seq,
        "provider": provider,
        "session": session_id,
        "transaction_id": transaction_id,
    }


def sign_handoff_delivery(
    *,
    transaction_id: str,
    session_id: str,
    provider_keypair: PeerKeyPair,
    delivery_seq: int,
    delivered_bytes: bytes,
) -> tuple[dict[str, object], dict[str, object]]:
    """Sign a delivery digest using Appendix A's ``NeuralClear/result/v1`` domain."""
    record = build_delivery_result_record(
        transaction_id=transaction_id,
        session_id=session_id,
        provider=provider_keypair.peer_id,
        delivery_seq=delivery_seq,
        delivered_bytes=delivered_bytes,
    )
    result_hash = hashlib.sha256(canonical(record)).hexdigest()
    proof = wire_sign(
        {"transaction_id": transaction_id, "result_hash": result_hash},
        provider_keypair.seed,
        provider_keypair.key_id,
        algorithm="Ed25519",
        domain="result",
    )
    return record, proof


class CommercialHandoffCoordinator:
    """Explicitly bridges StrictEscrowLedger + SignedMandate + optional AcceptanceSpec with a Handoff session."""

    def __init__(
        self,
        ledger: StrictEscrowLedger,
        *,
        trusted_peer_keys: Mapping[str, Mapping[str, bytes]],
    ):
        self.ledger = ledger
        self.trusted_peer_keys = trusted_peer_keys
        self._by_tx: dict[str, dict[str, object]] = {}
        self._by_session: dict[str, str] = {}
        self._acceptance_specs: dict[str, object] = {}
        self._seen_delivery_seqs: set[tuple[str, int]] = set()

    def bind_and_fund_session(
        self,
        *,
        quote: Mapping[str, object],
        mandate: Mapping[str, object],
        binding: Mapping[str, object],
        acceptance_spec: object | None = None,
    ) -> dict[str, object]:
        """Validate mandate & binding, reserve escrow budget + fee_limit, and enter TASK_RUNNING."""
        if acceptance_spec is not None and not hasattr(acceptance_spec, "verify_payload"):
            raise ProtocolError("acceptance_spec must provide verify_payload(bytes)")
        verified = verify_commercial_binding(
            binding, trusted_peer_keys=self.trusted_peer_keys
        )
        tx_id = str(verified["transaction_id"])
        session_id = str(verified["session"])
        if tx_id in self._by_tx or session_id in self._by_session:
            raise ProtocolError("commercial binding replay: transaction or session already bound")
        if (
            quote.get("transaction_id") != tx_id
            or quote.get("buyer") != verified["buyer"]
            or quote.get("provider") != verified["provider"]
            or mandate.get("mandate_id") != verified["mandate_id"]
            or mandate.get("owner") != verified["buyer"]
            or mandate.get("agent") != verified["buyer_agent"]
        ):
            raise ProtocolError("quote, mandate, and session binding terms do not match")

        self.ledger.prepare_authorized(
            dict(quote),
            dict(mandate),
            str(verified["buyer_agent"]),
            str(verified["capability"]),
        )
        self.ledger.transition(tx_id, "QUOTE_ACCEPTED")
        state = self.ledger.start_task(tx_id)
        self._by_tx[tx_id] = verified
        self._by_session[session_id] = tx_id
        if acceptance_spec is not None:
            self._acceptance_specs[tx_id] = acceptance_spec
        return state

    def meter_signed_delivery(
        self,
        *,
        transaction_id: str,
        session_id: str,
        delivery_seq: int,
        actual_delivered_bytes: bytes,
        units: int,
        result_record: Mapping[str, object],
        proof: Mapping[str, object],
    ) -> dict[str, object]:
        """Verify delivered bytes match signed record + optional AcceptanceSpec, then meter."""
        bound = self._by_tx.get(transaction_id)
        if bound is None or bound["session"] != session_id:
            raise ProtocolError("delivery session is not bound to transaction_id")
        if (transaction_id, delivery_seq) in self._seen_delivery_seqs:
            raise ProtocolError("duplicate delivery sequence metering rejected")

        expected_record = build_delivery_result_record(
            transaction_id=transaction_id,
            session_id=session_id,
            provider=str(bound["provider"]),
            delivery_seq=delivery_seq,
            delivered_bytes=actual_delivered_bytes,
        )
        if dict(result_record) != expected_record:
            raise ProtocolError("delivered bytes or session metadata do not match signed record")

        provider_id = str(bound["provider"])
        p_keys = self.ledger._providers.get(provider_id, {})
        verify_result(dict(result_record), dict(proof), transaction_id, p_keys)

        # Deterministic objective acceptance gate BEFORE crediting metered usage!
        spec = self._acceptance_specs.get(transaction_id)
        if spec is not None:
            spec.verify_payload(actual_delivered_bytes)  # type: ignore[attr-defined]

        entry = self.ledger.meter_verified(
            transaction_id, units, dict(result_record), dict(proof)
        )
        self._seen_delivery_seqs.add((transaction_id, delivery_seq))
        return entry

    def settle_explicitly(
        self,
        transaction_id: str,
        *,
        amount: int,
        fee: int = 0,
    ) -> dict[str, object]:
        """Explicit post-verification settlement; never invoked automatically by chat accept."""
        if transaction_id not in self._by_tx:
            raise ProtocolError("unknown commercially bound transaction")
        self.ledger.transition(transaction_id, "RESULT_DELIVERED")
        self.ledger.transition(transaction_id, "PROOF_VERIFIED")
        return self.ledger.transition(transaction_id, "SETTLED", amount=amount, fee=fee)

    def dispute_and_resolve(
        self,
        transaction_id: str,
        *,
        decision_id: str,
        arbitrator_signers: Sequence[PeerKeyPair],
    ) -> dict[str, object]:
        """Freeze escrow in DISPUTED and resolve via k-of-n signed evidence decision."""
        if transaction_id not in self._by_tx:
            raise ProtocolError("unknown commercially bound transaction")
        self.ledger.transition(transaction_id, "DISPUTED")
        decision_body = self.ledger.decision(transaction_id, decision_id)
        sigs = [
            wire_sign(
                decision_body,
                kp.seed,
                kp.key_id,
                algorithm="Ed25519",
                domain="decision",
            )
            for kp in arbitrator_signers
        ]
        return self.ledger.resolve(decision_body, sigs)
