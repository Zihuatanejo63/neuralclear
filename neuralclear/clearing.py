"""Commercial clearing layer: escrow, protocol fees, disputes, events.

This module turns the protocol sketch into an economically real clearing
flow. The base `Ledger.settle()` moves credits instantly and `refund()`
only changes state — money never moves back. Real clearing requires:

    hold     buyer credits locked in escrow when the task is submitted
    release  escrow -> provider (minus protocol fee) after proof verifies
    refund   escrow -> buyer when a dispute resolves in the buyer's favor
    slash    escrow -> fee pool when the provider acted in bad faith
    split    partial resolutions divide escrow between both parties

`FeePolicy` is the first commercial engine: a basis-point protocol fee
(plus optional flat and minimum components) collected into the fee pool
on every release — the "marketplace transaction fee" described in
COMMERCIALIZATION.md, as code.

`ClearingService` assembles escrow + fees + signed receipts + events into
the unit a hosted product actually sells.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import threading
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Callable
from uuid import uuid4

from .core import (
    Ledger,
    ProtocolError,
    Quote,
    SettlementCredit,
    SpendingMandate,
    TaskResult,
    Transaction,
    TransactionState,
)
from .escrow import EscrowLedger as FiatEscrowLedger, identifier, integer
from .journal import mutation
from .proofs import verify_result
from .stripe_channel import Funding, NetSettlement
from .wire import canonical, sign

# ---------------------------------------------------------------------------
# Fee engine
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FeePolicy:
    """Protocol fee: `bps` basis points + `flat`, floored at `minimum`.

    Example: FeePolicy(bps=250, flat=1) on a 100 CC transaction
    charges 2.5 + 1 = 3 CC (integer credits round down, then floor).
    """

    bps: int = 0
    flat: int = 0
    minimum: int = 0
    currency: str = "CC"

    def __post_init__(self) -> None:
        if self.bps < 0 or self.flat < 0 or self.minimum < 0:
            raise ProtocolError("fee components must be non-negative")
        if self.bps > 10_000:
            raise ProtocolError("fee bps cannot exceed 10000 (100%)")

    def fee_for(self, amount: SettlementCredit) -> SettlementCredit:
        if amount.currency != self.currency:
            raise ProtocolError("fee policy currency mismatch")
        fee = amount.amount * self.bps // 10_000 + self.flat
        fee = max(fee, self.minimum)
        if fee >= amount.amount and amount.amount > 0:
            raise ProtocolError("fee would consume the entire settlement amount")
        return SettlementCredit(fee, self.currency)


class FeeSchedule:
    """Per-capability overrides on top of a default policy."""

    def __init__(self, default: FeePolicy | None = None) -> None:
        self.default = default or FeePolicy()
        self._overrides: dict[str, FeePolicy] = {}

    def set_capability_fee(self, capability: str, policy: FeePolicy) -> None:
        self._overrides[capability] = policy

    def policy_for(self, capability: str) -> FeePolicy:
        return self._overrides.get(capability, self.default)


# ---------------------------------------------------------------------------
# Escrow ledger
# ---------------------------------------------------------------------------


def _synchronized(method):
    """Run a ledger-mutating method under self._lock (re-entrant)."""
    import functools

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


class EscrowLedger(Ledger):
    """Ledger with a real escrow pool. Zero-sum across balances + escrow + fees."""

    def __init__(self) -> None:
        super().__init__()
        self.escrow: dict[str, int] = {}  # transaction_id -> held amount
        self._lock = threading.RLock()

    # -- invariants ---------------------------------------------------------
    def escrow_total(self) -> int:
        return sum(self.escrow.values())

    def snapshot(self) -> dict[str, object]:
        snap = super().snapshot()
        snap["escrow"] = dict(self.escrow)
        snap["escrow_total"] = self.escrow_total()
        return snap

    def verify_zero_sum(self, before: dict[str, object] | None = None) -> bool:
        if before is None:
            total = sum(self.balances.values()) + self.fee_pool + self.escrow_total()
            return total == self.total_supply
        prev_balances = before.get("balances")
        prev_fee = before.get("fee_pool")
        prev_escrow = before.get("escrow_total", 0)
        if not isinstance(prev_balances, dict) or not isinstance(prev_fee, int):
            raise ProtocolError("invalid ledger snapshot")
        before_total = sum(prev_balances.values()) + prev_fee + int(prev_escrow)
        after_total = sum(self.balances.values()) + self.fee_pool + self.escrow_total()
        return before_total == after_total

    # -- escrow lifecycle ---------------------------------------------------
    @_synchronized
    def hold(self, transaction: Transaction) -> None:
        """Lock buyer funds (amount + fee) when the task is submitted."""
        if transaction.transaction_id in self.escrow:
            raise ProtocolError("funds already held for transaction")
        total = transaction.amount.amount + transaction.fee.amount
        if self.balance_of(transaction.sender) < total:
            raise ProtocolError("insufficient credit")
        before = self.snapshot()
        self.balances[transaction.sender] = self.balance_of(transaction.sender) - total
        self.escrow[transaction.transaction_id] = total
        if not self.verify_zero_sum(before):
            raise ProtocolError("ledger invariant failed on hold")

    @_synchronized
    def release(self, transaction: Transaction) -> None:
        """Escrow -> provider (amount) + fee pool (fee). Marks SETTLED."""
        held = self._take(transaction)
        before = self.snapshot()
        before["escrow_total"] = before["escrow_total"] + held  # type: ignore[operator]
        self.balances[transaction.receiver] = (
            self.balance_of(transaction.receiver) + transaction.amount.amount
        )
        self.fee_pool += transaction.fee.amount
        transaction.state = TransactionState.SETTLED
        transaction.settled_at = datetime.now(timezone.utc)
        self.transactions.append(transaction)
        if not self.verify_zero_sum(before):
            raise ProtocolError("ledger invariant failed on release")

    @_synchronized
    def refund_escrow(self, transaction: Transaction) -> None:
        """Escrow -> buyer in full. Marks REFUNDED."""
        held = self._take(transaction)
        before = self.snapshot()
        before["escrow_total"] = before["escrow_total"] + held  # type: ignore[operator]
        self.balances[transaction.sender] = self.balance_of(transaction.sender) + held
        transaction.transition(TransactionState.REFUNDED)
        if not self.verify_zero_sum(before):
            raise ProtocolError("ledger invariant failed on refund")

    @_synchronized
    def slash_escrow(self, transaction: Transaction) -> None:
        """Escrow -> fee pool (provider penalized, buyer compensated separately
        in richer deployments). Marks SLASHED."""
        held = self._take(transaction)
        before = self.snapshot()
        before["escrow_total"] = before["escrow_total"] + held  # type: ignore[operator]
        self.fee_pool += held
        transaction.transition(TransactionState.SLASHED)
        if not self.verify_zero_sum(before):
            raise ProtocolError("ledger invariant failed on slash")

    @_synchronized
    def split_escrow(self, transaction: Transaction, provider_amount: int) -> None:
        """Partial resolution: provider gets `provider_amount`, buyer gets the
        rest, protocol fee still applies to the provider share's transaction fee.
        Marks SETTLED (partial settlements are settlements with a dispute note)."""
        held = self._take(transaction)
        if provider_amount < 0 or provider_amount > transaction.amount.amount:
            raise ProtocolError("provider share out of range")
        before = self.snapshot()
        before["escrow_total"] = before["escrow_total"] + held  # type: ignore[operator]
        buyer_back = held - provider_amount - transaction.fee.amount
        self.balances[transaction.receiver] = (
            self.balance_of(transaction.receiver) + provider_amount
        )
        self.balances[transaction.sender] = self.balance_of(transaction.sender) + buyer_back
        self.fee_pool += transaction.fee.amount
        transaction.state = TransactionState.SETTLED
        transaction.settled_at = datetime.now(timezone.utc)
        self.transactions.append(transaction)
        if not self.verify_zero_sum(before):
            raise ProtocolError("ledger invariant failed on split")

    def _take(self, transaction: Transaction) -> int:
        held = self.escrow.pop(transaction.transaction_id, None)
        if held is None:
            raise ProtocolError("no funds held for transaction")
        return held


# ---------------------------------------------------------------------------
# Disputes
# ---------------------------------------------------------------------------


@dataclass
class Dispute:
    transaction_id: str
    raised_by: str
    reason: str
    evidence: dict[str, object] = field(default_factory=dict)
    dispute_id: str = field(default_factory=lambda: f"dsp_{uuid4().hex}")
    opened_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    resolution: str | None = None  # refund | slash | settle | split
    resolved_by: str | None = None
    resolved_at: datetime | None = None
    provider_amount: int | None = None  # for split

    def to_json(self) -> dict[str, object]:
        return {
            "dispute_id": self.dispute_id,
            "transaction_id": self.transaction_id,
            "raised_by": self.raised_by,
            "reason": self.reason,
            "evidence": self.evidence,
            "opened_at": self.opened_at.isoformat(),
            "resolution": self.resolution,
            "resolved_by": self.resolved_by,
            "resolved_at": self.resolved_at.isoformat() if self.resolved_at else None,
            "provider_amount": self.provider_amount,
        }


# ---------------------------------------------------------------------------
# Events (webhook foundation)
# ---------------------------------------------------------------------------

EVENT_TRANSACTION_HELD = "transaction.held"
EVENT_RECEIPT_CREATED = "receipt.created"
EVENT_DISPUTE_OPENED = "dispute.opened"
EVENT_DISPUTE_RESOLVED = "dispute.resolved"

EventHandler = Callable[[str, dict[str, object]], None]


class EventBus:
    """Synchronous in-process bus. A hosted product replaces handlers with
    webhook delivery; the emit sites stay identical."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[EventHandler]] = {}
        self.history: list[tuple[str, dict[str, object]]] = []

    def subscribe(self, event: str, handler: EventHandler) -> None:
        self._handlers.setdefault(event, []).append(handler)

    def emit(self, event: str, payload: dict[str, object]) -> None:
        self.history.append((event, payload))
        for handler in self._handlers.get(event, []):
            handler(event, payload)


# ---------------------------------------------------------------------------
# Receipt signing (core-level, stdlib HMAC; swap for ed25519 in production)
# ---------------------------------------------------------------------------


class ReceiptSigner:
    def __init__(self, secret: str = "dev_neuralclear_signing_secret") -> None:
        self._secret = secret.encode("utf-8")

    def _digest(self, receipt: dict[str, object]) -> str:
        body = {k: v for k, v in receipt.items() if k != "signature"}
        payload = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
        return hmac.new(self._secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()

    def sign(self, receipt: dict[str, object]) -> dict[str, object]:
        signed = dict(receipt)
        signed["signature"] = f"hmac-sha256:{self._digest(receipt)}"
        return signed

    def verify(self, receipt: dict[str, object]) -> bool:
        sig = receipt.get("signature")
        if not isinstance(sig, str) or not sig.startswith("hmac-sha256:"):
            return False
        return hmac.compare_digest(sig.split(":", 1)[1], self._digest(receipt))


# ---------------------------------------------------------------------------
# Clearing service — the commercial unit
# ---------------------------------------------------------------------------

TaskRunner = Callable[[], TaskResult]


class ClearingService:
    """Escrow + fees + signed receipts + events, assembled.

    This is the object a hosted NeuralClear deployment charges for:
    every cleared transaction pays the protocol fee into `ledger.fee_pool`.
    """

    def __init__(
        self,
        ledger: EscrowLedger | None = None,
        fees: FeeSchedule | None = None,
        signer: ReceiptSigner | None = None,
        events: EventBus | None = None,
    ) -> None:
        self.ledger = ledger or EscrowLedger()
        self.fees = fees or FeeSchedule()
        self.signer = signer or ReceiptSigner()
        self.events = events or EventBus()
        self.disputes: dict[str, Dispute] = {}
        self._transactions: dict[str, Transaction] = {}
        self.receipts: dict[str, dict[str, object]] = {}

    # -- main flow ----------------------------------------------------------
    def clear(
        self,
        buyer_owner: str,
        buyer_agent: str,
        quote: Quote,
        run: TaskRunner,
        mandate: SpendingMandate | None = None,
    ) -> dict[str, object]:
        """Full commercial clearing of one task. Returns a signed receipt."""
        if quote.is_expired():
            raise ProtocolError("quote expired")
        fee = self.fees.policy_for(quote.capability).fee_for(quote.settlement_price)

        if mandate is not None:
            charged = SettlementCredit(
                quote.settlement_price.amount + fee.amount, quote.settlement_price.currency
            )
            mandate.assert_allows(quote.capability, charged)
            spent = self.ledger.get_daily_spend(
                mandate.agent, mandate.owner, datetime.now(timezone.utc).date()
            )
            mandate.assert_daily_budget(spent, charged)

        transaction = Transaction(
            sender=buyer_owner,
            receiver=quote.provider,
            amount=quote.settlement_price,
            fee=fee,
            capability=quote.capability,
            quote_id=quote.quote_id,
            authorized_agent=buyer_agent,
            state=TransactionState.QUOTE_ACCEPTED,
        )
        self._transactions[transaction.transaction_id] = transaction

        transaction.transition(TransactionState.TASK_SUBMITTED)
        self.ledger.hold(transaction)
        self.events.emit(
            EVENT_TRANSACTION_HELD,
            {"transaction_id": transaction.transaction_id, "held": self.ledger_held(transaction)},
        )

        transaction.transition(TransactionState.TASK_RUNNING)
        try:
            result = run()
        except Exception as exc:
            # provider crashed mid-execution -> never strand buyer funds
            transaction.transition(TransactionState.DISPUTED)
            self.ledger.refund_escrow(transaction)
            raise ProtocolError(f"task execution failed; escrow refunded: {exc}") from exc
        transaction.transition(TransactionState.RESULT_DELIVERED)

        if not result.proof.verify():
            # proof failure -> automatic full refund, no fee charged
            transaction.transition(TransactionState.DISPUTED)
            self.ledger.refund_escrow(transaction)
            raise ProtocolError("proof verification failed; escrow refunded")

        transaction.transition(TransactionState.PROOF_VERIFIED)
        self.ledger.release(transaction)

        receipt = self._build_receipt(transaction, result)
        self.receipts[receipt["receipt_id"]] = receipt  # type: ignore[index]
        self.events.emit(EVENT_RECEIPT_CREATED, receipt)
        return receipt

    # -- disputes -----------------------------------------------------------
    def open_dispute(
        self, transaction_id: str, raised_by: str, reason: str, evidence: dict[str, object] | None = None
    ) -> Dispute:
        transaction = self._get_tx(transaction_id)
        # disputes on settled transactions are recorded; escrow-stage disputes freeze funds
        if transaction.state != TransactionState.DISPUTED:
            transaction.transition(TransactionState.DISPUTED)
        dispute = Dispute(
            transaction_id=transaction_id,
            raised_by=raised_by,
            reason=reason,
            evidence=evidence or {},
        )
        self.disputes[dispute.dispute_id] = dispute
        self.events.emit(EVENT_DISPUTE_OPENED, dispute.to_json())
        return dispute

    def resolve_dispute(
        self,
        dispute_id: str,
        resolution: str,
        resolved_by: str,
        provider_amount: int | None = None,
    ) -> Dispute:
        dispute = self.disputes.get(dispute_id)
        if dispute is None:
            raise ProtocolError("unknown dispute")
        if dispute.resolution is not None:
            raise ProtocolError("dispute already resolved")
        transaction = self._get_tx(dispute.transaction_id)

        if resolution == "refund":
            self.ledger.refund_escrow(transaction)
        elif resolution == "slash":
            self.ledger.slash_escrow(transaction)
        elif resolution == "split":
            if provider_amount is None:
                raise ProtocolError("split resolution requires provider_amount")
            self.ledger.split_escrow(transaction, provider_amount)
        elif resolution == "settle":
            self.ledger.release(transaction)
        else:
            raise ProtocolError(f"unknown resolution: {resolution}")

        dispute.resolution = resolution
        dispute.resolved_by = resolved_by
        dispute.resolved_at = datetime.now(timezone.utc)
        dispute.provider_amount = provider_amount
        self.events.emit(EVENT_DISPUTE_RESOLVED, dispute.to_json())
        return dispute

    # -- helpers ------------------------------------------------------------
    def ledger_held(self, transaction: Transaction) -> int:
        return self.ledger.escrow.get(transaction.transaction_id, 0)

    def _get_tx(self, transaction_id: str) -> Transaction:
        transaction = self._transactions.get(transaction_id)
        if transaction is None:
            raise ProtocolError("unknown transaction")
        return transaction

    def _build_receipt(self, transaction: Transaction, result: TaskResult) -> dict[str, object]:
        receipt = {
            "receipt_id": f"rcpt_{transaction.transaction_id}",
            "transaction_id": transaction.transaction_id,
            "buyer": transaction.sender,
            "provider": transaction.receiver,
            "capability": transaction.capability,
            "amount": transaction.amount.amount,
            "fee": transaction.fee.amount,
            "currency": transaction.amount.currency,
            "proof": result.proof.to_json(),
            "resource_usage": [item.to_json() for item in result.resource_usage],
            "settled_at": transaction.settled_at.isoformat() if transaction.settled_at else None,
        }
        return self.signer.sign(receipt)


# ---------------------------------------------------------------------------
# V1.3.1 opt-in fiat escrow orchestration (from codex-local-rounds-2026-10-22)
# Credit EscrowLedger above remains the commercial CC clearing type used by
# gateway, netting, tenancy, and the V0.4 tests. Fiat ClearingLedger subclasses
# neuralclear.escrow.EscrowLedger, imported here as FiatEscrowLedger.
# ---------------------------------------------------------------------------


class ClearingLedger(FiatEscrowLedger):
    _state_fields = FiatEscrowLedger._state_fields + ("_funding", "_deposits", "_outbox", "_paid_out")

    def __init__(self, currency="usd", *, provider_accounts, **kwargs):
        self._funding, self._deposits, self._outbox, self._paid_out = {}, {}, {}, 0
        self._provider_accounts = dict(provider_accounts)
        kwargs.setdefault("mandate_keys", {})
        super().__init__(currency, **kwargs)

    @mutation
    def open_account(self, account, amount=0):
        identifier(account)
        if account.startswith("@payout:"):
            raise ProtocolError("reserved account namespace")
        return super().open_account(account, amount)

    @mutation
    def create(self, transaction_id, buyer, provider, amount, fee=0, *, unit="request", rate=1):
        for party in (buyer, provider):
            identifier(party)
            if party.startswith("@payout:"):
                raise ProtocolError("reserved account cannot trade")
        return super().create(transaction_id, buyer, provider, amount, fee, unit=unit, rate=rate)

    def bind_funding(self, funding, key):
        self._bind_funding(asdict(funding), key)
        return funding

    @mutation
    def _bind_funding(self, funding, key):
        identifier(key)
        record = self.get(funding["escrow_id"])
        if (
            funding["buyer"] != record["buyer"]
            or funding["currency"] != self.currency
            or funding["amount"] != record["budget"] + record["fee_limit"]
        ):
            raise ProtocolError("funding mismatch")
        bound = self._funding.get(funding["escrow_id"])
        value = dict(funding=funding, key=key)
        if bound is not None and bound != value:
            raise ProtocolError("idempotency key conflict")
        for other_id, other in self._funding.items():
            if (
                other_id != funding["escrow_id"]
                and other["key"] == key
                and other["funding"]["buyer"] == funding["buyer"]
            ):
                raise ProtocolError("idempotency key conflict")
        self._funding[funding["escrow_id"]] = deepcopy(value)

    def credit_escrow(self, payment_intent_id, funding):
        self._credit_escrow(payment_intent_id, asdict(funding))

    @mutation
    def _credit_escrow(self, payment_intent_id, funding):
        if payment_intent_id in self._deposits:
            if self._deposits[payment_intent_id] != funding:
                raise ProtocolError("deposit conflict")
            return
        tx = funding["escrow_id"]
        if self._funding.get(tx, {}).get("funding") != funding:
            raise ProtocolError("unbound deposit")
        record = self.get(tx)
        if record["state"] != "QUOTE_REQUESTED":
            raise ProtocolError("escrow already funded")
        self._supply = integer(self._supply + funding["amount"])
        self._balances[funding["buyer"]] += funding["amount"]
        self.transition(tx, "QUOTE_ACCEPTED")
        self._deposits[payment_intent_id] = deepcopy(funding)

    @mutation
    def transition(self, transaction_id, target, *, amount=None, fee=0):
        if transaction_id in self._outbox:
            raise ProtocolError("payout reserved; external reconciliation required")
        return super().transition(transaction_id, target, amount=amount, fee=fee)

    def reserve_settlement(self, settlement_id, key):
        return NetSettlement(**self._reserve_settlement(settlement_id, key))

    @mutation
    def _reserve_settlement(self, settlement_id, key):
        identifier(key)
        if settlement_id in self._outbox:
            raise ProtocolError("payout already reserved; reconcile without re-POST")
        record = self.get(settlement_id)
        if record["state"] not in {"SETTLED", "SLASHED"} or record["amount"] <= 0:
            raise ProtocolError("final positive settlement required")
        account = self._provider_accounts.get(record["provider"])
        if not isinstance(account, str) or not re.fullmatch(r"acct_[A-Za-z0-9]+", account):
            raise ProtocolError("unknown provider account")
        if self._balances[record["provider"]] < record["amount"]:
            raise ProtocolError("insufficient credit")
        net = asdict(
            NetSettlement(
                settlement_id, record["provider"], account, record["amount"], self.currency
            )
        )
        self._balances[record["provider"]] -= record["amount"]
        self._balances["@payout:" + settlement_id] = record["amount"]
        self._outbox[settlement_id] = dict(net=net, key=key, transfer=None, payout=None)
        return deepcopy(net)

    @mutation
    def record_payout(self, settlement_id, transfer, payout):
        row = self._outbox.get(settlement_id)
        if row is None:
            raise ProtocolError("unknown payout reservation")
        net = row["net"]
        for item in (transfer, payout):
            if (
                type(item.get("amount")) is not int
                or item.get("amount") != net["amount"]
                or item.get("currency") != net["currency"]
                or item.get("metadata", {}).get("settlement_id") != settlement_id
            ):
                raise ProtocolError("payout allocation mismatch")
        for item, prefix in ((transfer, "tr"), (payout, "po")):
            if not isinstance(item.get("id"), str) or not re.fullmatch(
                prefix + r"_[A-Za-z0-9]+", item["id"]
            ):
                raise ProtocolError("invalid payout identity")
        if transfer.get("destination") != net["connected_account"]:
            raise ProtocolError("payout destination mismatch")
        if payout.get("status") not in {"pending", "in_transit", "paid", "failed", "canceled"}:
            raise ProtocolError("unknown payout status")
        if row["payout"] is not None:
            if row["payout"]["id"] != payout["id"] or row["transfer"]["id"] != transfer["id"]:
                raise ProtocolError("payout identity conflict")
            if row["payout"]["status"] == "paid":
                if row["payout"] != payout or row["transfer"] != transfer:
                    raise ProtocolError("paid payout cannot regress")
                return
        if payout["status"] == "paid":
            self._balances["@payout:" + settlement_id] -= net["amount"]
            self._supply -= net["amount"]
            self._paid_out += net["amount"]
        row.update(transfer=deepcopy(transfer), payout=deepcopy(payout))

    def payout_record(self, transaction_id):
        with self._lock:
            return deepcopy(self._outbox.get(transaction_id))


class EscrowWorkflow:
    def __init__(self, ledger):
        self.ledger = ledger

    def prepare(self, quote, mandate, agent, capability):
        self.ledger.prepare_authorized(quote, mandate, agent, capability)

    def execute(
        self,
        transaction_id,
        result,
        units,
        *,
        provider_key,
        provider_key_id,
        provider_keys,
        algorithm="Ed25519",
        dispute=False,
        award=None,
        fee=0,
    ):
        ledger = self.ledger
        ledger.start_task(transaction_id)
        result_hash = hashlib.sha256(canonical(result)).hexdigest()
        proof = sign(
            {"transaction_id": transaction_id, "result_hash": result_hash},
            provider_key,
            provider_key_id,
            algorithm,
            domain="result",
        )
        verify_result(result, proof, transaction_id, provider_keys)
        ledger.meter(transaction_id, units, result_hash)
        ledger.transition(transaction_id, "RESULT_DELIVERED")
        ledger.transition(transaction_id, "PROOF_VERIFIED")
        if dispute:
            ledger.transition(transaction_id, "DISPUTED")
        ledger.transition(
            transaction_id, "SETTLED", amount=units if award is None else award, fee=fee
        )
        return {"result": result, "proof": proof, "transaction": ledger.get(transaction_id)}
