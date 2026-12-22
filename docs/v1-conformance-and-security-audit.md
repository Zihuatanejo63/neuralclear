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
| `NeuralClear/handoff-auth/v1\n` | Handoff Identity (V0.7+) | Ed25519 HTTP request signature binding method, path, peer, key_id, version, and `SHA256(body)` |
| `NeuralClear/context-snapshot/v1\n` | Context State (V0.7+) | Versioned merged context snapshot digest |
| `NeuralClear/handoff-session-log/v1\n` | Session Recovery (V0.7+) | Hash-chained append-only collaboration journal |
| `NeuralClear/delegation/v1\n` | Multi-Hop Delegation (V0.8+) | Ed25519 attenuated delegation chain |
| `NeuralClear/commerce-bind/v1\n` | Commerce Bridge (V0.9+) | 1-to-1 binding of `(transaction_id, session_id, mandate_id)` |

---

## 3. Version Negotiation & Compatible Error Matrix

Both the Python (`HTTPHandoffServer`) and JavaScript (`NodeHandoffServer`) implementations enforce identical fail-closed HTTP statuses and machine-readable `error.code` values:

| Condition | HTTP Status | Deterministic `error.code` | Behavior |
| --- | --- | --- | --- |
| Missing/invalid Bearer or Ed25519 signature | `401` | `UNAUTHORIZED` | Rejects before session lookup |
| Authenticated peer != bound initiator/role | `403` | `FORBIDDEN_PEER` | Prevents cross-peer session hijacking |
| Ungranted or revoked context/artifact | `403` | `UNAUTHORIZED_CONTEXT` | Blocks unauthorized disclosure in code |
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

1. **No Implicit Authority from Natural Language or URLs**:
   - Peer messages, prompt-injection strings, and untrusted URLs in `text` or `context` never grant context access, trigger outbound HTTP fetches (SSRF mitigated by `nc-artifact:v1:` digest-only syntax), execute tools, or settle funds.
   - Handoff `"accept"` never releases escrow; `CommercialHandoffCoordinator.settle_explicitly` requires an explicit caller call after verifying the provider's Ed25519 signature over exact delivered bytes.
2. **Public Identity vs. Key Possession**:
   - Agent descriptors keep `public_identity_verified: false`. Ed25519 request signatures prove possession of a configured private key, not real-world corporate identity or CA endorsement.
3. **Reference Cryptography & Custody Disclaimers**:
   - Pure-Python `neuralclear/ed25519.py` uses Python big integers and is not constant-time against local side channels; production deployments handling high-value keys should bind constant-time HSM/OpenSSL signers (as `sdk_js/neuralclear_v1.mjs` does via OpenSSL-backed `node:crypto`).
   - Internal credits and Stripe test-mode adapters are clearing-semantics engines, **not** regulated custody, money transmission, or legal arbitration.
4. **External Gate Before Removing `experimental` Flag**:
   - Although Python and zero-dependency JavaScript implementations pass all offline vectors and live fault-injected interoperability tests inside this repository, lifting `experimental: true` in a public 1.0 release requires conformance validation by at least one **unrelated external team** from `SPEC.md` alone plus an independent third-party security audit.
