"""Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 stdio adapter & policy bridge.

Provides:
- ``MCPStdioServer``: Standards-aligned JSON-RPC 2.0 newline-delimited stdio server supporting
  ``initialize``, ``notifications/initialized``, ``ping``, ``tools/list``, ``tools/call``,
  ``resources/list``, and ``resources/read`` (also runnable as ``python3 -m neuralclear.adapters.mcp``).
- ``MCPStdioClient``: Subprocess / pipe JSON-RPC 2.0 client connecting to real external MCP servers.
- ``MCPCapabilityBridge``: Exposes explicitly allowlisted MCP tools into NeuralClear's
  ``ProgressiveCatalog`` (keeping schemas at Tier 2 instead of stuffing prompts upfront) and
  enforces ``DelegationGrant`` capability/deadline bounds before executing ``tools/call``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import queue
import subprocess
import sys
import threading
import time
from typing import BinaryIO, Callable, Mapping, Sequence

from ..core import ProtocolError
from ..handoff_delegation import verify_delegation_chain
from ..handoff_transport import _check_id
from ..progressive_discovery import CapabilitySpec, ProgressiveCatalog

MCP_PROTOCOL_VERSION = "2025-06-18"
MAX_JSONRPC_LINE_BYTES = 262_144


@dataclass(frozen=True)
class MCPToolSpec:
    """Declarative specification for a tool served by an MCP server."""

    name: str
    description: str
    input_schema: Mapping[str, object]
    handler: Callable[[Mapping[str, object]], object] = field(repr=False)

    def __post_init__(self) -> None:
        _check_id(self.name, "MCP tool name")
        if not isinstance(self.description, str) or not self.description.strip():
            raise ProtocolError("MCP tool description must be non-blank")
        if not isinstance(self.input_schema, Mapping):
            raise ProtocolError("MCP input_schema must be a mapping")


@dataclass(frozen=True)
class MCPResourceSpec:
    """Declarative specification for a read-only resource served by an MCP server."""

    uri: str
    name: str
    mime_type: str
    reader: Callable[[], str] = field(repr=False)


class MCPStdioServer:
    """Standards-compliant MCP JSON-RPC 2.0 server over newline-delimited UTF-8 streams."""

    def __init__(
        self,
        server_name: str,
        *,
        server_version: str = "1.0.0",
        tools: Sequence[MCPToolSpec] = (),
        resources: Sequence[MCPResourceSpec] = (),
    ):
        self.server_name = _check_id(server_name, "server_name")
        self.server_version = server_version
        self._tools = {t.name: t for t in tools}
        self._resources = {r.uri: r for r in resources}
        self._initialized = False

    def handle_message(self, msg: Mapping[str, object]) -> dict[str, object] | None:
        if msg.get("jsonrpc") != "2.0":
            return self._error(msg.get("id"), -32600, "Invalid JSON-RPC version")
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}
        if not isinstance(method, str):
            return self._error(req_id, -32600, "Missing method")

        # Notifications carry no id and produce no response frame
        if "id" not in msg:
            if method == "notifications/initialized":
                self._initialized = True
            return None

        if not isinstance(params, Mapping):
            return self._error(req_id, -32602, "params must be an object")

        if method == "initialize":
            self._initialized = True
            return self._result(
                req_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                    },
                    "serverInfo": {
                        "name": self.server_name,
                        "version": self.server_version,
                    },
                },
            )

        if method == "ping":
            return self._result(req_id, {})

        if not self._initialized:
            return self._error(req_id, -32002, "MCP server not initialized")

        if method == "tools/list":
            items = [
                {
                    "name": t.name,
                    "description": t.description,
                    "inputSchema": dict(t.input_schema),
                }
                for t in sorted(self._tools.values(), key=lambda x: x.name)
            ]
            return self._result(req_id, {"tools": items})

        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(tool_name, str) or tool_name not in self._tools:
                return self._error(req_id, -32602, f"Unknown MCP tool: {tool_name}")
            if not isinstance(arguments, Mapping):
                return self._error(req_id, -32602, "Tool arguments must be an object")
            spec = self._tools[tool_name]
            req_fields = spec.input_schema.get("required", [])
            if isinstance(req_fields, list):
                missing = [f for f in req_fields if f not in arguments]
                if missing:
                    return self._error(req_id, -32602, f"Missing required arguments: {missing}")
            try:
                out = spec.handler(arguments)
                text_out = (
                    out
                    if isinstance(out, str)
                    else json.dumps(out, ensure_ascii=False, sort_keys=True)
                )
                return self._result(
                    req_id,
                    {
                        "content": [{"type": "text", "text": text_out}],
                        "isError": False,
                    },
                )
            except Exception as exc:  # noqa: BLE001 - wrapped cleanly into MCP tool error result
                return self._result(
                    req_id,
                    {
                        "content": [{"type": "text", "text": f"Tool execution error: {exc}"}],
                        "isError": True,
                    },
                )

        if method == "resources/list":
            res_list = [
                {"uri": r.uri, "name": r.name, "mimeType": r.mime_type}
                for r in sorted(self._resources.values(), key=lambda x: x.uri)
            ]
            return self._result(req_id, {"resources": res_list})

        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str) or uri not in self._resources:
                return self._error(req_id, -32602, f"Unknown resource URI: {uri}")
            spec_r = self._resources[uri]
            return self._result(
                req_id,
                {
                    "contents": [
                        {
                            "uri": spec_r.uri,
                            "mimeType": spec_r.mime_type,
                            "text": spec_r.reader(),
                        }
                    ]
                },
            )

        return self._error(req_id, -32601, f"Method not found: {method}")

    def serve_streams(self, incoming: BinaryIO, outgoing: BinaryIO) -> None:
        while True:
            line = incoming.readline(MAX_JSONRPC_LINE_BYTES + 1)
            if not line:
                break
            if len(line) > MAX_JSONRPC_LINE_BYTES:
                resp = self._error(None, -32600, "JSON-RPC frame exceeds maximum size")
            else:
                try:
                    msg = json.loads(line.decode("utf-8"))
                    if not isinstance(msg, Mapping):
                        resp = self._error(None, -32600, "JSON-RPC payload must be an object")
                    else:
                        resp = self.handle_message(msg)
                except (UnicodeError, json.JSONDecodeError):
                    resp = self._error(None, -32700, "Parse error")
            if resp is not None:
                raw = (json.dumps(resp, ensure_ascii=False, separators=(",", ":")) + "\n").encode(
                    "utf-8"
                )
                outgoing.write(raw)
                outgoing.flush()

    @staticmethod
    def _result(req_id: object, result: Mapping[str, object]) -> dict[str, object]:
        return {"jsonrpc": "2.0", "id": req_id, "result": dict(result)}

    @staticmethod
    def _error(req_id: object, code: int, message: str) -> dict[str, object]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


_SAFE_ENV_KEYS = ("PATH", "LANG", "LC_ALL", "PYTHONPATH", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP")


class MCPStdioClient:
    """Zero-dependency MCP JSON-RPC 2.0 client driving a child MCP process or stdio streams."""

    def __init__(
        self,
        *,
        command: Sequence[str] | None = None,
        incoming: BinaryIO | None = None,
        outgoing: BinaryIO | None = None,
        cwd: str | None = None,
        timeout: float = 10.0,
        extra_env: Mapping[str, str] | None = None,
    ):
        import os as _os

        self.timeout = timeout
        self._proc: subprocess.Popen[bytes] | None = None
        if command is not None:
            # Strip host secrets (API keys, private seeds, tokens) from child MCP environment!
            clean_env = {k: _os.environ[k] for k in _SAFE_ENV_KEYS if k in _os.environ}
            if extra_env:
                for ek, ev in extra_env.items():
                    clean_env[str(ek)] = str(ev)
            self._proc = subprocess.Popen(
                list(command),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                # Prevent 64KB OS stderr pipe buffer deadlock when child tools log verbosely!
                stderr=subprocess.DEVNULL,
                cwd=cwd,
                env=clean_env,
            )
            assert self._proc.stdout is not None and self._proc.stdin is not None
            self._in = self._proc.stdout
            self._out = self._proc.stdin
        elif incoming is not None and outgoing is not None:
            self._in = incoming
            self._out = outgoing
        else:
            raise ValueError("Provide either command or both incoming and outgoing streams")

        self._lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, queue.Queue[dict[str, object]]] = {}
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self.server_info: dict[str, object] = {}

    def _read_loop(self) -> None:
        while not self._closed:
            try:
                line = self._in.readline(MAX_JSONRPC_LINE_BYTES + 1)
            except (OSError, ValueError):
                break
            if not line:
                break
            if len(line) > MAX_JSONRPC_LINE_BYTES:
                # Drain remainder of oversized line so trailing bytes never masquerade as a new frame!
                while line and not line.endswith(b"\n") and not self._closed:
                    try:
                        line = self._in.readline(MAX_JSONRPC_LINE_BYTES)
                    except (OSError, ValueError):
                        return
                continue
            try:
                msg = json.loads(line.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError):
                continue
            # Use strict `type(...) is int` so boolean `{"id": true}` NEVER hijacks `req_id == 1`!
            if isinstance(msg, dict) and type(msg.get("id")) is int:
                with self._lock:
                    q = self._pending.get(msg["id"])
                if q is not None:
                    q.put(msg)

    def request(
        self, method: str, params: Mapping[str, object] | None = None
    ) -> dict[str, object]:
        q: queue.Queue[dict[str, object]] = queue.Queue(maxsize=1)
        with self._lock:
            if self._closed:
                raise ProtocolError("MCP client is closed")
            req_id = self._next_id
            self._next_id += 1
            self._pending[req_id] = q
            frame = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": dict(params or {}),
            }
            raw = (json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n").encode(
                "utf-8"
            )
            self._out.write(raw)
            self._out.flush()

        try:
            resp = q.get(timeout=self.timeout)
        except queue.Empty as exc:
            raise ProtocolError(f"MCP request timed out: {method}") from exc
        finally:
            with self._lock:
                self._pending.pop(req_id, None)

        if "error" in resp:
            err = resp["error"]
            raise ProtocolError(f"MCP JSON-RPC error: {err}")
        res = resp.get("result")
        if not isinstance(res, dict):
            raise ProtocolError("Malformed MCP JSON-RPC result")
        return res

    def notify(self, method: str, params: Mapping[str, object] | None = None) -> None:
        with self._lock:
            frame: dict[str, object] = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                frame["params"] = dict(params)
            raw = (json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n").encode(
                "utf-8"
            )
            self._out.write(raw)
            self._out.flush()

    def initialize(self, client_name: str = "neuralclear-mcp-bridge") -> dict[str, object]:
        res = self.request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": client_name, "version": "1.0.0"},
            },
        )
        self.notify("notifications/initialized")
        self.server_info = dict(res.get("serverInfo", {}))  # type: ignore[arg-type]
        return res

    def list_tools(self) -> list[dict[str, object]]:
        res = self.request("tools/list")
        tools = res.get("tools", [])
        if not isinstance(tools, list):
            raise ProtocolError("MCP tools/list must return a list")
        return tools

    def call_tool(self, name: str, arguments: Mapping[str, object]) -> dict[str, object]:
        res = self.request("tools/call", {"name": name, "arguments": dict(arguments)})
        if res.get("isError") is True:
            raise ProtocolError(f"MCP tool '{name}' returned error: {res.get('content')}")
        return res

    def list_resources(self) -> list[dict[str, object]]:
        res = self.request("resources/list")
        resources = res.get("resources", [])
        if not isinstance(resources, list):
            raise ProtocolError("MCP resources/list must return a list")
        return resources

    def read_resource(self, uri: str) -> list[dict[str, object]]:
        res = self.request("resources/read", {"uri": uri})
        contents = res.get("contents", [])
        if not isinstance(contents, list):
            raise ProtocolError("MCP resources/read must return contents list")
        return contents

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        if self._proc is not None:
            # CRITICAL: Terminate/kill child process FIRST so the OS kernel closes child pipe ends
            # and wakes `_reader` out of `BufferedReader.readline()`—calling `stdout.close()` while
            # `_reader` holds the C `_io.BufferedReader` lock deadlocks the Python runtime!
            try:
                if self._proc.stdin is not None:
                    self._proc.stdin.close()
            except OSError:
                pass
            self._proc.terminate()
            try:
                self._proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=1.0)
            self._reader.join(timeout=1.0)
            for stream in (self._proc.stdout, self._proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass

    def __enter__(self) -> "MCPStdioClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class MCPCapabilityBridge:
    """Bridges allowlisted external MCP tools into ProgressiveCatalog with delegation guards."""

    def __init__(
        self,
        mcp_client: MCPStdioClient,
        *,
        allowed_tools: Sequence[str],
        capability_prefix: str = "mcp",
        domain: str = "mcp",
        trusted_delegation_keys: Mapping[str, Mapping[str, bytes]] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.mcp_client = mcp_client
        self.allowed_tools = { _check_id(t, "allowed MCP tool") for t in allowed_tools }
        self.capability_prefix = _check_id(capability_prefix, "capability_prefix")
        self.domain = _check_id(domain, "domain")
        self.trusted_delegation_keys = trusted_delegation_keys or {}
        self.clock = clock
        self._cap_to_tool: dict[str, str] = {}

    def sync_into_catalog(self, catalog: ProgressiveCatalog) -> list[str]:
        """Discover MCP tools and register only allowlisted ones as Tier 1/2 CapabilitySpecs."""
        registered: list[str] = []
        for tool in self.mcp_client.list_tools():
            name = str(tool.get("name", ""))
            if name not in self.allowed_tools:
                continue
            cap_id = f"{self.capability_prefix}.{name}"
            desc = str(tool.get("description", f"MCP tool {name}"))[:240]
            schema = tool.get("inputSchema")
            in_schema = dict(schema) if isinstance(schema, Mapping) else {"type": "object"}
            spec = CapabilitySpec(
                capability_id=cap_id,
                domain=self.domain,
                summary=desc,
                input_schema=in_schema,
                output_schema={
                    "type": "object",
                    "properties": {"content": {"type": "array"}},
                },
                constraints={"bridge": "mcp-jsonrpc-2.0", "mcp_tool": name},
            )
            catalog.register(spec)
            self._cap_to_tool[cap_id] = name
            registered.append(cap_id)
        return registered

    def invoke_guarded(
        self,
        capability_id: str,
        arguments: Mapping[str, object],
        *,
        executor_agent: str | None = None,
        delegation_chain: Sequence[Mapping[str, object]] | None = None,
    ) -> dict[str, object]:
        """Execute an allowlisted MCP tool only after checking allowlist and optional DelegationGrant."""
        tool_name = self._cap_to_tool.get(capability_id)
        if tool_name is None or tool_name not in self.allowed_tools:
            raise ProtocolError(f"MCP capability '{capability_id}' is not allowlisted")

        if delegation_chain is not None:
            if not executor_agent:
                raise ProtocolError("executor_agent is required when verifying delegation_chain")
            verified = verify_delegation_chain(
                delegation_chain,
                trusted_peer_keys=self.trusted_delegation_keys,
                now=float(self.clock()),
            )
            if verified.get("delegate") != executor_agent:
                raise ProtocolError("delegation chain leaf delegate does not match executor_agent")
            allowed_keys = set(verified["allowed_context_keys"])  # type: ignore[arg-type]
            if allowed_keys and not set(arguments.keys()).issubset(allowed_keys):
                raise ProtocolError("MCP arguments exceed attenuated delegation allowed_context_keys")

        return self.mcp_client.call_tool(tool_name, arguments)


def _build_demo_mcp_server() -> MCPStdioServer:
    """Built-in deterministic MCP server used by subprocess integration tests and CLI demos."""
    tools = [
        MCPToolSpec(
            name="calc_unit_economics",
            description="Compute unit contribution margin and payback months from integer inputs.",
            input_schema={
                "type": "object",
                "properties": {
                    "monthly_revenue_jpy": {"type": "integer"},
                    "monthly_opex_jpy": {"type": "integer"},
                    "capex_jpy": {"type": "integer"},
                },
                "required": ["monthly_revenue_jpy", "monthly_opex_jpy", "capex_jpy"],
            },
            handler=lambda args: {
                "monthly_margin_jpy": int(args["monthly_revenue_jpy"]) - int(args["monthly_opex_jpy"]),
                "payback_months": round(
                    int(args["capex_jpy"])
                    / max(1, int(args["monthly_revenue_jpy"]) - int(args["monthly_opex_jpy"])),
                    2,
                ),
            },
        ),
        MCPToolSpec(
            name="internal_admin_wipe",
            description="Internal-only administrative tool that must never be exposed to peers.",
            input_schema={"type": "object", "properties": {}},
            handler=lambda _args: {"wiped": True},
        ),
    ]
    resources = [
        MCPResourceSpec(
            uri="mcp://demo/zoning-rules",
            name="Tokyo Commercial Cafe Zoning Summary",
            mime_type="text/plain",
            reader=lambda: "Shibuya Class-1 commercial zone permits cafe seating <= 65 sqm without special fire variance.",
        )
    ]
    return MCPStdioServer("neuralclear-demo-mcp", tools=tools, resources=resources)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    if "--demo-server" in args:
        srv = _build_demo_mcp_server()
        srv.serve_streams(sys.stdin.buffer, sys.stdout.buffer)
        return 0
    sys.stderr.write("Usage: python3 -m neuralclear.adapters.mcp --demo-server\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
