"""L1-L2 Protocol & Context layer: wire frames, NCBF-v1 binary bindings, SSRF guards, and SharedContextVault."""

from ..core import ProtocolError
from ..handoff import Handoff, LIMIT, PROFILE
from ..handoff_resumable import (
    ContextSnapshot,
    ReplayWindowGuard,
    ResumableSessionStore,
    compute_snapshot_hash,
)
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
from ..narrow_waist import (
    CausalEnvelope,
    NCBF_MAGIC,
    decode_binary_ncbf,
    decode_json_wire,
    encode_binary_ncbf,
    encode_json_wire,
)
from ..network_guard import (
    assert_same_origin,
    assert_url_ssrf_safe,
    build_ssrf_safe_opener,
    create_pinned_http_connection,
    validate_resolved_ip,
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
    "CausalEnvelope",
    "ContextPolicy",
    "ContextSnapshot",
    "HTTPHandoffClient",
    "HTTPHandoffError",
    "HTTPHandoffServer",
    "Handoff",
    "HandoffChannel",
    "LIMIT",
    "NCBF_MAGIC",
    "PROFILE",
    "PipeHandoffTransport",
    "ProtocolError",
    "ReplayWindowGuard",
    "ResumableSessionStore",
    "SharedContextHTTPClient",
    "SharedContextHTTPServer",
    "SharedContextVault",
    "TransportLimits",
    "assert_same_origin",
    "assert_url_ssrf_safe",
    "build_ssrf_safe_opener",
    "compute_snapshot_hash",
    "create_pinned_http_connection",
    "decode_binary_ncbf",
    "decode_grant_header",
    "decode_json_wire",
    "encode_binary_ncbf",
    "encode_grant_header",
    "encode_json_wire",
    "issue_context_grant",
    "load_strict_json",
    "sign_context_delta",
    "validate_resolved_ip",
    "verify_context_delta",
    "verify_context_grant",
]
