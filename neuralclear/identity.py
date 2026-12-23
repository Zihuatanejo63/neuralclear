"""Decentralized Self-Certifying Agent Identity (``did:nc:ed25519:...``) & Key Rotation Chain.

Solves long-term identity bootstrap & lifecycle without a central certificate authority:
1. **Self-Certifying Root ID**: ``did:nc:ed25519:<base64url-32byte-genesis-pubkey>``. Any peer can
   cryptographically verify that an agent possesses the genesis key directly from its ID string—no
   central registry or fixed domain required (survives IP, cloud, and domain migrations).
2. **Dual-Signed Key Rotation Log (``NeuralClear/key-rotation/v1``)**: An agent rotates from
   ``old_key`` to ``new_key`` by signing a canonical statement with BOTH ``old_key`` (authorizing
   succession) and ``new_key`` (proving possession of the successor key), forming a hash-linked
   chain from the genesis ``did:nc:ed25519:...`` root.
3. **Terminal Revocation Tombstone (``NeuralClear/key-revoke/v1``)**: Permanently retires a
   compromised or decommissioned ``did:nc:ed25519:...`` identity so no further rotations or
   requests are accepted.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import time
from typing import Mapping, Sequence

from .core import ProtocolError
from .crypto_accel import is_canonical_non_torsion_point, public_key, sign, verify
from .wire import ZERO_HASH, canonical

DID_PREFIX = "did:nc:ed25519:"
ROTATION_DOMAIN = b"NeuralClear/key-rotation/v1\n"
REVOCATION_DOMAIN = b"NeuralClear/key-revoke/v1\n"


def did_from_public_key(genesis_public_key: bytes) -> str:
    """Derive a self-certifying ``did:nc:ed25519:<base64url>`` from a 32-byte Ed25519 public key."""
    if not is_canonical_non_torsion_point(genesis_public_key):
        raise ProtocolError("invalid or low-order Ed25519 genesis public key")
    b64 = base64.urlsafe_b64encode(genesis_public_key).decode("ascii").rstrip("=")
    return f"{DID_PREFIX}{b64}"


def public_key_from_did(did: str) -> bytes:
    """Extract and validate the 32-byte genesis Ed25519 public key embedded in a ``did:nc`` string."""
    if not isinstance(did, str) or not did.startswith(DID_PREFIX):
        raise ProtocolError("invalid did:nc:ed25519 prefix")
    b64 = did[len(DID_PREFIX) :]
    if not b64 or len(b64) > 64:
        raise ProtocolError("invalid did:nc:ed25519 payload length")
    pad = "=" * ((4 - len(b64) % 4) % 4)
    try:
        raw = base64.urlsafe_b64decode((b64 + pad).encode("ascii"))
    except Exception as exc:  # noqa: BLE001
        raise ProtocolError("malformed base64url in did:nc:ed25519") from exc
    if not is_canonical_non_torsion_point(raw):
        raise ProtocolError("did:nc:ed25519 embeds non-canonical or torsion public key")
    # Enforce canonical base64url without non-zero padding bit malleability
    if did_from_public_key(raw) != did:
        raise ProtocolError("non-canonical base64url encoding in did:nc:ed25519")
    return raw


def create_key_rotation(
    *,
    did: str,
    seq: int,
    previous_hash: str,
    old_seed: bytes,
    new_seed: bytes,
    new_key_id: str,
    rotated_at: int | None = None,
) -> dict[str, object]:
    """Create a dual-signed key rotation statement linking ``old_pub -> new_pub``."""
    if type(seq) is not int or seq < 1:
        raise ProtocolError("rotation seq must be an integer >= 1")
    old_pub = public_key(old_seed)
    new_pub = public_key(new_seed)
    if old_pub == new_pub:
        raise ProtocolError("key rotation must transition to a distinct Ed25519 key")
    if seq == 1:
        if previous_hash != ZERO_HASH:
            raise ProtocolError("first rotation (seq=1) must reference ZERO_HASH")
        if public_key_from_did(did) != old_pub:
            raise ProtocolError("seq=1 old_seed does not match genesis key in did")
    ts = int(time.time()) if rotated_at is None else rotated_at
    if type(ts) is not int or ts <= 0:
        raise ProtocolError("rotated_at must be a positive integer")

    unsigned = {
        "did": did,
        "new_key_id": new_key_id,
        "new_public_hex": new_pub.hex(),
        "old_public_hex": old_pub.hex(),
        "previous": previous_hash,
        "rotated_at": ts,
        "seq": seq,
    }
    msg = ROTATION_DOMAIN + canonical(unsigned)
    old_sig = sign(old_seed, msg).hex()
    new_sig = sign(new_seed, msg).hex()
    entry_hash = hashlib.sha256(msg).hexdigest()
    return {
        **unsigned,
        "hash": entry_hash,
        "new_key_signature": new_sig,
        "old_key_signature": old_sig,
    }


def create_key_revocation_tombstone(
    *,
    did: str,
    active_seed: bytes,
    reason: str = "compromised_or_retired",
    revoked_at: int | None = None,
) -> dict[str, object]:
    """Sign an irreversible identity retirement tombstone with the currently active key."""
    ts = int(time.time()) if revoked_at is None else revoked_at
    pub = public_key(active_seed)
    unsigned = {
        "did": did,
        "public_hex": pub.hex(),
        "reason": reason,
        "revoked_at": ts,
    }
    sig = sign(active_seed, REVOCATION_DOMAIN + canonical(unsigned)).hex()
    return {**unsigned, "signature": sig}


@dataclass(frozen=True)
class ResolvedAgentIdentity:
    """Verified current cryptographic state of a self-certifying ``did:nc`` agent."""

    did: str
    genesis_public_key: bytes
    active_public_key: bytes
    active_key_id: str
    rotation_seq: int
    head_hash: str
    revoked: bool = False


def verify_identity_document(
    did: str,
    *,
    rotations: Sequence[Mapping[str, object]] = (),
    revocation: Mapping[str, object] | None = None,
    genesis_key_id: str = "genesis",
    min_expected_seq: int = 0,
) -> ResolvedAgentIdentity:
    """Verify a ``did:nc:ed25519`` identity, its dual-signed rotation chain, and optional tombstone."""
    from .handoff_transport import _check_id

    if type(min_expected_seq) is not int or min_expected_seq < 0:
        raise ProtocolError("min_expected_seq must be a non-negative integer")
    genesis_pub = public_key_from_did(did)
    active_pub = genesis_pub
    active_kid = _check_id(genesis_key_id, "genesis_key_id")
    seen_pubs: set[bytes] = {genesis_pub}
    prev_hash = ZERO_HASH
    prev_ts = 0

    for idx, rot in enumerate(rotations, start=1):
        req_fields = {
            "did",
            "seq",
            "previous",
            "old_public_hex",
            "new_public_hex",
            "new_key_id",
            "rotated_at",
            "hash",
            "old_key_signature",
            "new_key_signature",
        }
        if not isinstance(rot, Mapping) or set(rot.keys()) != req_fields:
            raise ProtocolError("malformed key rotation entry")
        if rot["did"] != did or type(rot["seq"]) is not int or rot["seq"] != idx or rot["previous"] != prev_hash:
            raise ProtocolError("broken key rotation chain linkage or sequence")
        if rot["old_public_hex"] != active_pub.hex():
            raise ProtocolError("rotation old_public_hex does not match current active key")
        new_kid = _check_id(rot["new_key_id"], "new_key_id")
        ts = rot["rotated_at"]
        if type(ts) is not int or ts < prev_ts:
            raise ProtocolError("non-monotonic rotation timestamp")

        try:
            new_pub = bytes.fromhex(str(rot["new_public_hex"]))
            old_sig = bytes.fromhex(str(rot["old_key_signature"]))
            new_sig = bytes.fromhex(str(rot["new_key_signature"]))
        except ValueError as exc:
            raise ProtocolError("invalid hex in key rotation entry") from exc

        if not is_canonical_non_torsion_point(new_pub):
            raise ProtocolError("invalid or low-order successor public key")
        if new_pub in seen_pubs:
            raise ProtocolError("KEY_REUSE_FORBIDDEN: cannot rotate back to a previously used key")

        unsigned = {
            "did": rot["did"],
            "new_key_id": new_kid,
            "new_public_hex": rot["new_public_hex"],
            "old_public_hex": rot["old_public_hex"],
            "previous": rot["previous"],
            "rotated_at": ts,
            "seq": rot["seq"],
        }
        msg = ROTATION_DOMAIN + canonical(unsigned)
        expected_hash = hashlib.sha256(msg).hexdigest()
        if rot["hash"] != expected_hash:
            raise ProtocolError("key rotation entry hash mismatch")
        if not verify(active_pub, msg, old_sig):
            raise ProtocolError("invalid old_key_signature on key rotation")
        if not verify(new_pub, msg, new_sig):
            raise ProtocolError("invalid new_key_signature on key rotation")

        seen_pubs.add(new_pub)
        active_pub = new_pub
        active_kid = new_kid
        prev_hash = expected_hash
        prev_ts = ts

    if len(rotations) < min_expected_seq:
        raise ProtocolError(
            f"ROTATION_ROLLBACK_DETECTED: observed seq {len(rotations)} < min_expected_seq {min_expected_seq}"
        )

    is_revoked = False
    if revocation is not None:
        rev_fields = {"did", "public_hex", "reason", "revoked_at", "signature"}
        if not isinstance(revocation, Mapping) or set(revocation.keys()) != rev_fields:
            raise ProtocolError("malformed key revocation tombstone")
        if revocation["did"] != did or revocation["public_hex"] != active_pub.hex():
            raise ProtocolError("revocation tombstone must be signed by current active key")
        rev_ts = revocation["revoked_at"]
        if type(rev_ts) is not int or rev_ts < prev_ts:
            raise ProtocolError("invalid or regressive revocation timestamp")
        unsigned_rev = {
            "did": revocation["did"],
            "public_hex": revocation["public_hex"],
            "reason": revocation["reason"],
            "revoked_at": rev_ts,
        }
        try:
            rev_sig = bytes.fromhex(str(revocation["signature"]))
        except ValueError as exc:
            raise ProtocolError("invalid hex in revocation signature") from exc
        if not verify(active_pub, REVOCATION_DOMAIN + canonical(unsigned_rev), rev_sig):
            raise ProtocolError("invalid revocation tombstone signature")
        is_revoked = True

    return ResolvedAgentIdentity(
        did=did,
        genesis_public_key=genesis_pub,
        active_public_key=active_pub,
        active_key_id=active_kid,
        rotation_seq=len(rotations),
        head_hash=prev_hash,
        revoked=is_revoked,
    )
