# NeuralClear Architecture: Pure Inter-Agent Protocol & Substrate

An agent should be able to discover, delegate to, share bounded context with,
and optionally settle value with a peer without installing its software,
copying a full chat transcript, or belonging to the same vendor ecosystem.
Natural language and multimodal artifacts carry intent; deterministic code
enforces boundaries, permissions, state transitions, and cryptographic evidence.

NeuralClear is strictly an **underlying inter-agent protocol and clearing
substrate** (analogous to TCP/IP + HTTP + TLS). Human-facing entry points,
personal assistants, CLI agents, and enterprise orchestrators remain external
caller runtimes outside this repository; see [VISION.md](VISION.md).

## Five-Layer Modular Architecture

Each layer can be adopted independently without pulling in higher layers:

| Layer | Subpackage & Core Modules | Responsibilities & Wire Boundaries |
| --- | --- | --- |
| **L1 Connectivity & Adapters** | `neuralclear/protocol`, `neuralclear/adapters` (`handoff_transport.py`, `adapters/mcp.py`, `sdk_js/neuralclear_v1.mjs`) | Stdio pipes, Ed25519-authenticated HTTP (`0.6`, `0.7`, `1.0`), HTTP/1.1 Keep-Alive sockets, `406` no-downgrade negotiation, A2A Agent Card mapping, and real MCP JSON-RPC 2.0 stdio bridging |
| **L2 Context & Progressive Schema** | `neuralclear/discovery`, `neuralclear/protocol` (`progressive_discovery.py`, `shared_context.py`) | 3-Tier Progressive Capability Disclosure (`Tier 0` summary, `Tier 1` domain search, `Tier 2` ETag/304 signed schemas), URL-free SHA-256 `ArtifactRef`, and fan-out `SharedContextVault` delta sync |
| **L3 Collaboration** | `neuralclear/collaboration` (`handoff.py`, `handoff_resumable.py`, `handoff_delegation.py`, `persistent_session.py`) | 7-kind bilateral turn state machine, crash-safe `ResumableSessionStore`, dropped-message recovery, lock-free multi-peer fan-out, and persistent Keep-Alive + SSE (`Last-Event-ID`) `AgentSession` channels |
| **L4 Trust & Authority** | `neuralclear/trust` (`ed25519.py`, `mandates.py`, `merkle.py`, `verify.py`) | Domain-separated Ed25519 signatures, peer-bound revocable `ContextGrant` (`nc-grant:v1`), monotonically attenuated `DelegationGrant` chains, `SpendingMandate`, Merkle proofs, and offline verifiers |
| **L5 Commerce (Optional)** | `neuralclear/commerce` (`core.py`, `escrow.py`, `strict_escrow.py`, `handoff_commerce.py`, `clearing.py`, `stripe_channel.py`) | Zero-sum credits, opt-in `StrictEscrowLedger`, hash-chained multi-task session netting, `k-of-n` evidence-bound dispute resolution, and external processor ports |

Existing flat imports (`neuralclear.core`, `neuralclear.sdk`, `neuralclear.handoff`,
etc.) and legacy `server/app.py` routes remain 100% preserved. All core and
handoff modules in `neuralclear/` use only the Python standard library, and
`sdk_js/neuralclear_v1.mjs` uses only built-in Node.js modules (`node:crypto`,
`node:http`, `node:fs`).

## Trust Model & Acceleration Invariants

- **Key possession vs. public PKI**: Ed25519 request signatures authenticate a
  configured peer key, while `public_identity_verified: false` prevents
  conflating an HTTP/HTTPS URL with real-world operator endorsement.
- **Progressive disclosure & MCP isolation**: `ProgressiveCatalog` keeps
  initial discovery under ~400 bytes and caches Tier 2 schemas with `ETag` /
  `304 Not Modified`. `MCPCapabilityBridge` exposes only explicitly allowlisted
  MCP tools and verifies `DelegationGrant` argument bounds before invoking
  `tools/call`.
- **Fan-out shared context without full-project copies**: `SharedContextVault`
  requires both caller Ed25519 request authentication and an unrevoked,
  unexpired `ContextGrant` (`NeuralClear/context-grant/v1`), projecting only
  authorized keys/artifacts changed after `since_revision`.
- **Persistent sessions & explicit settlement gate**: Free sessions run across
  multiple tasks with zero ledger. Paid persistent sessions append verified
  Ed25519 task deliveries (`NeuralClear/result/v1`) onto a single hash chain
  and settle net once at session close; conversational `"accept"` never
  releases escrow automatically.

See [docs/v1-conformance-and-security-audit.md](docs/v1-conformance-and-security-audit.md)
and [docs/benchmark-four-way-substrate.md](docs/benchmark-four-way-substrate.md).
