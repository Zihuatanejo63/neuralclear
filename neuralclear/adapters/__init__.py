"""Ecosystem protocol adapters (A2A Agent Cards, MCP JSON-RPC 2.0, payment rails)."""

from ..handoff_delegation import from_a2a_agent_card, to_a2a_agent_card
from .mcp import (
    MCPCapabilityBridge,
    MCPResourceSpec,
    MCPStdioClient,
    MCPStdioServer,
    MCPToolSpec,
)

__all__ = [
    "MCPCapabilityBridge",
    "MCPResourceSpec",
    "MCPStdioClient",
    "MCPStdioServer",
    "MCPToolSpec",
    "from_a2a_agent_card",
    "to_a2a_agent_card",
]
