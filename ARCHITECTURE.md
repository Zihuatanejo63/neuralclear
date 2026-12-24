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
| **L1 Connectivity & Narrow Waist** | `neuralclear/protocol`, `neuralclear/adapters` (`handoff_transport.py`, `narrow_waist.py`, `network_guard.py`, `adapters/mcp.py`, `sdk_js/neuralclear_v1.mjs`) | Abstract `CausalEnvelope` with dual `JSON-UTF8` and zero-Base64 binary `NCBF-v1` wire bindings, `auth/v2` `Timestamp+Nonce` HTTP/1.1 Keep-Alive, SSRF/redirect defense, A2A Agent Cards, and real MCP JSON-RPC 2.0 stdio bridging |
| **L2 Context & Progressive Schema** | `neuralclear/discovery`, `neuralclear/protocol` (`progressive_discovery.py`, `shared_context.py`) | 3-Tier Progressive Capability Disclosure (`Tier 0` summary, `Tier 1` domain search, `Tier 2` ETag/304 signed schemas), URL-free SHA-256 `ArtifactRef`, and crash-durable fan-out `SharedContextVault` delta sync |
| **L3 Collaboration** | `neuralclear/collaboration` (`handoff.py`, `handoff_resumable.py`, `handoff_delegation.py`, `persistent_session.py`, `taint_and_effects.py`) | Bilateral turn state machine, `ResumableSessionStore`, persistent Keep-Alive + SSE (`Last-Event-ID`) `AgentSession` channels with full-duplex mid-flight `steer`, and `SagaCoordinator` reverse compensation |
| **L4 Trust & Authority** | `neuralclear/trust` (`crypto_accel.py`, `identity.py`, `taint_and_effects.py`, `mandates.py`, `merkle.py`, `verify.py`) | OpenSSL-accelerated Ed25519 with 8-point torsion rejection, `did:nc:ed25519` dual-signed key rotation, `ReplayWindowGuard`, `TaintedValue` / `InstructionRailGuard`, two-phase `EffectCommitToken`, `nc-grant:v1`, and `DelegationGrant` chains |
| **L5 Commerce (Optional)** | `neuralclear/commerce` (`core.py`, `escrow.py`, `strict_escrow.py`, `handoff_commerce.py`, `acceptance_predicates.py`, `clearing.py`, `stripe_channel.py`) | Zero-sum credits, `AcceptanceSpec` pre-metering delivery validation, opt-in `StrictEscrowLedger`, hash-chained multi-task session netting, `k-of-n` dispute resolution, and external processor ports |

Existing flat imports (`neuralclear.core`, `neuralclear.sdk`, `neuralclear.handoff`,
etc.) and legacy `server/app.py` routes remain 100% preserved. Core modules run
with zero third-party packages (automatically using constant-time OpenSSL via
`cryptography` when available and falling back to pure-Python `ed25519.py`), and
`sdk_js/neuralclear_v1.mjs` uses only built-in Node.js modules (`node:crypto`,
`node:http`, `node:fs`).

## Trust Model & Timeless Foundation Invariants

- **Narrow-waist semantics vs. wire representation**: `CausalEnvelope` computes a
  single canonical `semantic_digest` (`NeuralClear/causal-envelope/v1`) whether
  encoded as human-readable `JSON-UTF8` or zero-Base64 binary `NCBF-v1` frames
  for tensors, 3D meshes, audio, or future world-model states.
- **Self-certifying identity, anti-replay & SSRF defense**: `did:nc:ed25519`
  supports dual-signed key rotation without central registries while keeping
  `public_identity_verified: false`. `auth/v2` verifies clock skew and Ed25519
  signatures *before* inserting nonces into `ReplayWindowGuard`, and
  `network_guard` blocks IPv4-mapped IPv6, cloud metadata (`169.254/16`), and
  HTTP `3xx` redirects.
- **Crash-durable shared context, taint isolation & two-phase effects**:
  `SharedContextVault` persists hash-chained mutations and `revoked_grants`
  across restarts. Peer outputs enter as `peer_untrusted_data` (`TaintedValue`),
  and external `effectful` actions require `EffectPlanProposal` +
  `EffectCommitToken` + crash-durable idempotency + `SagaCoordinator` rollback.
- **Mid-flight steering, `AcceptanceSpec` & netted settlement**: Active tasks
  accept concurrent non-destructive `steer` adjustments over persistent SSE
  channels; deterministic `AcceptanceSpec` predicates block signed-garbage
  deliveries before escrow metering, and conversational `"accept"` never
  releases funds automatically.

See [docs/v1-conformance-and-security-audit.md](docs/v1-conformance-and-security-audit.md)
and [docs/benchmark-four-way-substrate.md](docs/benchmark-four-way-substrate.md).
