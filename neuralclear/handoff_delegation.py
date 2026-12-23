"""V0.8 bounded multi-hop delegation across operators, lock-free fan-out, and A2A adapter.

Enforces:
- Cryptographically signed Ed25519 delegation chains with strict monotonic attenuation
  of ``max_depth``, ``deadline``, ``cost_limit``, and ``allowed_context_keys``
- Peer selection by declared profile/version/capability/modality constraints and availability
- Concurrent multi-peer fan-out that NEVER holds tenant/state locks during remote HTTP calls,
  isolating slow or failing peers cleanly
- Bidirectional A2A Agent Card mapping preserving ``public_identity_verified=False`` and
  explicit profile negotiation without silent downgrade.
"""

from __future__ import annotations

import concurrent.futures
from copy import deepcopy
from dataclasses import dataclass
import threading
import time
from typing import Callable, Iterable, Mapping, Sequence

from .core import ProtocolError
from .handoff import PROFILE
from .handoff_resumable import PeerKeyPair
from .handoff_transport import (
     ContextPolicy,
    DEFAULT_MODALITIES,
    HTTPHandoffClient,
    HTTPHandoffError,
    SUPPORTED_VERSIONS,
    TransportLimits,
    build_agent_descriptor,
    negotiate_profile,
    validate_agent_descriptor,
)
from .wire import MAX_INTEGER, sign as wire_sign, verify_signature

DELEGATION_DOMAIN = "delegation"

_GRANT_UNSIGNED_FIELDS = {
    "profile",
    "grant_id",
    "parent_grant_id",
    "root_session",
    "issuer",
    "delegate",
    "depth",
    "max_depth",
    "deadline",
    "cost_limit",
    "allowed_context_keys",
}
_GRANT_SIGNED_FIELDS = _GRANT_UNSIGNED_FIELDS | {"algorithm", "key_id", "signature"}


def issue_delegation_grant(
    *,
    grant_id: str,
    root_session: str,
    issuer_keypair: PeerKeyPair,
    delegate: str,
    max_depth: int,
    deadline: int,
    cost_limit: int,
    allowed_context_keys: Sequence[str],
    parent_grant: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Issue an Ed25519-signed delegation grant with monotonic authority attenuation."""
    if issuer_keypair.peer_id == delegate:
        raise ProtocolError("cannot delegate to self")
    if type(max_depth) is not int or not (1 <= max_depth <= 8):
        raise ProtocolError("max_depth must be an integer in 1..8")
    if type(deadline) is not int or not (1 <= deadline <= MAX_INTEGER):
        raise ProtocolError("invalid delegation deadline")
    if type(cost_limit) is not int or not (0 <= cost_limit <= MAX_INTEGER):
        raise ProtocolError("invalid delegation cost_limit")
    keys_sorted = sorted({str(k) for k in allowed_context_keys})
    if not keys_sorted or any(not k.strip() for k in keys_sorted):
        raise ProtocolError("allowed_context_keys must be non-empty")

    if parent_grant is None:
        depth = 1
        parent_id = ""
    else:
        if parent_grant.get("delegate") != issuer_keypair.peer_id:
            raise ProtocolError("sub-delegation issuer must equal parent grant delegate")
        if parent_grant.get("root_session") != root_session:
            raise ProtocolError("root_session mismatch across delegation chain")
        parent_depth = int(parent_grant["depth"])  # type: ignore[arg-type]
        parent_max = int(parent_grant["max_depth"])  # type: ignore[arg-type]
        if parent_depth >= parent_max:
            raise ProtocolError("delegation depth limit exceeded")
        depth = parent_depth + 1
        if max_depth > parent_max:
            raise ProtocolError("sub-delegation cannot increase max_depth")
        if deadline > int(parent_grant["deadline"]):  # type: ignore[arg-type]
            raise ProtocolError("sub-delegation cannot extend parent deadline")
        if cost_limit > int(parent_grant["cost_limit"]):  # type: ignore[arg-type]
            raise ProtocolError("sub-delegation cannot exceed parent cost_limit")
        parent_keys = set(parent_grant["allowed_context_keys"])  # type: ignore[arg-type]
        if not set(keys_sorted).issubset(parent_keys):
            raise ProtocolError("sub-delegation cannot widen allowed_context_keys")
        parent_id = str(parent_grant["grant_id"])

    body: dict[str, object] = {
        "profile": PROFILE,
        "grant_id": grant_id,
        "parent_grant_id": parent_id,
        "root_session": root_session,
        "issuer": issuer_keypair.peer_id,
        "delegate": delegate,
        "depth": depth,
        "max_depth": max_depth,
        "deadline": deadline,
        "cost_limit": cost_limit,
        "allowed_context_keys": keys_sorted,
    }
    return wire_sign(
        body,
        issuer_keypair.seed,
        issuer_keypair.key_id,
        algorithm="Ed25519",
        domain=DELEGATION_DOMAIN,
    )


def verify_delegation_chain(
    chain: Sequence[Mapping[str, object]],
    *,
    trusted_peer_keys: Mapping[str, Mapping[str, bytes]],
    now: float | None = None,
) -> dict[str, object]:
    """Verify an ordered chain of Ed25519-signed delegation grants from root to leaf."""
    if not isinstance(chain, Sequence) or len(chain) == 0:
        raise ProtocolError("non-empty delegation chain required")
    current_time = time.time() if now is None else float(now)
    seen_ids: set[str] = set()
    seen_peers: set[str] = set()
    prev: Mapping[str, object] | None = None

    for idx, grant in enumerate(chain):
        if not isinstance(grant, dict) or set(grant) != _GRANT_SIGNED_FIELDS:
            raise ProtocolError("invalid delegation grant fields")
        if grant["profile"] != PROFILE or grant["algorithm"] != "Ed25519":
            raise ProtocolError("unsupported delegation profile or algorithm")
        gid = str(grant["grant_id"])
        if not gid or gid in seen_ids:
            raise ProtocolError("duplicate or empty grant_id in chain")
        seen_ids.add(gid)

        issuer = str(grant["issuer"])
        delegate = str(grant["delegate"])
        if issuer == delegate:
            raise ProtocolError("self-delegation is forbidden")
        if idx == 0:
            seen_peers.add(issuer)
        if delegate in seen_peers:
            raise ProtocolError(
                f"DELEGATION_LOOP_DETECTED: circular delegation cycle back to '{delegate}'"
            )
        seen_peers.add(delegate)

        key_id = str(grant["key_id"])
        peer_keys = trusted_peer_keys.get(issuer)
        if not peer_keys or key_id not in peer_keys:
            raise ProtocolError(f"untrusted delegation issuer '{issuer}:{key_id}'")
        verify_signature(
            grant,
            {key_id: ("Ed25519", peer_keys[key_id])},
            domain=DELEGATION_DOMAIN,
        )

        depth = grant["depth"]
        max_depth = grant["max_depth"]
        deadline = grant["deadline"]
        cost_limit = grant["cost_limit"]
        if (
            type(depth) is not int
            or type(max_depth) is not int
            or not (1 <= depth <= max_depth <= 8)
        ):
            raise ProtocolError("delegation depth out of bounds")
        if type(deadline) is not int or current_time >= deadline:
            raise ProtocolError("delegation grant has expired")
        if type(cost_limit) is not int or cost_limit < 0:
            raise ProtocolError("invalid delegation cost_limit")
        allowed_keys = grant["allowed_context_keys"]
        if not isinstance(allowed_keys, list) or not allowed_keys:
            raise ProtocolError("invalid allowed_context_keys")

        if idx == 0:
            if depth != 1 or grant["parent_grant_id"] != "":
                raise ProtocolError("root delegation grant must start at depth=1")
        else:
            assert prev is not None
            if (
                grant["parent_grant_id"] != prev["grant_id"]
                or grant["root_session"] != prev["root_session"]
                or issuer != prev["delegate"]
                or depth != int(prev["depth"]) + 1  # type: ignore[arg-type]
                or max_depth > int(prev["max_depth"])  # type: ignore[arg-type]
                or deadline > int(prev["deadline"])  # type: ignore[arg-type]
                or cost_limit > int(prev["cost_limit"])  # type: ignore[arg-type]
                or not set(allowed_keys).issubset(set(prev["allowed_context_keys"]))  # type: ignore[arg-type]
            ):
                raise ProtocolError("delegation chain attenuation invariant violated")
        prev = grant

    assert prev is not None
    return deepcopy(dict(prev))


def to_a2a_agent_card(
    descriptor: Mapping[str, object],
    *,
    name: str | None = None,
    description: str = "NeuralClear Handoff-capable agent",
) -> dict[str, object]:
    """Export a validated NeuralClear agent descriptor as an A2A-compatible Agent Card."""
    validated = validate_agent_descriptor(dict(descriptor))
    modalities = list(validated["modalities"])  # type: ignore[arg-type]
    return {
        "name": name or str(validated["agent_id"]),
        "description": description,
        "url": validated["endpoint"],
        "version": validated["descriptor_version"],
        "defaultInputModes": modalities,
        "defaultOutputModes": modalities,
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": True,
        },
        "authentication": {
            "schemes": list(validated["authentication"]["schemes"]),  # type: ignore[index]
        },
        "extensions": {
            "neuralclear": {
                "experimental": True,
                "agent_id": validated["agent_id"],
                "supported_profiles": deepcopy(validated["supported_profiles"]),
                "authentication": deepcopy(validated["authentication"]),
                "limits": deepcopy(validated["limits"]),
            }
        },
    }


def from_a2a_agent_card(card: Mapping[str, object]) -> dict[str, object]:
    """Extract and validate a NeuralClear descriptor from an A2A Agent Card or fail closed."""
    if not isinstance(card, dict):
        raise ProtocolError("invalid A2A Agent Card")
    ext = card.get("extensions")
    if not isinstance(ext, dict) or not isinstance(ext.get("neuralclear"), dict):
        raise HTTPHandoffError(
            "UNSUPPORTED_VERSION",
            "A2A Agent Card does not advertise extensions.neuralclear",
            status_code=406,
        )
    nc = ext["neuralclear"]
    modes = card.get("defaultInputModes") or list(DEFAULT_MODALITIES)
    descriptor = {
        "descriptor_version": str(card.get("version", SUPPORTED_VERSIONS[-1])),
        "experimental": nc.get("experimental"),
        "agent_id": nc.get("agent_id"),
        "endpoint": card.get("url"),
        "supported_profiles": nc.get("supported_profiles"),
        "modalities": modes,
        "authentication": nc.get("authentication"),
        "limits": nc.get("limits"),
    }
    return validate_agent_descriptor(descriptor)


@dataclass(frozen=True)
class CandidatePeer:
    """Candidate remote agent with optional availability flag and historical evidence score."""

    base_url: str
    descriptor: dict[str, object]
    available: bool = True
    evidence_score: float = 0.0


def select_peers(
    candidates: Iterable[CandidatePeer],
    *,
    version: str = "0.7",
    required_capabilities: Sequence[str] = ("turn.jsonl", "context.explicit"),
    required_modalities: Sequence[str] = ("text/plain",),
    min_artifact_bytes: int = 0,
) -> list[CandidatePeer]:
    """Select compatible, available peers ordered by descending evidence score."""
    matched: list[CandidatePeer] = []
    for cand in candidates:
        if not cand.available:
            continue
        try:
            negotiate_profile(
                cand.descriptor,
                profile=PROFILE,
                version=version,
                capabilities=required_capabilities,
                modalities=required_modalities,
            )
            max_art = int(cand.descriptor["limits"]["max_artifact_bytes"])  # type: ignore[index]
            if max_art < min_artifact_bytes:
                continue
        except ProtocolError:
            continue
        matched.append(cand)
    matched.sort(key=lambda c: (-c.evidence_score, str(c.descriptor["agent_id"])))
    return matched


@dataclass(frozen=True)
class SubtaskSpec:
    """One bounded delegated task dispatched to an external operator's agent."""

    task_id: str
    peer_id: str
    peer_base_url: str
    prompt: str
    context_keys: tuple[str, ...]
    cost_budget: int
    timeout_seconds: float
    grant_chain: tuple[dict[str, object], ...]


@dataclass(frozen=True)
class SubtaskOutcome:
    task_id: str
    peer_id: str
    ok: bool
    delivery: str | None
    error: str | None
    elapsed_seconds: float


class DelegationCoordinator:
    """Executes bounded multi-peer delegations without holding tenant locks during remote I/O."""

    def __init__(
        self,
        local_keypair: PeerKeyPair,
        *,
        trusted_peer_keys: Mapping[str, Mapping[str, bytes]],
        clock: Callable[[], float] = time.time,
    ):
        self.local_keypair = local_keypair
        self.trusted_peer_keys = trusted_peer_keys
        self.clock = clock
        self._state_lock = threading.Lock()
        self._tenant_reserved_cost: dict[str, int] = {}
        self._completed_grants: set[str] = set()
        self.lock_hold_max_seconds: float = 0.0

    def _with_short_lock(self, fn: Callable[[], object]) -> object:
        t0 = time.perf_counter()
        with self._state_lock:
            t_acquired = time.perf_counter()
            try:
                return fn()
            finally:
                held = time.perf_counter() - t_acquired
                if held > self.lock_hold_max_seconds:
                    self.lock_hold_max_seconds = held
                _ = t0

    def reserved_cost(self, tenant_id: str) -> int:
        with self._state_lock:
            return self._tenant_reserved_cost.get(tenant_id, 0)

    def execute_subtask(
        self,
        tenant_id: str,
        tenant_cost_cap: int,
        source_context: Mapping[str, str],
        spec: SubtaskSpec,
        *,
        version: str = "0.7",
    ) -> SubtaskOutcome:
        start = time.perf_counter()
        leaf_grant = verify_delegation_chain(
            spec.grant_chain,
            trusted_peer_keys=self.trusted_peer_keys,
            now=self.clock(),
        )
        if leaf_grant["issuer"] != self.local_keypair.peer_id or leaf_grant["delegate"] != spec.peer_id:
            raise ProtocolError("grant issuer/delegate mismatch for subtask")
        if spec.cost_budget > int(leaf_grant["cost_limit"]):  # type: ignore[arg-type]
            raise ProtocolError("subtask cost_budget exceeds signed grant cost_limit")

        policy = ContextPolicy(
            allowed_keys={spec.peer_id: leaf_grant["allowed_context_keys"]}  # type: ignore[arg-type]
        )
        projected_context = policy.project(spec.peer_id, source_context, spec.context_keys)
        gid = str(leaf_grant["grant_id"])

        def _reserve() -> None:
            if gid in self._completed_grants:
                raise ProtocolError("delegation grant replay")
            cur = self._tenant_reserved_cost.get(tenant_id, 0)
            if cur + spec.cost_budget > tenant_cost_cap:
                raise ProtocolError("tenant delegation budget exceeded")
            self._tenant_reserved_cost[tenant_id] = cur + spec.cost_budget
            self._completed_grants.add(gid)

        self._with_short_lock(_reserve)

        # Remote network discovery, negotiation, and inference happen COMPLETELY OUTSIDE _state_lock!
        client = HTTPHandoffClient(
            self.local_keypair.peer_id,
            spec.peer_base_url,
            keypair=self.local_keypair,
            version=version,
            capabilities=("turn.jsonl", "context.explicit"),
            context_policy=policy,
            timeout=spec.timeout_seconds,
        )
        try:
            channel = client.connect(expected_peer_id=spec.peer_id)
            remaining = float(leaf_grant["deadline"]) - float(self.clock())  # type: ignore[arg-type]
            if remaining <= 0:
                client.cancel_session("delegation deadline reached")
                raise TimeoutError("delegation deadline reached before send")
            channel.send("handoff", spec.prompt, context=projected_context)
            reply = channel.receive()
            if reply["kind"] != "deliver":
                if reply["kind"] != "cancel":
                    channel.send("cancel", "expected direct delivery in bounded subtask")
                raise ProtocolError(f"unexpected delegated reply kind '{reply['kind']}'")
            channel.send("accept", "子任务交付核验通过")
            return SubtaskOutcome(
                task_id=spec.task_id,
                peer_id=spec.peer_id,
                ok=True,
                delivery=str(reply["text"]),
                error=None,
                elapsed_seconds=time.perf_counter() - start,
            )
        except Exception as exc:
            # Release unused budget reservation on failed/timed-out peer and cancel safely if connected.
            def _release() -> None:
                cur = self._tenant_reserved_cost.get(tenant_id, 0)
                self._tenant_reserved_cost[tenant_id] = max(0, cur - spec.cost_budget)

            self._with_short_lock(_release)
            if client.handoff is not None and client.handoff.session is not None:
                try:
                    client.cancel_session(f"isolated peer failure: {type(exc).__name__}")
                except Exception:
                    pass
            return SubtaskOutcome(
                task_id=spec.task_id,
                peer_id=spec.peer_id,
                ok=False,
                delivery=None,
                error=str(exc),
                elapsed_seconds=time.perf_counter() - start,
            )
        finally:
            client.close()

    def fan_out(
        self,
        tenant_id: str,
        tenant_cost_cap: int,
        source_context: Mapping[str, str],
        subtasks: Sequence[SubtaskSpec],
        *,
        max_workers: int = 4,
    ) -> list[SubtaskOutcome]:
        """Dispatch independent delegated subtasks concurrently while isolating slow/failing peers."""
        if not subtasks:
            return []
        workers = min(max_workers, len(subtasks))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(
                    self.execute_subtask,
                    tenant_id,
                    tenant_cost_cap,
                    source_context,
                    spec,
                )
                for spec in subtasks
            ]
            return [f.result() for f in futures]
