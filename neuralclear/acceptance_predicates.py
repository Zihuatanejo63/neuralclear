"""Deterministic Machine-Verifiable Acceptance Predicates (Defeating 'Signed Garbage Delivery').

Bridges natural-language intent with deterministic settlement gates:
- Natural language conveys creative intent, preferences, and nuance.
- ``AcceptanceSpec`` defines objective, machine-checkable boundary conditions (byte bounds,
  UTF-8/JSON format validity, required JSON keys & field types, required/forbidden substrings,
  or exact SHA-256 test-output digests).
- When bound to a ``CommercialHandoffCoordinator`` transaction, ``meter_signed_delivery``
  evaluates ``AcceptanceSpec.verify_payload(delivered_bytes)`` BEFORE appending a meter entry
  to ``StrictEscrowLedger``—preventing a dishonest provider from claiming escrow credits by
  merely signing empty, malformed, or off-schema garbage bytes!
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Mapping

from .core import ProtocolError
from .handoff_transport import load_strict_json

ACCEPTANCE_SPEC_DOMAIN = b"NeuralClear/acceptance-spec/v1\n"
_VALID_FORMATS = {"bytes", "utf8_text", "json_object"}
_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


def _utf8_canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


@dataclass(frozen=True)
class AcceptanceSpec:
    """Objective, deterministic delivery contract verified in < 1 ms without LLM subjectivity."""

    min_bytes: int = 1
    max_bytes: int = 1_048_576
    expected_format: str = "utf8_text"
    required_json_keys: tuple[str, ...] = ()
    json_field_types: Mapping[str, str] = field(default_factory=dict)
    required_substrings: tuple[str, ...] = ()
    forbidden_substrings: tuple[str, ...] = ()
    expected_sha256: str = ""

    def __post_init__(self) -> None:
        from .handoff_transport import _check_sha256

        if (
            type(self.min_bytes) is not int
            or type(self.max_bytes) is not int
            or self.min_bytes < 1
            or self.max_bytes < self.min_bytes
        ):
            raise ProtocolError("invalid AcceptanceSpec min_bytes/max_bytes bounds")
        if self.expected_format not in _VALID_FORMATS:
            raise ProtocolError(f"unsupported AcceptanceSpec format '{self.expected_format}'")
        for ftype in self.json_field_types.values():
            if ftype not in _JSON_TYPES:
                raise ProtocolError(f"unsupported AcceptanceSpec JSON field type '{ftype}'")
        if self.expected_sha256:
            _check_sha256(self.expected_sha256)

    def to_dict(self) -> dict[str, object]:
        doc: dict[str, object] = {
            "expected_format": self.expected_format,
            "forbidden_substrings": list(self.forbidden_substrings),
            "json_field_types": dict(sorted(self.json_field_types.items())),
            "max_bytes": self.max_bytes,
            "min_bytes": self.min_bytes,
            "required_json_keys": sorted(set(self.required_json_keys)),
            "required_substrings": list(self.required_substrings),
        }
        if self.expected_sha256:
            doc["expected_sha256"] = self.expected_sha256
        return doc

    @property
    def spec_sha256(self) -> str:
        return hashlib.sha256(
            ACCEPTANCE_SPEC_DOMAIN + _utf8_canonical(self.to_dict())
        ).hexdigest()

    def verify_payload(self, delivered_bytes: bytes) -> bool:
        """Deterministically verify ``delivered_bytes`` against all predicates; raise on failure."""
        if not isinstance(delivered_bytes, (bytes, bytearray)):
            raise ProtocolError("ACCEPTANCE_PREDICATE_FAILED: payload must be bytes")
        raw_b = bytes(delivered_bytes)
        size = len(raw_b)
        if size < self.min_bytes or size > self.max_bytes:
            raise ProtocolError(
                f"ACCEPTANCE_PREDICATE_FAILED: size {size} outside [{self.min_bytes}, {self.max_bytes}]"
            )
        if self.expected_sha256 and hashlib.sha256(raw_b).hexdigest() != self.expected_sha256:
            raise ProtocolError("ACCEPTANCE_PREDICATE_FAILED: payload SHA-256 mismatch")

        if self.expected_format in ("utf8_text", "json_object"):
            try:
                text = bytes(delivered_bytes).decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ProtocolError("ACCEPTANCE_PREDICATE_FAILED: invalid UTF-8 text") from exc
            if not text.strip():
                raise ProtocolError("ACCEPTANCE_PREDICATE_FAILED: blank text delivery")
            for req_sub in self.required_substrings:
                if req_sub not in text:
                    raise ProtocolError(
                        f"ACCEPTANCE_PREDICATE_FAILED: missing required token '{req_sub}'"
                    )
            for bad_sub in self.forbidden_substrings:
                if bad_sub in text:
                    raise ProtocolError(
                        f"ACCEPTANCE_PREDICATE_FAILED: contains forbidden token '{bad_sub}'"
                    )

            if self.expected_format == "json_object":
                obj = load_strict_json(bytes(delivered_bytes), max_bytes=self.max_bytes)
                if not isinstance(obj, dict):
                    raise ProtocolError("ACCEPTANCE_PREDICATE_FAILED: JSON root must be an object")
                missing = [k for k in self.required_json_keys if k not in obj]
                if missing:
                    raise ProtocolError(
                        f"ACCEPTANCE_PREDICATE_FAILED: missing required JSON keys {missing}"
                    )
                for field_name, expected_t in self.json_field_types.items():
                    if field_name in obj:
                        val = obj[field_name]
                        if expected_t in ("integer", "number") and isinstance(val, bool):
                            raise ProtocolError(
                                f"ACCEPTANCE_PREDICATE_FAILED: boolean is not {expected_t} for '{field_name}'"
                            )
                        if not isinstance(val, _JSON_TYPES[expected_t]):
                            raise ProtocolError(
                                f"ACCEPTANCE_PREDICATE_FAILED: field '{field_name}' is not {expected_t}"
                            )
        return True
