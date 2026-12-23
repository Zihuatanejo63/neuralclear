"""L1-L2 Protocol & Context layer: wire frames, artifacts, snapshots, and SharedContextVault."""

from ..core import ProtocolError
from ..handoff import Handoff, LIMIT, PROFILE
from ..handoff_resumable import ContextSnapshot, ResumableSessionStore, compute_snapshot_hash
from ..handoff_transport import (
    ArtifactRef,
    ArtifactStore,
    ContextPolicy,
    HTTPHandoffClient,
    HTTPHandoffError,
    HTTPHandoffServer,
    HandoffChannel,
    PipeHandoffTransport,
    TransportLimits,
    load_strict_json,
)
from ..shared_context import (
    SharedContextHTTPClient,
    SharedContextHTTPServer,
    SharedContextVault,
    decode_grant_header,
    encode_grant_header,
    issue_context_grant,
    sign_context_delta,
    verify_context_delta,
    verify_context_grant,
)

__all__ = [
    "ArtifactRef",
    "ArtifactStore",
    "ContextPolicy",
    "ContextSnapshot",
    "HTTPHandoffClient",
    "HTTPHandoffError",
    "HTTPHandoffServer",
    "Handoff",
    "HandoffChannel",
    "LIMIT",
    "PROFILE",
    "PipeHandoffTransport",
    "ProtocolError",
    "ResumableSessionStore",
    "SharedContextHTTPClient",
    "SharedContextHTTPServer",
    "SharedContextVault",
    "TransportLimits",
    "compute_snapshot_hash",
    "decode_grant_header",
    "encode_grant_header",
    "issue_context_grant",
    "load_strict_json",
    "sign_context_delta",
    "verify_context_delta",
    "verify_context_grant",
]
