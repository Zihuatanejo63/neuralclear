# NeuralClear roadmap

Milestones are engineering acceptance gates for the **underlying inter-agent
protocol and clearing substrate** ([VISION.md](VISION.md)), not promises of
licensed financial custody or end-user operating systems. Every non-commercial
interaction works without a ledger.

## Existing foundation (0.1–0.4 workstreams — preserved)

Python SDK, HTTP sandbox (`server/app.py`), registry, SQLite, CLI, dashboard,
credits, signed mandates, `neuralclear-escrow-v1` fixtures, Stripe test-mode
channel adapter, and independent offline verifier (`neuralclear.verify`).

## 0.5 / Bilateral handoff (completed)

- Stdlib `neuralclear/handoff.py` turn state machine and two-process pipe demo
  (`examples/agent_handoff.py`, `tests/test_handoff.py`).

## 0.6 / Interoperable network transport (completed)

- `PipeHandoffTransport` and opt-in stdlib HTTP server/client
  (`neuralclear/handoff_transport.py`, `examples/agent_handoff_http.py`).
- Discoverable agent descriptor (`/.well-known/neuralclear/handoff.json`) with
  `public_identity_verified: false`, `406` no-downgrade version negotiation,
  code-enforced `ContextPolicy`, and SHA-256 `ArtifactRef` transfers
  (`tests/test_handoff_transport.py`, `tests/fixtures/handoff_v06.json`).

## 0.7 / Resumable work (completed)

- Domain-separated Ed25519 HTTP request authentication (`NeuralClear/handoff-auth/v1`),
  hash-chained `fsync`ed `ResumableSessionStore`, versioned `ContextSnapshot`
  deltas, dual-process restart resumption without duplicate model execution,
  stale-version rejection (`409 STALE_CONTEXT_VERSION`), and `202` async turn
  polling (`neuralclear/handoff_resumable.py`, `tests/test_handoff_v07.py`).

## 0.8 / Delegation across operators (completed)

- Ed25519 attenuated delegation chains (`NeuralClear/delegation/v1`) bounding
  `max_depth`, `deadline`, `cost_limit`, and `allowed_context_keys`, peer
  selection by declared constraints/evidence, A2A Agent Card round-trip
  mapping, and lock-free concurrent fan-out isolating slow/failing peers
  (`neuralclear/handoff_delegation.py`, `tests/test_handoff_v08.py`).

## 0.9 / Optional commercial binding (completed)

- 1-to-1 signed session-to-escrow binding (`NeuralClear/commerce-bind/v1`)
  connecting `Handoff` with `SignedMandate` and `StrictEscrowLedger`, Ed25519
  provider delivery byte verification (`NeuralClear/result/v1`), normal and
  `k-of-n` disputed settlement verified via `neuralclear.verify`, while keeping
  free collaboration ledger-free and chat `"accept"` non-monetary
  (`neuralclear/handoff_commerce.py`, `tests/test_handoff_v09.py`).

## 1.0 / Multi-language reference candidate (`1.0-rc1` — completed in repo)

- Zero-dependency JavaScript/Node.js reference server, client, and escrow
  verifier (`sdk_js/neuralclear_v1.mjs`) interoperating bi-directionally with
  Python over version `1.0`, recovering from fault-injected dropped HTTP
  responses without duplicate model execution, proving an identical 8-case
  error matrix, and verifying all frozen `escrow_v1.json` vectors
  (`tests/test_handoff_v10.py`, [audit report](docs/v1-conformance-and-security-audit.md)).

## 1.1 / Pure Inter-Agent Substrate Acceleration & Benchmarks (completed in repo)

- **L1–L5 Layered Subpackage Facade**: Clean `neuralclear.{protocol,discovery,collaboration,trust,commerce,adapters}`
  boundaries preserving 100% legacy top-level imports.
- **3-Tier Progressive Capability Disclosure & Real MCP Bridge**
  (`neuralclear/progressive_discovery.py`, `neuralclear/adapters/mcp.py`):
  Compact `< 400 B` Tier 0 summaries, Tier 1 natural-language domain matching,
  Tier 2 `ETag`/`304` cached Ed25519-signed schemas, and a real subprocess MCP
  JSON-RPC 2.0 stdio client/server adapter guarded by allowlists and
  `DelegationGrant` chains.
- **Fan-Out Shared Context Graph (`Context → B / C / D`)**
  (`neuralclear/shared_context.py`, `sdk_js/neuralclear_v1.mjs`):
  Content-addressed `SharedContextVault` with peer-bound, short-lived,
  revocable `ContextGrant` tokens (`nc-grant:v1`), `since_revision` delta
  pulls, optimistic-locked peer delta proposals, and Python↔Node.js interop.
- **Persistent Keep-Alive SSE Sessions & Multi-Task Netted Clearing**
  (`neuralclear/persistent_session.py`): Single-handshake HTTP/1.1 Keep-Alive
  channels, `text/event-stream` progress streaming with `Last-Event-ID` replay,
  and hash-chained N-task metering settled net once at session close.
- **Four-Way Empirical Benchmark** (`benchmarks/run_four_way_benchmark.py`,
  [benchmark report](docs/benchmark-four-way-substrate.md)): Reproducible
  loopback HTTP comparison across UI polling, stateless full-schema API, plain
  bilateral A2A, and NeuralClear substrate (`tests/test_substrate_v11.py`).

## 1.2 / Timeless Foundation Hardening & Narrow-Waist Wire Bindings (completed in repo)

- **OpenSSL Ed25519 Acceleration + 8-Point Torsion Defense**
  (`neuralclear/crypto_accel.py`, `sdk_js/neuralclear_v1.mjs`): Constant-time
  OpenSSL Ed25519 (with automatic pure-Python fallback) enforcing strict RFC
  8032 canonical scalars and rejecting all 8 Edwards25519 low-order torsion
  points identically across Python and Node.js (**8.56×** 4-way benchmark
  speedup: `1,234 ms` → `144 ms`).
- **HTTP `auth/v2` Anti-Replay, Public SSRF Guard & `did:nc` Key Continuity**
  (`neuralclear/handoff_resumable.py`, `neuralclear/network_guard.py`,
  `neuralclear/identity.py`): Post-signature `ReplayWindowGuard` (`Timestamp + Nonce`),
  IPv4-mapped IPv6 / cloud metadata (`169.254/16`) / HTTP `3xx` redirect
  blocking, and decentralized `did:nc:ed25519` dual-signed key rotation chains.
- **Crash-Durable Vault, Taint Isolation & Two-Phase Side-Effect Saga**
  (`neuralclear/shared_context.py`, `neuralclear/taint_and_effects.py`):
  Hash-chained `fsync`ed `SharedContextVault` journal preserving `revoked_grants`
  across restarts; `TaintedValue` + `InstructionRailGuard` indirect
  prompt-injection isolation; and `EffectPlan` → `EffectCommitToken` →
  crash-durable `IdempotentEffectCoordinator` + `SagaCoordinator` rollback.
- **Narrow-Waist `NCBF-v1` Binary Wire, Mid-Flight `steer` & `AcceptanceSpec`**
  (`neuralclear/narrow_waist.py`, `neuralclear/persistent_session.py`,
  `neuralclear/acceptance_predicates.py`, `tests/test_foundation_v12.py`):
  Transport-independent `CausalEnvelope` across `JSON-UTF8` and zero-Base64
  `NCBF-v1` binary frames (verified bit-for-bit across Python and Node.js),
  concurrent mid-flight `steer` over persistent SSE sessions, and deterministic
  `AcceptanceSpec` predicates blocking signed-garbage deliveries before escrow
  metering.

## 1.3 / Unexpected-Angle & Cross-Layer Deep Hardening (completed in repo)

- **RFC 7493 I-JSON Cross-Language Parity & Dot-Segment Traversal Guard**:
  Blocks unpaired UTF-16 surrogates, `NUL` characters, `> 2^53-1` integer
  rounding splits, `> 64` nesting depth bombs, and `"."` / `".."` identifiers
  identically across Python and Node.js.
- **Zero-TOCTOU Pinned-IP Socket Dialer & Same-Origin Descriptor Guard**:
  Defeats `TTL=0` DNS Rebinding inside `HTTPConnection.connect()` and blocks
  cross-origin `/.well-known/` endpoint bait-and-switch credential exfiltration.
- **Keep-Alive Request Smuggling, Pre-Auth OOM & MCP Pipe/Secret Hardening**:
  Closes HTTP/1.1 sockets immediately on `Transfer-Encoding: chunked` (`411`) or
  oversized `Content-Length` (`413`) pre-authentication; strips host secrets,
  eliminates 64 KB `stderr` pipe deadlocks and C `BufferedReader` close hangs,
  and blocks JSON-RPC `id: true` boolean spoofing in `MCPStdioClient`.
- **Fault-Isolated Saga, Singleflight Concurrency & Anti-Cycle Authority**:
  Continues rolling back earlier Saga steps even when an intermediate undo fails;
  isolates concurrent `IdempotentEffectCoordinator` keys via singleflight locks;
  and blocks `did:nc` historical key cycles (`k0 -> k1 -> k0`), rotation prefix
  rollbacks (`min_expected_seq`), and multi-hop delegation boomerang loops
  (`DELEGATION_LOOP_DETECTED`, `tests/test_unexpected_angles_v13.py`).

## External governance gates before removing `experimental: true`

1. Conformance validation by an unrelated external team from `SPEC.md` alone.
2. External third-party cryptographic/security review and HSM key management for
   high-value production internet deployments.
3. Licensed custody/compliance partners for any real-money settlement rail.
