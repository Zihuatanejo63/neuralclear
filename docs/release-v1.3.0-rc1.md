# Release Notes & Draft PR Template: NeuralClear `v1.3.0-rc1`

> **Status**: Experimental Reference Candidate (`experimental: true` retained until independent external-team blind conformance from `SPEC.md` alone).
> **Branch**: `codex-local-rounds-2026-10-22` (isolated from `main`; legacy routes, website assets, and `docs/p0-live-stripe-*` evidence files untouched).

---

## Draft PR Title

`feat(protocol): NeuralClear V0.6–V1.3 pure inter-agent substrate, cross-language SDK & hardening`

## Draft PR Summary (for `main ← codex-local-rounds-2026-10-22`)

NeuralClear is strictly an **open underlying inter-agent protocol and clearing-semantics substrate**—never a consumer AI operating system, browser, or licensed financial custodian. This series adds 9 incremental milestones (`0001`–`0009`) layered around the existing `neuralclear/handoff.py` state machine and `StrictEscrowLedger`:

### Milestones Included

- **V0.6–V0.7 (Transport, Auth & Resumption)**: `/.well-known/neuralclear/handoff.json` discovery (`public_identity_verified: false`), `406` no-downgrade version negotiation, Ed25519 HTTP request auth, crash-safe `fsync`ed `ResumableSessionStore`, and `202` async polling.
- **V0.8–V0.9 (Delegation, A2A & Optional Commerce)**: Attenuated multi-hop `DelegationGrant` chains, lock-free peer isolation, bidirectional A2A Agent Card mapping, and opt-in 1-to-1 signed `Handoff ↔ StrictEscrowLedger` binding (free tasks never touch a ledger; `"accept"` never releases funds).
- **V1.0–V1.1 (Node.js Interop & Pure Substrate Acceleration)**: Zero-dependency Node.js SDK (`sdk_js/neuralclear_v1.mjs`), L1–L5 modular subpackages (`protocol`, `discovery`, `collaboration`, `trust`, `commerce`, `adapters`), 3-Tier Progressive Capability Disclosure (`ETag`/`304`), real MCP JSON-RPC 2.0 stdio tool bridge, fan-out `SharedContextVault` (`nc-grant:v1`), Keep-Alive SSE sessions + multi-task netted clearing, and reproducible 4-way benchmark.
- **V1.2–V1.3 (Foundation & Unexpected-Angle Hardening)**:
  - OpenSSL-accelerated Ed25519 (`crypto_accel.py`, pure-Python fallback) + strict RFC 8032 **8-point low-order torsion rejection** across Python & Node.js (**8.56×** benchmark speedup).
  - HTTP `auth/v2` (`Timestamp + Nonce`) post-signature anti-replay (`ReplayWindowGuard` / `NodeReplayGuard`).
  - Zero-TOCTOU pinned-IP DNS-rebinding dialer (`PinnedSafeHTTPConnection` / `HTTPSConnection`), metadata/redirect SSRF defense, and same-origin `descriptor.endpoint` binding.
  - Self-certifying `did:nc:ed25519` dual-signed key rotation chains blocking historical key reuse cycles and prefix rollbacks.
  - Crash-durable `SharedContextVault` journal (`revoked_grants` survive restarts), indirect prompt-injection `TaintedValue` / `InstructionRailGuard` isolation, and two-phase `EffectPlan → EffectCommitToken` + per-key singleflight + fault-isolated `SagaCoordinator`.
  - Narrow-waist `CausalEnvelope` across `JSON-UTF8` and zero-Base64 binary `NCBF-v1` frames (RFC 7493 I-JSON parity rejecting lone UTF-16 surrogates, `> 2^53-1` integer splits, depth `> 64`, and `.`/`..` IDs).
  - Full-duplex mid-flight `steer` over persistent SSE channels, `AcceptanceSpec` pre-metering predicates, HTTP/1.1 Keep-Alive smuggling/OOM guards, MCP subprocess env/pipe/C-mutex deadlock hardening, and delegation boomerang-loop detection (`DELEGATION_LOOP_DETECTED`).

### Key Empirical Measurements (`benchmarks/run_four_way_benchmark.py --tasks-per-specialist 3`)

- **94.35% fewer wire bytes** vs. stateless full-schema API (`71,365 B` vs. `1,263,663 B`).
- **52.44% fewer wire bytes** vs. plain bilateral A2A (`71,365 B` vs. `150,048 B`).
- **99.55% fewer schema prompt bytes** (`3,740 B` vs. `822,213 B`).
- **0 private field leaks** (vs. 18 in stateless API / 6 in plain A2A) and **3 persistent TCP sockets** across 9 specialist tasks.
- **`~144–146 ms` localhost wall time** across 39 `auth/v2` authenticated requests and 3 netted settlements (down from `1,234 ms` pure-Python).

### Verification & CI Matrix

- **Python + Node.js Conformance**: `183` tests (`0` failures; `32` optional FastAPI sandbox skips without `.[http]`), `23` Node.js handoff conformance vectors, `10` Node.js escrow vectors.
- **GitHub Actions (`.github/workflows/ci.yml`)**: Dual CI jobs covering (1) zero-dependency pure-stdlib Python + Node.js vectors, and (2) OpenSSL `cryptography` + FastAPI HTTP sandbox + 4-way benchmark.

### Review Checklist Before Merging to `main`

- [ ] Confirm `index.html`, favicons, `site.webmanifest`, `server/app.py`, `neuralclear/handoff.py`, and `docs/p0-live-stripe-*` show **zero diff** in *Files changed*.
- [ ] Confirm both CI jobs (`zero-dep-substrate` and `openssl-and-http`) are green.
- [ ] Keep `experimental: true` until external independent conformance sign-off and (for real-money deployments) licensed custody integration.
