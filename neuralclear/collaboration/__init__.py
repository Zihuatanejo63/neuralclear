"""L3 Collaboration layer: handoff, delegation, persistent Keep-Alive SSE sessions (with mid-flight steer), and Side-Effect Sagas."""

from ..handoff import Handoff
from ..handoff_delegation import (
    DelegationCoordinator,
    issue_delegation_grant,
    select_peers,
    verify_delegation_chain,
)
from ..persistent_session import (
    PersistentSessionClient,
    PersistentSessionHTTPServer,
    SSEEvent,
    TaskExecutionOutput,
    parse_sse_frames,
)
from ..taint_and_effects import (
    EFFECT_EFFECTFUL,
    EFFECT_PURE_COMPUTE,
    EFFECT_READ_ONLY,
    IdempotentEffectCoordinator,
    SagaCoordinator,
    create_effect_plan,
    issue_effect_commit_token,
)

__all__ = [
    "DelegationCoordinator",
    "EFFECT_EFFECTFUL",
    "EFFECT_PURE_COMPUTE",
    "EFFECT_READ_ONLY",
    "Handoff",
    "IdempotentEffectCoordinator",
    "PersistentSessionClient",
    "PersistentSessionHTTPServer",
    "SSEEvent",
    "SagaCoordinator",
    "TaskExecutionOutput",
    "create_effect_plan",
    "issue_delegation_grant",
    "issue_effect_commit_token",
    "parse_sse_frames",
    "select_peers",
    "verify_delegation_chain",
]
