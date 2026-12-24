"""Three-tier Progressive Capability Disclosure for NeuralClear agents.

Eliminates upfront schema bloat in multi-capability agent networks:
- Tier 0 (Summary Card, < 400 bytes): agent_id, endpoint, domains, versions, catalog_etag
- Tier 1 (Domain / Natural-Language Match): compact capability summaries without heavy JSON Schemas
- Tier 2 (On-Demand Capability Detail + ETag/304 Cache + Ed25519 Schema Signature): exact
  input/output JSON Schemas and deterministic constraints fetched only when invoked.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import threading
from typing import Mapping, Sequence
import urllib.error
import urllib.parse
import urllib.request

from .core import ProtocolError
from .crypto_accel import sign as ed25519_sign, verify as ed25519_verify
from .handoff import PROFILE
from .handoff_resumable import PeerKeyPair
from .handoff_transport import (
    DEFAULT_CAPABILITIES,
    DEFAULT_MODALITIES,
    DISCOVERY_PATH,
    HANDOFF_BASE_PATH,
    SUPPORTED_VERSIONS,
    TransportLimits,
    _check_endpoint_url,
    _check_id,
    _check_media_type,
    build_agent_descriptor,
    load_strict_json,
)

CAPABILITY_LIST_PATH = "/.well-known/neuralclear/capabilities"
CAPABILITY_SCHEMA_DOMAIN = b"NeuralClear/capability-schema/v1\n"
_TOKEN_RE = re.compile(r"[a-z0-9_\u4e00-\u9fff]+")


def _canonical_utf8_json(value: object) -> bytes:
    """Deterministic UTF-8 JSON serialization (sorted keys, compact separators, Unicode preserved)."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _tokenize_query(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


@dataclass(frozen=True)
class CapabilitySpec:
    """Single capability entry supporting Tier 1 summary and Tier 2 full schema disclosure."""

    capability_id: str
    domain: str
    summary: str
    input_schema: Mapping[str, object]
    output_schema: Mapping[str, object] = field(default_factory=lambda: {"type": "object"})
    modalities: tuple[str, ...] = ("text/plain", "application/json")
    constraints: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _check_id(self.capability_id, "capability_id")
        _check_id(self.domain, "domain")
        if not isinstance(self.summary, str) or not self.summary.strip() or len(self.summary) > 240:
            raise ProtocolError("capability summary must be 1..240 non-blank characters")
        if not isinstance(self.input_schema, Mapping) or not isinstance(self.output_schema, Mapping):
            raise ProtocolError("input_schema and output_schema must be JSON objects")
        if not self.modalities:
            raise ProtocolError("capability modalities must be non-empty")
        for mod in self.modalities:
            _check_media_type(mod)
        # Ensure JSON serializability up front
        _canonical_utf8_json(dict(self.input_schema))
        _canonical_utf8_json(dict(self.output_schema))
        _canonical_utf8_json(dict(self.constraints))

    def unsigned_detail_payload(self) -> dict[str, object]:
        return {
            "capability_id": self.capability_id,
            "constraints": deepcopy(dict(self.constraints)),
            "domain": self.domain,
            "input_schema": deepcopy(dict(self.input_schema)),
            "modalities": list(self.modalities),
            "output_schema": deepcopy(dict(self.output_schema)),
            "summary": self.summary.strip(),
        }

    @property
    def schema_sha256(self) -> str:
        raw = CAPABILITY_SCHEMA_DOMAIN + _canonical_utf8_json(self.unsigned_detail_payload())
        return hashlib.sha256(raw).hexdigest()

    @property
    def etag(self) -> str:
        return f'"cap-{self.schema_sha256[:24]}"'

    def tier1_entry(self) -> dict[str, object]:
        return {
            "capability_id": self.capability_id,
            "domain": self.domain,
            "etag": self.etag,
            "modalities": list(self.modalities),
            "summary": self.summary.strip(),
        }

    def tier2_entry(self, *, signer: PeerKeyPair | None = None) -> dict[str, object]:
        body = self.unsigned_detail_payload()
        digest = self.schema_sha256
        out: dict[str, object] = {
            **body,
            "etag": self.etag,
            "schema_sha256": digest,
        }
        if signer is not None:
            sig = ed25519_sign(
                signer.seed, CAPABILITY_SCHEMA_DOMAIN + _canonical_utf8_json(body)
            ).hex()
            out["signature"] = {
                "algorithm": "Ed25519",
                "key_id": signer.key_id,
                "peer": signer.peer_id,
                "value": sig,
            }
        return out


def verify_capability_detail(
    detail: Mapping[str, object],
    *,
    trusted_public_key: bytes | None = None,
) -> bool:
    """Verify Tier 2 schema_sha256 and optional Ed25519 capability signature."""
    required = {
        "capability_id",
        "constraints",
        "domain",
        "etag",
        "input_schema",
        "modalities",
        "output_schema",
        "schema_sha256",
        "summary",
    }
    if not required.issubset(set(detail.keys())):
        raise ProtocolError("missing required Tier 2 capability fields")
    unsigned = {
        "capability_id": detail["capability_id"],
        "constraints": detail["constraints"],
        "domain": detail["domain"],
        "input_schema": detail["input_schema"],
        "modalities": detail["modalities"],
        "output_schema": detail["output_schema"],
        "summary": detail["summary"],
    }
    expected_sha = hashlib.sha256(
        CAPABILITY_SCHEMA_DOMAIN + _canonical_utf8_json(unsigned)
    ).hexdigest()
    if detail["schema_sha256"] != expected_sha:
        raise ProtocolError("capability schema_sha256 mismatch")
    if detail["etag"] != f'"cap-{expected_sha[:24]}"':
        raise ProtocolError("capability etag mismatch")

    if trusted_public_key is not None:
        sig_block = detail.get("signature")
        if not isinstance(sig_block, Mapping) or sig_block.get("algorithm") != "Ed25519":
            raise ProtocolError("missing Ed25519 signature on capability detail")
        sig_hex = str(sig_block.get("value", ""))
        try:
            sig_bytes = bytes.fromhex(sig_hex)
        except ValueError as exc:
            raise ProtocolError("invalid hex in capability signature") from exc
        ok = ed25519_verify(
            trusted_public_key,
            CAPABILITY_SCHEMA_DOMAIN + _canonical_utf8_json(unsigned),
            sig_bytes,
        )
        if not ok:
            raise ProtocolError("invalid Ed25519 signature on capability detail")
    return True


class ProgressiveCatalog:
    """In-memory catalog serving Tier 0, Tier 1, and Tier 2 capability disclosures."""

    def __init__(
        self,
        agent_id: str,
        endpoint: str,
        *,
        specs: Sequence[CapabilitySpec] = (),
        supported_versions: Sequence[str] = SUPPORTED_VERSIONS,
        auth_schemes: Sequence[str] = ("ed25519-request-v1",),
        signer: PeerKeyPair | None = None,
    ):
        self.agent_id = _check_id(agent_id, "agent_id")
        self.endpoint = _check_endpoint_url(endpoint)
        self.supported_versions = tuple(str(v) for v in supported_versions)
        self.auth_schemes = tuple(_check_id(s, "auth_scheme") for s in auth_schemes)
        if signer is not None and signer.peer_id != self.agent_id:
            raise ProtocolError("catalog signer peer_id must equal agent_id")
        self.signer = signer
        self._lock = threading.RLock()
        self._specs: dict[str, CapabilitySpec] = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec: CapabilitySpec) -> None:
        with self._lock:
            self._specs[spec.capability_id] = spec

    @property
    def catalog_etag(self) -> str:
        with self._lock:
            digests = [f"{cid}:{self._specs[cid].schema_sha256}" for cid in sorted(self._specs)]
        cat_hash = hashlib.sha256("\n".join(digests).encode("ascii")).hexdigest()
        return f'"cat-{cat_hash[:24]}"'

    def domains(self) -> list[str]:
        with self._lock:
            return sorted({s.domain for s in self._specs.values()})

    def tier0_summary(self) -> dict[str, object]:
        """Ultra-compact summary card (< 400 bytes typical) avoiding upfront schema bloat."""
        with self._lock:
            count = len(self._specs)
            doms = sorted({s.domain for s in self._specs.values()})
        return {
            "agent_id": self.agent_id,
            "auth": list(self.auth_schemes),
            "capability_count": count,
            "catalog_etag": self.catalog_etag,
            "domains": doms,
            "endpoint": self.endpoint,
            "experimental": True,
            "profile": PROFILE,
            "public_identity_verified": False,
            "versions": list(self.supported_versions),
        }

    def tier1_search(
        self,
        *,
        domain: str | None = None,
        query: str | None = None,
        limit: int = 20,
    ) -> dict[str, object]:
        """Return lightweight capability summaries matching domain and/or natural-language query."""
        if type(limit) is not int or not (1 <= limit <= 100):
            raise ProtocolError("limit must be an integer between 1 and 100")
        dom_filter = domain.strip() if isinstance(domain, str) and domain.strip() else None
        q_tokens = _tokenize_query(query) if isinstance(query, str) and query.strip() else []

        scored: list[tuple[int, str, CapabilitySpec]] = []
        with self._lock:
            specs = list(self._specs.values())

        for spec in specs:
            if dom_filter is not None and spec.domain != dom_filter:
                continue
            if not q_tokens:
                scored.append((1, spec.capability_id, spec))
                continue
            haystack = f"{spec.capability_id} {spec.domain} {spec.summary}".lower()
            hits = sum(1 for tok in q_tokens if tok in haystack)
            if hits > 0:
                scored.append((hits, spec.capability_id, spec))

        scored.sort(key=lambda row: (-row[0], row[1]))
        items = [row[2].tier1_entry() for row in scored[:limit]]
        return {
            "agent_id": self.agent_id,
            "catalog_etag": self.catalog_etag,
            "items": items,
            "total_matched": len(scored),
        }

    def tier2_detail(
        self,
        capability_id: str,
        *,
        if_none_match: str | None = None,
    ) -> tuple[int, dict[str, object] | None, str]:
        """Return (status_code, detail_or_none, etag) supporting HTTP 304 Not Modified."""
        _check_id(capability_id, "capability_id")
        with self._lock:
            spec = self._specs.get(capability_id)
        if spec is None:
            raise ProtocolError(f"unknown capability '{capability_id}'")
        etag = spec.etag
        if if_none_match is not None and if_none_match.strip() == etag:
            return 304, None, etag
        return 200, spec.tier2_entry(signer=self.signer), etag


class ProgressiveDiscoveryHTTPServer:
    """Zero-dependency HTTP server exposing Tier 0, Tier 1, and Tier 2 progressive discovery."""

    def __init__(
        self,
        catalog: ProgressiveCatalog,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        limits: TransportLimits | None = None,
    ):
        self.catalog = catalog
        self.limits = (limits or TransportLimits()).validate()
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            disable_nagle_algorithm = True
            timeout = 10.0

            def do_GET(self) -> None:
                outer._handle_get(self)

            def log_message(self, fmt: str, *args: object) -> None:
                return None

        self._httpd = ThreadingHTTPServer((host, port), _Handler)
        self._httpd.daemon_threads = True
        bound_host, bound_port = self._httpd.server_address[:2]
        disp = "127.0.0.1" if bound_host in ("0.0.0.0", "") else bound_host
        self.base_url = f"http://{disp}:{bound_port}"
        self.catalog.endpoint = f"{self.base_url}{HANDOFF_BASE_PATH}"
        self._thread: threading.Thread | None = None

    def start(self) -> "ProgressiveDiscoveryHTTPServer":
        if self._thread is None:
            self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
            self._thread.start()
        return self

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def __enter__(self) -> "ProgressiveDiscoveryHTTPServer":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _send_json(
        self,
        handler: BaseHTTPRequestHandler,
        status: int,
        payload: Mapping[str, object] | None,
        *,
        etag: str | None = None,
    ) -> None:
        raw = b"" if payload is None else _canonical_utf8_json(payload)
        handler.send_response(status)
        if etag is not None:
            handler.send_header("ETag", etag)
        if payload is not None:
            handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        if raw:
            handler.wfile.write(raw)

    def _handle_get(self, handler: BaseHTTPRequestHandler) -> None:
        parsed = urllib.parse.urlsplit(handler.path)
        params = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
        if_none_match = handler.headers.get("If-None-Match")
        try:
            if parsed.path == DISCOVERY_PATH:
                view = params.get("view", ["full"])[0]
                cat_etag = self.catalog.catalog_etag
                if if_none_match and if_none_match.strip() == cat_etag:
                    self._send_json(handler, 304, None, etag=cat_etag)
                    return
                if view == "summary":
                    self._send_json(handler, 200, self.catalog.tier0_summary(), etag=cat_etag)
                    return
                desc = build_agent_descriptor(
                    self.catalog.agent_id,
                    self.catalog.endpoint,
                    supported_versions=self.catalog.supported_versions,
                    capabilities=DEFAULT_CAPABILITIES,
                    modalities=DEFAULT_MODALITIES,
                    auth_schemes=self.catalog.auth_schemes,
                    limits=self.limits,
                )
                self._send_json(handler, 200, desc, etag=cat_etag)
                return

            if parsed.path == CAPABILITY_LIST_PATH:
                domain = params.get("domain", [None])[0]
                query = params.get("q", [None])[0]
                limit_str = params.get("limit", ["20"])[0]
                if not limit_str.isdigit():
                    raise ProtocolError("limit must be a positive integer")
                res = self.catalog.tier1_search(
                    domain=domain, query=query, limit=int(limit_str)
                )
                self._send_json(handler, 200, res, etag=self.catalog.catalog_etag)
                return

            prefix = f"{CAPABILITY_LIST_PATH}/"
            if parsed.path.startswith(prefix):
                cap_id = urllib.parse.unquote(parsed.path[len(prefix) :])
                status, detail, etag = self.catalog.tier2_detail(
                    cap_id, if_none_match=if_none_match
                )
                self._send_json(handler, status, detail, etag=etag)
                return

            self._send_json(
                handler, 404, {"error": {"code": "NOT_FOUND", "detail": "unknown discovery route"}}
            )
        except ProtocolError as exc:
            code = "NOT_FOUND" if "unknown capability" in str(exc) else "INVALID_REQUEST"
            status = 404 if code == "NOT_FOUND" else 400
            self._send_json(handler, status, {"error": {"code": code, "detail": str(exc)}})


class ProgressiveDiscoveryClient:
    """Client for Tier 0 / Tier 1 / Tier 2 progressive discovery with local ETag schema cache."""

    def __init__(
        self,
        base_url: str,
        *,
        trusted_public_key: bytes | None = None,
        timeout: float = 10.0,
        allow_loopback: bool = True,
        allow_private: bool = True,
    ):
        from .network_guard import build_ssrf_safe_opener

        self.base_url = _check_endpoint_url(base_url)
        self.trusted_public_key = trusted_public_key
        self.timeout = timeout
        self._opener = build_ssrf_safe_opener(
            allow_loopback=allow_loopback, allow_private=allow_private
        )
        self._schema_cache: dict[str, tuple[str, dict[str, object]]] = {}
        self.wire_bytes_received = 0
        self.http_requests_made = 0
        self.cache_hits_304 = 0

    def _get_json(
        self, path_and_query: str, *, if_none_match: str | None = None
    ) -> tuple[int, dict[str, object] | None, str | None]:
        url = f"{self.base_url}{path_and_query}"
        headers = {"Accept": "application/json"}
        if if_none_match is not None:
            headers["If-None-Match"] = if_none_match
        req = urllib.request.Request(url, headers=headers, method="GET")
        self.http_requests_made += 1
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read(262_144)
                self.wire_bytes_received += len(raw)
                etag = resp.headers.get("ETag")
                doc = load_strict_json(raw, max_bytes=262_144)
                if not isinstance(doc, dict):
                    raise ProtocolError("discovery response must be JSON object")
                return resp.status, doc, etag
        except urllib.error.HTTPError as err:
            if err.code == 304:
                self.cache_hits_304 += 1
                return 304, None, err.headers.get("ETag")
            body = err.read()
            self.wire_bytes_received += len(body)
            raise ProtocolError(f"discovery HTTP {err.code}: {body.decode('utf-8', 'replace')}") from err

    def fetch_tier0_summary(self) -> dict[str, object]:
        _, data, _ = self._get_json(f"{DISCOVERY_PATH}?view=summary")
        assert data is not None
        return data

    def search_tier1(
        self, *, domain: str | None = None, query: str | None = None, limit: int = 20
    ) -> dict[str, object]:
        q: dict[str, str] = {"limit": str(limit)}
        if domain:
            q["domain"] = domain
        if query:
            q["q"] = query
        _, data, _ = self._get_json(f"{CAPABILITY_LIST_PATH}?{urllib.parse.urlencode(q)}")
        assert data is not None
        return data

    def fetch_tier2_schema(self, capability_id: str) -> dict[str, object]:
        _check_id(capability_id, "capability_id")
        cached = self._schema_cache.get(capability_id)
        etag_in = cached[0] if cached is not None else None
        status, data, etag_out = self._get_json(
            f"{CAPABILITY_LIST_PATH}/{urllib.parse.quote(capability_id)}",
            if_none_match=etag_in,
        )
        if status == 304 and cached is not None:
            return deepcopy(cached[1])
        if data is None:
            raise ProtocolError("unexpected empty Tier 2 response")
        verify_capability_detail(data, trusted_public_key=self.trusted_public_key)
        self._schema_cache[capability_id] = (str(etag_out or data["etag"]), data)
        return deepcopy(data)
