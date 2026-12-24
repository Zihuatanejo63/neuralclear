"""Accelerated, constant-time Ed25519 backend with strict RFC 8032 / SPEC A.6 torsion guards.

Automatically uses native OpenSSL via ``cryptography`` when installed (~0.04 ms per sign/verify,
constant-time scalar arithmetic), falling back to ``neuralclear.ed25519`` pure-Python reference
math only in minimal environments without ``cryptography``.

CRITICAL SECURITY INVARIANT:
Raw OpenSSL Ed25519 uses the cofactored verification equation and accepts small-order torsion
public keys / R points (e.g., identity ``0100...00`` or order-4 ``0000...00`` with ``S=0``).
Before invoking OpenSSL ``verify``, this module deterministically rejects:
1. Non-canonical field encodings (``y >= P`` or negative zero ``y == 0, sign == 1``)
2. Non-canonical scalars (``S >= L``)
3. All 8 small-order torsion points on Curve25519 / Edwards25519.
"""

from __future__ import annotations

from collections import OrderedDict
import threading

from . import ed25519 as _py_ed25519

P = _py_ed25519.P
L = _py_ed25519.L

# Complete set of 8 canonical 32-byte low-order torsion points on Edwards25519 ([8]Q == Identity).
LOW_ORDER_POINTS_8: frozenset[bytes] = frozenset(
    {
        bytes.fromhex("01" + "00" * 31),  # Order 1 (Identity)
        bytes.fromhex("ec" + "ff" * 30 + "7f"),  # Order 2 (0, -1)
        bytes.fromhex("00" * 32),  # Order 4
        bytes.fromhex("00" * 31 + "80"),  # Order 4
        bytes.fromhex("26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05"),  # Order 8
        bytes.fromhex("26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc85"),  # Order 8
        bytes.fromhex("c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac037a"),  # Order 8
        bytes.fromhex("c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac03fa"),  # Order 8
    }
)

try:
    from cryptography.exceptions import InvalidSignature as _InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey as _OSSLPriv,
        Ed25519PublicKey as _OSSLPub,
    )

    BACKEND = "openssl-cryptography"
    _HAS_OPENSSL = True
except ImportError:  # pragma: no cover
    BACKEND = "pure-python-reference"
    _HAS_OPENSSL = False

_CACHE_MAX = 512
_cache_lock = threading.Lock()
_priv_cache: OrderedDict[bytes, object] = OrderedDict()
_pub_cache: OrderedDict[bytes, tuple[object, bytes]] = OrderedDict()


def is_canonical_non_torsion_point(encoded: bytes) -> bool:
    """Return True iff ``encoded`` is 32 bytes, canonical (< P, not -0), and not 8-torsion."""
    if not isinstance(encoded, bytes) or len(encoded) != 32:
        return False
    if encoded in LOW_ORDER_POINTS_8:
        return False
    val = int.from_bytes(encoded, "little")
    y, sign = val & ((1 << 255) - 1), val >> 255
    if y >= P or (y == 0 and sign == 1):
        return False
    return True


def _get_priv(seed: bytes):
    if not isinstance(seed, bytes) or len(seed) != 32:
        raise ValueError("Ed25519 seed must be 32 bytes")
    with _cache_lock:
        hit = _priv_cache.get(seed)
        if hit is not None:
            _priv_cache.move_to_end(seed)
            return hit
    priv = _OSSLPriv.from_private_bytes(seed)
    with _cache_lock:
        _priv_cache[seed] = priv
        if len(_priv_cache) > _CACHE_MAX:
            _priv_cache.popitem(last=False)
    return priv


def _get_pub(public: bytes):
    with _cache_lock:
        hit = _pub_cache.get(public)
        if hit is not None:
            _pub_cache.move_to_end(public)
            return hit[0]
    pub_obj = _OSSLPub.from_public_bytes(public)
    with _cache_lock:
        _pub_cache[public] = (pub_obj, public)
        if len(_pub_cache) > _CACHE_MAX:
            _pub_cache.popitem(last=False)
    return pub_obj


def public_key(seed: bytes) -> bytes:
    if _HAS_OPENSSL:
        priv = _get_priv(seed)
        return priv.public_key().public_bytes_raw()
    return _py_ed25519.public_key(seed)


def sign(seed: bytes, message: bytes) -> bytes:
    if not isinstance(message, (bytes, bytearray)):
        raise TypeError("message must be bytes")
    if _HAS_OPENSSL:
        priv = _get_priv(seed)
        return priv.sign(bytes(message))
    return _py_ed25519.sign(seed, bytes(message))


def verify(public: bytes, message: bytes, signature: bytes) -> bool:
    if (
        not isinstance(public, bytes)
        or not isinstance(signature, bytes)
        or not isinstance(message, (bytes, bytearray))
        or len(signature) != 64
    ):
        return False
    if not is_canonical_non_torsion_point(public):
        return False
    r_bytes = signature[:32]
    if not is_canonical_non_torsion_point(r_bytes):
        return False
    s_int = int.from_bytes(signature[32:], "little")
    if s_int >= L:
        return False
    if _HAS_OPENSSL:
        try:
            pub_obj = _get_pub(public)
            pub_obj.verify(signature, bytes(message))
            return True
        except (_InvalidSignature, ValueError, TypeError):
            return False
    return _py_ed25519.verify(public, bytes(message), signature)
