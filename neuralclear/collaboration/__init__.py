"""L3 Collaboration layer: bilateral handoff, bounded multi-hop delegation, and persistent SSE sessions."""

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

__all__ = [
    "DelegationCoordinator",
    "Handoff",
    "PersistentSessionClient",
    "PersistentSessionHTTPServer",
    "SSEEvent",
    "TaskExecutionOutput",
    "issue_delegation_grant",
    "parse_sse_frames",
    "select_peers",
    "verify_delegation_chain",
]
