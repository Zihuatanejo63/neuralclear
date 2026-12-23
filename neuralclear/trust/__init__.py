"""L4 Trust & Authority layer: accelerated Ed25519, did:nc identities, taint guards, mandates, and verifiers."""

from ..crypto_accel import (
    BACKEND as CRYPTO_BACKEND,
    LOW_ORDER_POINTS_8,
    is_canonical_non_torsion_point,
    public_key,
    sign,
    verify,
)
from ..handoff_resumable import (
    PeerKeyPair,
    ReplayWindowGuard,
    sign_http_request,
    verify_http_request_signature,
)
from ..identity import (
    ResolvedAgentIdentity,
    create_key_revocation_tombstone,
    create_key_rotation,
    did_from_public_key,
    public_key_from_did,
    verify_identity_document,
)
from ..mandates import issue_mandate, validate_mandate
from ..merkle import inclusion, verify_inclusion
from ..proofs import verify_result
from ..shared_context import issue_context_grant, verify_context_grant
from ..taint_and_effects import (
    IdempotentEffectCoordinator,
    InstructionRailGuard,
    SagaCoordinator,
    TaintedValue,
    create_effect_plan,
    ingest_from_peer,
    issue_effect_commit_token,
    owner_promote_after_review,
)
from ..verify import verify as verify_receipt, verify_meter_inclusion

__all__ = [
    "CRYPTO_BACKEND",
    "IdempotentEffectCoordinator",
    "InstructionRailGuard",
    "LOW_ORDER_POINTS_8",
    "PeerKeyPair",
    "ReplayWindowGuard",
    "ResolvedAgentIdentity",
    "SagaCoordinator",
    "TaintedValue",
    "create_effect_plan",
    "create_key_revocation_tombstone",
    "create_key_rotation",
    "did_from_public_key",
    "inclusion",
    "ingest_from_peer",
    "is_canonical_non_torsion_point",
    "issue_context_grant",
    "issue_effect_commit_token",
    "issue_mandate",
    "owner_promote_after_review",
    "public_key",
    "public_key_from_did",
    "sign",
    "sign_http_request",
    "validate_mandate",
    "verify",
    "verify_context_grant",
    "verify_http_request_signature",
    "verify_identity_document",
    "verify_inclusion",
    "verify_meter_inclusion",
    "verify_receipt",
    "verify_result",
]
