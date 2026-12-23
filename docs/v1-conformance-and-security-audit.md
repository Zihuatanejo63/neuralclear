# NeuralClear V1.0 Candidate Conformance & Security Review

- Updated: 2026-12-22
- Branch: `codex-local-rounds-2026-10-22`
- Status: **V1.0 Reference Candidate (`1.0-rc1`)** — In-repo Python + JavaScript implementations complete and verified; external unrelated-team sign-off and licensed financial custody remain separate operational gates.

---

## 1. Milestone Completion Matrix (V0.5 → V1.0)

| Milestone | Module(s) | Core Capabilities Verified | Automated Test Suite |
| --- | --- | --- | --- |
| **V0.5 Bilateral Handoff** | `neuralclear/handoff.py`, `examples/agent_handoff.py` | 8-field UTF-8 JSONL turn state machine (`handoff`, `question`, `answer`, `deliver`, `revise`, `accept`, `cancel`), local pipe isolation | `tests/test_handoff.py` |
| **V0.6 Network Transport** | `neuralclear/handoff_transport.py`, `examples/agent_handoff_http.py` | Stdlib HTTP server/client, agent descriptor (`/.well-known/neuralclear/handoff.json`), `406` no-downgrade negotiation, code-enforced `ContextPolicy`, URL-free SHA-256 `ArtifactRef` | `tests/test_handoff_transport.py`, `tests/test_handoff_conformance.py` |
| **V0.7 Resumable Work** | `neuralclear/handoff_resumable.py` | Ed25519 HTTP request signing (`NeuralClear/handoff-auth/v1`), `fsync`ed hash-chained session/context snapshot journal, dual-process restart resumption, stale-version guard, `202` async turn polling | `tests/test_handoff_v07.py` |
| **V0.8 Multi-Hop Delegation** | `neuralclear/handoff_delegation.py` | Ed25519 delegation chain (`NeuralClear/delegation/v1`) with monotonic `max_depth`, `deadline`, `cost_limit`, and `allowed_context_keys` attenuation; lock-free concurrent fan-out isolating slow/failing peers; A2A Agent Card round-trip | `tests/test_handoff_v08.py` |
| **V0.9 Commercial Binding** | `neuralclear/handoff_commerce.py` | Optional 1-to-1 signed binding (`NeuralClear/commerce-bind/v1`) between `Handoff` sessions and `StrictEscrowLedger` + `SignedMandate`; Ed25519 delivery byte verification (`NeuralClear/result/v1`); normal & disputed settlement verified via `neuralclear.verify` | `tests/test_handoff_v09.py` |
| **V1.0 Cross-Language & Recovery** | `sdk_js/neuralclear_v1.mjs` | Zero-dependency Node.js/ES reference server, client, and cryptographic verifier; bi-directional Python↔Node `1.0` collaboration; fault-injected dropped-message recovery (`X-NeuralClear-Retry: idempotent`); identical cross-language error matrix | `tests/test_handoff_v10.py` |
| **V1.1 Pure Substrate Acceleration** | `progressive_discovery.py`, `adapters/mcp.py`, `shared_context.py`, `persistent_session.py` | L1–L5 modular subpackages; 3-Tier `ETag`/`304` progressive capability disclosure; real MCP JSON-RPC 2.0 stdio bridge; fan-out `SharedContextVault` (`nc-grant:v1`); HTTP/1.1 Keep-Alive SSE + netted escrow | `tests/test_substrate_v11.py` |
| **V1.2 Foundation Hardening** | `crypto_accel.py`, `network_guard.py`, `identity.py`, `taint_and_effects.py`, `narrow_waist.py`, `acceptance_predicates.py` | OpenSSL Ed25519 + 8-point torsion defense (Py+JS); `auth/v2` `Timestamp+Nonce` anti-replay; SSRF/redirect guard; `did:nc:ed25519` key rotation; durable vault revocations; taint + 2-phase side-effect Saga; `NCBF-v1` binary wire parity; mid-flight `steer`; `AcceptanceSpec` | `tests/test_foundation_v12.py` |

---

## 2. Cryptographic Domain Separation Table

Every signed or hashed object uses an explicit ASCII domain prefix terminated by LF (`0x0A`) over canonical encodings so signatures and digests cannot be replayed across protocol layers:

| Domain Prefix | Layer | Purpose |
| --- | --- | --- |
| `NeuralClear/meter/v1\n` | Escrow Metering | Hash-chained resource meter entries |
| `NeuralClear/receipt/v1\n` | Escrow Clearing | HMAC-SHA256 / Ed25519 settlement & refund receipts |
| `NeuralClear/result/v1\n` | Delivery Proof | Ed25519 provider signature over canonical result/artifact digest |
| `NeuralClear/mandate/v1\n` | Spending Authority | Owner-signed bounded spending mandate |
| `NeuralClear/decision/v1\n` | Dispute Quorum | Arbitrator `k-of-n` Ed25519 evidence-bound resolution |
| `NeuralClear/journal/v1\n` | Escrow Persistence | Single-writer ledger mutation log |
| `NeuralClear/handoff-auth/v1\n` | Handoff Identity (V0.7) | Ed25519 HTTP request signature binding method, path, peer, key_id, version, and `SHA256(body)` |
| `NeuralClear/handoff-auth/v2\n` | Handoff Anti-Replay (V1.2+) | Ed25519 HTTP request signature adding `timestamp` + single-use `nonce` |
| `NeuralClear/context-snapshot/v1\n` | Context State (V0.7+) | Versioned merged context snapshot digest |
| `NeuralClear/handoff-session-log/v1\n` | Session Recovery (V0.7+) | Hash-chained append-only collaboration journal |
| `NeuralClear/delegation/v1\n` | Multi-Hop Delegation (V0.8+) | Ed25519 attenuated delegation chain |
| `NeuralClear/commerce-bind/v1\n` | Commerce Bridge (V0.9+) | 1-to-1 binding of `(transaction_id, session_id, mandate_id)` |
| `NeuralClear/capability-schema/v1\n` | Discovery (V1.1+) | Ed25519 provider signature over Tier 2 capability JSON Schema |
| `NeuralClear/context-grant/v1\n` | Shared Context (V1.1+) | Peer-bound, expiring, revocable `nc-grant:v1` vault capability |
| `NeuralClear/context-delta/v1\n` | Shared Context (V1.1+) | Peer-signed optimistic-locked context delta proposal |
| `NeuralClear/shared-context-journal/v1\n` | Vault Persistence (V1.2+) | Hash-chained durable `SharedContextVault` mutation & revocation log |
| `NeuralClear/key-rotation/v1\n` | Decentralized Identity (V1.2+) | Dual-signed (old + new key) hash-chained `did:nc:ed25519` rotation |
| `NeuralClear/key-revoke/v1\n` | Decentralized Identity (V1.2+) | Terminal identity retirement tombstone |
| `NeuralClear/taint-promotion/v1\n` | Prompt-Injection Guard (V1.2+) | Owner Ed25519 promotion receipt moving inspected peer data across trust rails |
| `NeuralClear/effect-plan/v1\n` | Side-Effect Phase 1 (V1.2+) | Executor dry-run plan binding `parameters_sha256` and `idempotency_key` |
| `NeuralClear/effect-commit/v1\n` | Side-Effect Phase 2 (V1.2+) | Approver Ed25519 commit token authorizing exact `plan_sha256` |
| `NeuralClear/effect-journal/v1\n` | Side-Effect Idempotency (V1.2+) | Crash-durable hash-chained exact-once execution log |
| `NeuralClear/causal-envelope/v1\n` | Narrow-Waist Wire (V1.2+) | Wire-independent semantic digest identical across `JSON-UTF8` and `NCBF-v1` |

---

## 3. Version Negotiation & Compatible Error Matrix

Both the Python (`HTTPHandoffServer`) and JavaScript (`NodeHandoffServer`) implementations enforce identical fail-closed HTTP statuses and machine-readable `error.code` values:

| Condition | HTTP Status | Deterministic `error.code` | Behavior |
| --- | --- | --- | --- |
| Missing/invalid Bearer, Ed25519 signature, clock skew, or replayed `auth/v2` nonce | `401` | `UNAUTHORIZED` | Rejects before session lookup (`REPLAY_DETECTED` / `TIMESTAMP_SKEW_EXCEEDED` in detail; never poisons cache before sig verify) |
| Authenticated peer != bound initiator/role | `403` | `FORBIDDEN_PEER` | Prevents cross-peer session hijacking |
| Ungranted or revoked context/artifact | `403` | `UNAUTHORIZED_CONTEXT` / `GRANT_REVOKED` | Blocks unauthorized disclosure in code (survives crashes via vault journal) |
| Unsupported profile or version (`0.5`, `2.0`, etc.) | `406` | `UNSUPPORTED_VERSION` | Declines closed; **never** silently downgrades |
| Unsupported capability or modality | `406` | `UNSUPPORTED_CAPABILITY` | Declines closed |
| Reused session ID | `409` | `SESSION_CONFLICT` | Prevents session replay |
| Unflagged replay or out-of-order `seq` | `409` | `REPLAY_OR_SEQUENCE_ERROR` | Rejects without advancing state or calling model |
| Mismatched `X-NeuralClear-If-Context-Version` | `409` | `STALE_CONTEXT_VERSION` | Prevents decisions on stale context |
| Frame submitted after `accept`/`cancel`/timeout | `409` | `SESSION_CLOSED` | Enforces terminal finality |
| Session past `session_ttl_seconds` | `410` | `SESSION_EXPIRED` | Closes session and revokes artifacts |
| Missing `Content-Length` / chunked transfer | `411` | `LENGTH_REQUIRED` | Prevents unbounded stream buffering |
| Body exceeds `max_frame_bytes` / `max_artifact_bytes` | `413` | `PAYLOAD_TOO_LARGE` | Rejects before reading oversized payload |
| Sliding-window quota exceeded | `429` | `RATE_LIMITED` | Returns `Retry-After` |
| Responder exceeds `turn_timeout_seconds` | `504` | `TURN_TIMEOUT` | Closes session and revokes artifacts |

---

## 4. Security Review & Residual Boundaries

1. **No Implicit Authority, Indirect Prompt Injection Taint, Zero-TOCTOU SSRF & Keep-Alive Smuggling Defense**:
   - Peer outputs enter as `TaintedValue(trust_class="peer_untrusted_data")` and are blocked by `InstructionRailGuard` from entering privileged instruction rails or `effectful` parameters without an Ed25519 owner promotion receipt or two-phase `EffectCommitToken` (coordinated with per-key singleflight locks and fault-isolated `SagaCoordinator` rollback).
   - Outbound HTTP transports (`network_guard.py`) resolve DNS once inside `connect()` and dial the validated IP literal directly (eliminating `TTL=0` DNS Rebinding TOCTOU), unwrap IPv4-mapped IPv6 (`::ffff:...`), block cloud metadata (`169.254.0.0/16`), HTTP `3xx` redirects, and cross-origin `descriptor.endpoint` bait-and-switch redirects.
   - HTTP servers reject `Transfer-Encoding: chunked` (`411` + `Connection: close`) and oversized `Content-Length` (`413`) pre-authentication; JSON parsers enforce RFC 7493 I-JSON (`<= 2^53-1`, no lone UTF-16 surrogates, depth `<= 64`, no `"."`/`".."` IDs) across Python and Node.js; `MCPStdioClient` strips host secrets and eliminates 64 KB `stderr` / C `BufferedReader` close deadlocks.
2. **Public Identity vs. Self-Certifying Key Continuity & Loop-Free Delegation**:
   - Agent descriptors keep `public_identity_verified: false`, while `did:nc:ed25519` enforces dual-signed key rotations blocking historical key reuse cycles (`KEY_REUSE_FORBIDDEN`) and prefix rollbacks (`min_expected_seq`), and `verify_delegation_chain` blocks circular peer boomerang loops (`DELEGATION_LOOP_DETECTED`).
3. **Constant-Time OpenSSL Acceleration + Strict Torsion Pre-Checks**:
   - `neuralclear/crypto_accel.py` uses constant-time OpenSSL (`cryptography`) when installed (with zero-dependency pure-Python fallback) and explicitly rejects all 8 low-order Edwards25519 torsion points and non-canonical scalars identically in Python and Node.js (`sdk_js/neuralclear_v1.mjs`).
   - Internal credits and Stripe test-mode adapters remain clearing-semantics engines, **not** regulated custody, money transmission, or legal arbitration.
4. **External Gate Before Removing `experimental` Flag**:
   - Although Python and zero-dependency JavaScript implementations pass all 183 automated tests, 287 subtests, and binary/JSON conformance vectors inside this repository (`tests/test_foundation_v12.py`, `tests/test_unexpected_angles_v13.py`), lifting `experimental: true` in a public release requires conformance validation by at least one **unrelated external team** from `SPEC.md` alone plus an independent third-party security audit.
