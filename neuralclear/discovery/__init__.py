"""L1-L2 Discovery layer: descriptors, peer scoring, and 3-tier Progressive Disclosure."""

from ..core import AgentInfo, AgentRegistry, Capability
from ..handoff_delegation import select_peers
from ..handoff_transport import (
    DISCOVERY_PATH,
    build_agent_descriptor,
    negotiate_profile,
    validate_agent_descriptor,
)
from ..progressive_discovery import (
    CAPABILITY_LIST_PATH,
    CapabilitySpec,
    ProgressiveCatalog,
    ProgressiveDiscoveryClient,
    ProgressiveDiscoveryHTTPServer,
    verify_capability_detail,
)

__all__ = [
    "AgentInfo",
    "AgentRegistry",
    "CAPABILITY_LIST_PATH",
    "Capability",
    "CapabilitySpec",
    "DISCOVERY_PATH",
    "ProgressiveCatalog",
    "ProgressiveDiscoveryClient",
    "ProgressiveDiscoveryHTTPServer",
    "build_agent_descriptor",
    "negotiate_profile",
    "select_peers",
    "validate_agent_descriptor",
    "verify_capability_detail",
]
