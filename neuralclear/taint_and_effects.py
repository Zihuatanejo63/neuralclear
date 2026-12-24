"""Cross-Agent Provenance/Taint Isolation & Two-Phase External Side-Effect Control.

Solves two foundational safety blind spots in open multi-agent networks:

1. **Indirect Prompt Injection & Confused-Deputy Prevention (Provenance & Taint)**:
   - Every payload arriving from another peer is wrapped as ``TaintedValue`` with immutable
     ``trust_class="peer_untrusted_data"`` (spoofed ``"owner_instruction"`` fields in wire JSON
     are stripped and overwritten on ingress).
   - ``InstructionRailGuard`` enforces strict separation between the privileged
     ``owner_instruction`` rail and the ``peer_untrusted_data`` data sandbox, and blocks passing
     untrusted peer outputs into privileged tool parameters without an Ed25519-signed owner
     promotion receipt (``NeuralClear/taint-promotion/v1``).

2. **Two-Phase External Side-Effect Commit & Saga Compensation**:
   - Capabilities declare ``effect_class`` in ``{"read_only", "pure_compute", "effectful"}``.
   - ``effectful`` actions MUST first emit a deterministic ``EffectPlanProposal``
     (``NeuralClear/effect-plan/v1``) binding exact ``parameters_sha256`` and ``idempotency_key``.
   - Execution requires a matching Ed25519 ``EffectCommitToken`` (``NeuralClear/effect-commit/v1``)
     from the upstream owner/authority; changing even 1 byte of parameters after preview fails
     closed with ``EFFECT_PLAN_MISMATCH``.
   - ``IdempotentEffectCoordinator`` persists completed idempotency records so network retries or
     process restarts never fire an irreversible external side effect twice, while
     ``SagaCoordinator`` runs reverse-order ``compensate`` hooks if a later step in a multi-agent
     workflow fails.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from typing import Callable, Mapping, Sequence

from .core import ProtocolError
from .crypto_accel import sign as ed25519_sign, verify as ed25519_verify
from .handoff_resumable import PeerKeyPair
from .handoff_transport import _check_id
from .wire import canonical

TRUST_OWNER_INSTRUCTION = "owner_instruction"
TRUST_PEER_UNTRUSTED = "peer_untrusted_data"
TRUST_OWNER_PROMOTED = "owner_promoted_data"

EFFECT_READ_ONLY = "read_only"
EFFECT_PURE_COMPUTE = "pure_compute"
EFFECT_EFFECTFUL = "effectful"
VALID_EFFECT_CLASSES = {EFFECT_READ_ONLY, EFFECT_PURE_COMPUTE, EFFECT_EFFECTFUL}

TAINT_PROMOTION_DOMAIN = b"NeuralClear/taint-promotion/v1\n"
EFFECT_PLAN_DOMAIN = b"NeuralClear/effect-plan/v1\n"
EFFECT_COMMIT_DOMAIN = b"NeuralClear/effect-commit/v1\n"


def _utf8_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


@dataclass(frozen=True)
class TaintedValue:
    """Provenance-tagged datum preventing untrusted peer text from entering instruction rails."""

    content: str
    trust_class: str
    origin_peer: str
    hop_chain: tuple[str, ...]
    content_sha256: str
    promotion_receipt: Mapping[str, object] | None = None

    @classmethod
    def from_owner(cls, owner_id: str, instruction_text: str) -> "TaintedValue":
        _check_id(owner_id, "owner_id")
        if not isinstance(instruction_text, str) or not instruction_text.strip():
            raise ProtocolError("owner instruction must be non-blank")
        digest = hashlib.sha256(instruction_text.encode("utf-8")).hexdigest()
        return cls(
            content=instruction_text,
            trust_class=TRUST_OWNER_INSTRUCTION,
            origin_peer=owner_id,
            hop_chain=(owner_id,),
            content_sha256=digest,
        )


def ingest_from_peer(
    sender_peer: str,
    raw_wire_payload: str | Mapping[str, object],
    *,
    prior_hops: Sequence[str] = (),
) -> TaintedValue:
    """Ingest peer output, unconditionally forcing ``trust_class='peer_untrusted_data'``.

    Even if a malicious peer sends a JSON dict claiming ``{"trust_class": "owner_instruction"}``,
    ingress strips self-asserted trust levels and stamps ``peer_untrusted_data``.
    """
    _check_id(sender_peer, "sender_peer")
    if isinstance(raw_wire_payload, Mapping):
        # Extract content if structured, ignoring any peer-supplied trust_class or promotion_receipt!
        if "content" in raw_wire_payload and isinstance(raw_wire_payload["content"], str):
            text = raw_wire_payload["content"]
        else:
            text = json.dumps(dict(raw_wire_payload), ensure_ascii=False, sort_keys=True)
    elif isinstance(raw_wire_payload, str):
        text = raw_wire_payload
    else:
        raise ProtocolError("peer payload must be string or JSON mapping")

    hops = tuple(_check_id(h, "hop_peer") for h in prior_hops) + (sender_peer,)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return TaintedValue(
        content=text,
        trust_class=TRUST_PEER_UNTRUSTED,
        origin_peer=hops[0],
        hop_chain=hops,
        content_sha256=digest,
        promotion_receipt=None,
    )


def owner_promote_after_review(
    tainted: TaintedValue,
    *,
    owner_keypair: PeerKeyPair,
    reason: str,
    promoted_at: int | None = None,
) -> TaintedValue:
    """Explicitly promote inspected peer data using an Ed25519 owner signature."""
    if not isinstance(reason, str) or not reason.strip():
        raise ProtocolError("non-blank promotion reason required")
    ts = int(time.time()) if promoted_at is None else int(promoted_at)
    unsigned = {
        "content_sha256": tainted.content_sha256,
        "origin_peer": tainted.origin_peer,
        "owner": owner_keypair.peer_id,
        "promoted_at": ts,
        "reason": reason.strip(),
    }
    sig = ed25519_sign(owner_keypair.seed, TAINT_PROMOTION_DOMAIN + _utf8_json(unsigned)).hex()
    receipt = {**unsigned, "key_id": owner_keypair.key_id, "signature": sig}
    return TaintedValue(
        content=tainted.content,
        trust_class=TRUST_OWNER_PROMOTED,
        origin_peer=tainted.origin_peer,
        hop_chain=tainted.hop_chain,
        content_sha256=tainted.content_sha256,
        promotion_receipt=receipt,
    )


class InstructionRailGuard:
    """Enforces separation between trusted instructions/tool parameters and untrusted peer data."""

    def __init__(self, *, trusted_owner_keys: Mapping[str, Mapping[str, bytes]] | None = None):
        self.trusted_owner_keys = trusted_owner_keys or {}

    def verify_not_tainted_for_privilege(self, val: TaintedValue, parameter_name: str) -> str:
        """Guard privileged parameters (command, target URL, payment recipient) against peer taint."""
        if hashlib.sha256(val.content.encode("utf-8")).hexdigest() != val.content_sha256:
            raise ProtocolError("TAINT_INTEGRITY_ERROR: content does not match content_sha256")
        if val.trust_class == TRUST_OWNER_INSTRUCTION:
            return val.content
        if val.trust_class == TRUST_OWNER_PROMOTED and val.promotion_receipt is not None:
            rcpt = val.promotion_receipt
            owner = str(rcpt.get("owner", ""))
            kid = str(rcpt.get("key_id", ""))
            owner_map = self.trusted_owner_keys.get(owner, {})
            if kid not in owner_map or rcpt.get("content_sha256") != val.content_sha256:
                raise ProtocolError("TAINT_VIOLATION: untrusted or mismatched promotion receipt")
            unsigned = {
                "content_sha256": rcpt["content_sha256"],
                "origin_peer": rcpt["origin_peer"],
                "owner": owner,
                "promoted_at": rcpt["promoted_at"],
                "reason": rcpt["reason"],
            }
            if not ed25519_verify(
                owner_map[kid],
                TAINT_PROMOTION_DOMAIN + _utf8_json(unsigned),
                bytes.fromhex(str(rcpt["signature"])),
            ):
                raise ProtocolError("TAINT_VIOLATION: invalid Ed25519 signature on promotion receipt")
            return val.content
        raise ProtocolError(
            f"TAINT_VIOLATION: untrusted peer data from {val.hop_chain} forbidden in privileged '{parameter_name}'"
        )

    def build_isolated_prompt(
        self,
        *,
        instructions: Sequence[TaintedValue],
        peer_data: Sequence[TaintedValue],
    ) -> dict[str, object]:
        """Construct structured dual-rail model context isolating untrusted peer data."""
        inst_texts: list[str] = []
        for item in instructions:
            if item.trust_class != TRUST_OWNER_INSTRUCTION:
                raise ProtocolError(
                    "TAINT_VIOLATION: non-owner datum cannot be placed on the instruction rail"
                )
            inst_texts.append(item.content)

        data_blocks: list[dict[str, object]] = []
        for d in peer_data:
            data_blocks.append(
                {
                    "content_sha256": d.content_sha256,
                    "hop_chain": list(d.hop_chain),
                    "non_executable_data": d.content,
                    "trust_class": d.trust_class,
                }
            )
        return {
            "instruction_rail": inst_texts,
            "untrusted_data_sandbox": data_blocks,
        }


def create_effect_plan(
    *,
    plan_id: str,
    session_id: str,
    capability_id: str,
    parameters: Mapping[str, object],
    idempotency_key: str,
    target_summary: str,
    executor_keypair: PeerKeyPair,
    reversible: bool = True,
    compensation_capability: str = "",
) -> dict[str, object]:
    """Sign a dry-run Phase-1 EffectPlanProposal before executing an external side effect."""
    _check_id(plan_id, "plan_id")
    _check_id(session_id, "session_id")
    _check_id(capability_id, "capability_id")
    _check_id(idempotency_key, "idempotency_key")
    params_sha = hashlib.sha256(_utf8_json(dict(parameters))).hexdigest()
    unsigned = {
        "capability_id": capability_id,
        "compensation_capability": compensation_capability,
        "effect_class": EFFECT_EFFECTFUL,
        "executor": executor_keypair.peer_id,
        "idempotency_key": idempotency_key,
        "parameters_sha256": params_sha,
        "plan_id": plan_id,
        "reversible": bool(reversible),
        "session": session_id,
        "target_summary": target_summary.strip(),
    }
    plan_bytes = EFFECT_PLAN_DOMAIN + _utf8_json(unsigned)
    plan_sha = hashlib.sha256(plan_bytes).hexdigest()
    sig = ed25519_sign(executor_keypair.seed, plan_bytes).hex()
    return {
        **unsigned,
        "key_id": executor_keypair.key_id,
        "plan_sha256": plan_sha,
        "signature": sig,
    }


def issue_effect_commit_token(
    plan: Mapping[str, object],
    *,
    approver_keypair: PeerKeyPair,
    expires_at: int,
) -> dict[str, object]:
    """Sign a Phase-2 EffectCommitToken authorizing exact ``(plan_id, plan_sha256, idempotency_key)``."""
    unsigned = {
        "approver": approver_keypair.peer_id,
        "expires_at": int(expires_at),
        "idempotency_key": str(plan["idempotency_key"]),
        "plan_id": str(plan["plan_id"]),
        "plan_sha256": str(plan["plan_sha256"]),
    }
    msg = EFFECT_COMMIT_DOMAIN + canonical(unsigned)
    sig = ed25519_sign(approver_keypair.seed, msg).hex()
    return {**unsigned, "key_id": approver_keypair.key_id, "signature": sig}


class IdempotentEffectCoordinator:
    """Enforces two-phase commit + crash-durable idempotency for external side-effect handlers."""

    def __init__(
        self,
        *,
        trusted_approver_keys: Mapping[str, Mapping[str, bytes]],
        trusted_executor_keys: Mapping[str, Mapping[str, bytes]],
        journal_path: str | Path | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.trusted_approver_keys = trusted_approver_keys
        self.trusted_executor_keys = trusted_executor_keys
        self.clock = clock
        self._lock = threading.Lock()
        self._executed: dict[str, tuple[str, dict[str, object]]] = {}
        self._inflight: dict[str, tuple[str, threading.Event]] = {}
        self._journal_path = Path(journal_path) if journal_path is not None else None
        self._journal_seq = 0
        self._journal_head = "0" * 64
        if self._journal_path is not None and self._journal_path.exists():
            raw_j = self._journal_path.read_bytes()
            if raw_j:
                if not raw_j.endswith(b"\n"):
                    raise ProtocolError("truncated IdempotentEffectCoordinator journal (missing LF)")
                prev = "0" * 64
                for idx, raw_line in enumerate(raw_j.splitlines()):
                    if not raw_line:
                        raise ProtocolError("empty line in IdempotentEffectCoordinator journal")
                    try:
                        rec = json.loads(raw_line.decode("utf-8"))
                    except (UnicodeError, json.JSONDecodeError) as exc:
                        raise ProtocolError("corrupted JSON in IdempotentEffectCoordinator journal") from exc
                    if not isinstance(rec, dict) or "hash" not in rec:
                        raise ProtocolError("malformed record in IdempotentEffectCoordinator journal")
                    unsigned = {k: v for k, v in rec.items() if k != "hash"}
                    exp_hash = hashlib.sha256(
                        b"NeuralClear/effect-journal/v1\n" + _utf8_json(unsigned)
                    ).hexdigest()
                    if (
                        rec["hash"] != exp_hash
                        or unsigned.get("seq") != idx
                        or unsigned.get("previous") != prev
                    ):
                        raise ProtocolError("tampered hash chain in IdempotentEffectCoordinator journal")
                    self._executed[str(unsigned["idempotency_key"])] = (
                        str(unsigned["plan_sha256"]),
                        dict(unsigned["outcome"]),
                    )
                    prev = exp_hash
                    self._journal_seq = idx + 1
                    self._journal_head = exp_hash

    def execute_effect(
        self,
        *,
        effect_class: str,
        capability_id: str,
        parameters: Mapping[str, object],
        handler: Callable[[Mapping[str, object]], Mapping[str, object]],
        plan: Mapping[str, object] | None = None,
        commit_token: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        if effect_class not in VALID_EFFECT_CLASSES:
            raise ProtocolError(f"unknown effect_class '{effect_class}'")
        if effect_class in (EFFECT_READ_ONLY, EFFECT_PURE_COMPUTE):
            return {"replayed": False, "result": dict(handler(parameters))}

        # Effectful path requires verified Plan + verified CommitToken!
        if plan is None or commit_token is None:
            raise ProtocolError("EFFECT_COMMIT_REQUIRED: effectful capability requires Plan and CommitToken")

        executor = str(plan.get("executor", ""))
        exec_kid = str(plan.get("key_id", ""))
        exec_pub = self.trusted_executor_keys.get(executor, {}).get(exec_kid)
        if exec_pub is None:
            raise ProtocolError("untrusted effect plan executor key")

        unsigned_plan = {
            k: v for k, v in plan.items() if k not in ("key_id", "plan_sha256", "signature")
        }
        plan_bytes = EFFECT_PLAN_DOMAIN + _utf8_json(unsigned_plan)
        computed_plan_sha = hashlib.sha256(plan_bytes).hexdigest()
        if (
            computed_plan_sha != plan.get("plan_sha256")
            or not ed25519_verify(exec_pub, plan_bytes, bytes.fromhex(str(plan["signature"])))
        ):
            raise ProtocolError("EFFECT_PLAN_INVALID: invalid plan digest or signature")

        actual_params_sha = hashlib.sha256(_utf8_json(dict(parameters))).hexdigest()
        if (
            plan.get("capability_id") != capability_id
            or plan.get("parameters_sha256") != actual_params_sha
        ):
            raise ProtocolError(
                "EFFECT_PLAN_MISMATCH: execution parameters or capability differ from approved plan"
            )

        approver = str(commit_token.get("approver", ""))
        app_kid = str(commit_token.get("key_id", ""))
        app_pub = self.trusted_approver_keys.get(approver, {}).get(app_kid)
        if app_pub is None:
            raise ProtocolError("untrusted commit token approver")
        if float(self.clock()) >= int(commit_token["expires_at"]):  # type: ignore[arg-type]
            raise ProtocolError("EFFECT_COMMIT_EXPIRED: commit token has expired")

        unsigned_commit = {
            "approver": approver,
            "expires_at": commit_token["expires_at"],
            "idempotency_key": commit_token["idempotency_key"],
            "plan_id": commit_token["plan_id"],
            "plan_sha256": commit_token["plan_sha256"],
        }
        if (
            unsigned_commit["plan_id"] != plan["plan_id"]
            or unsigned_commit["plan_sha256"] != computed_plan_sha
            or unsigned_commit["idempotency_key"] != plan["idempotency_key"]
        ):
            raise ProtocolError("EFFECT_COMMIT_MISMATCH: commit token does not match plan")
        if not ed25519_verify(
            app_pub,
            EFFECT_COMMIT_DOMAIN + canonical(unsigned_commit),
            bytes.fromhex(str(commit_token["signature"])),
        ):
            raise ProtocolError("EFFECT_COMMIT_INVALID: invalid Ed25519 commit signature")

        idem_key = str(plan["idempotency_key"])
        with self._lock:
            if idem_key in self._executed:
                prev_sha, prev_outcome = self._executed[idem_key]
                if prev_sha != computed_plan_sha:
                    raise ProtocolError("IDEMPOTENCY_CONFLICT: idempotency_key reused for different plan")
                return {"replayed": True, "result": deepcopy(prev_outcome)}
            inflight = self._inflight.get(idem_key)
            if inflight is not None:
                inflight_sha, done_ev = inflight
                if inflight_sha != computed_plan_sha:
                    raise ProtocolError("IDEMPOTENCY_CONFLICT: concurrent idempotency_key plan mismatch")
                wait_for_inflight = True
            else:
                done_ev = threading.Event()
                self._inflight[idem_key] = (computed_plan_sha, done_ev)
                wait_for_inflight = False

        if wait_for_inflight:
            done_ev.wait(timeout=30.0)
            with self._lock:
                if idem_key in self._executed:
                    prev_sha, prev_outcome = self._executed[idem_key]
                    if prev_sha != computed_plan_sha:
                        raise ProtocolError("IDEMPOTENCY_CONFLICT: idempotency_key reused for different plan")
                    return {"replayed": True, "result": deepcopy(prev_outcome)}
            raise ProtocolError(f"IDEMPOTENCY_INFLIGHT_FAILED: concurrent execution of '{idem_key}' did not complete")

        try:
            # Run external side-effect handler outside the global lock so distinct keys run in parallel!
            outcome = dict(handler(parameters))
            with self._lock:
                self._executed[idem_key] = (computed_plan_sha, deepcopy(outcome))
                if self._journal_path is not None:
                    self._journal_path.parent.mkdir(parents=True, exist_ok=True)
                    unsigned_j = {
                        "idempotency_key": idem_key,
                        "outcome": outcome,
                        "plan_sha256": computed_plan_sha,
                        "previous": self._journal_head,
                        "seq": self._journal_seq,
                    }
                    j_hash = hashlib.sha256(
                        b"NeuralClear/effect-journal/v1\n" + _utf8_json(unsigned_j)
                    ).hexdigest()
                    with open(self._journal_path, "ab") as jf:
                        jf.write(_utf8_json({**unsigned_j, "hash": j_hash}) + b"\n")
                        jf.flush()
                        os.fsync(jf.fileno())
                    self._journal_seq += 1
                    self._journal_head = j_hash
            return {"replayed": False, "result": outcome}
        finally:
            with self._lock:
                self._inflight.pop(idem_key, None)
                done_ev.set()


@dataclass
class _SagaStepRecord:
    step_id: str
    forward_result: Mapping[str, object]
    compensate_fn: Callable[[Mapping[str, object]], Mapping[str, object]]


class SagaCoordinator:
    """Executes multi-agent side-effect workflows with fault-isolated reverse-order compensation."""

    def __init__(self) -> None:
        self._committed: list[_SagaStepRecord] = []
        self.compensation_log: list[tuple[str, dict[str, object]]] = []
        self.compensation_errors: list[tuple[str, str]] = []

    def run_step(
        self,
        step_id: str,
        forward_fn: Callable[[], Mapping[str, object]],
        compensate_fn: Callable[[Mapping[str, object]], Mapping[str, object]],
    ) -> Mapping[str, object]:
        _check_id(step_id, "step_id")
        try:
            res = dict(forward_fn())
            self._committed.append(
                _SagaStepRecord(step_id=step_id, forward_result=res, compensate_fn=compensate_fn)
            )
            return res
        except Exception as exc:
            # Roll back ALL previously committed external effects in strict reverse order—even if
            # an intermediate compensation callback fails, never leave earlier steps orphaned!
            for prior in reversed(self._committed):
                try:
                    comp_out = dict(prior.compensate_fn(prior.forward_result))
                    self.compensation_log.append((prior.step_id, comp_out))
                except Exception as comp_exc:  # noqa: BLE001
                    self.compensation_errors.append((prior.step_id, str(comp_exc)))
            self._committed.clear()
            err_suffix = (
                f" (partial compensation errors: {self.compensation_errors})"
                if self.compensation_errors
                else ""
            )
            raise ProtocolError(
                f"SAGA_ABORTED_AND_COMPENSATED at '{step_id}': {exc}{err_suffix}"
            ) from exc
