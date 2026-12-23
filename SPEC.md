# NeuralClear Protocol Specification

Status: prototype draft.

## 0. Scope

NeuralClear lets agents exchange work without sharing a runtime. The
handoff profile below is independent of the commercial roles in sections
1-14 and the escrow profile in Appendix A. Implementing one does not imply
support for the others. No message in a handoff authorizes a purchase.

### Handoff v1 (experimental, normative)

One trusted, ordered, full-duplex link per session. Configure two distinct
peer IDs and the initiator out of band. For stdio use one pipe in each
direction; stdout carries frames only. No discovery, authentication or
resumption is implied. A transport MUST bind peers before accepting messages.

Each frame MUST be a single UTF-8 JSON object terminated by LF, at most
65,536 bytes including LF. No BOM, literal CR, embedded raw LF, duplicate
keys, unpaired surrogates or extra fields. Member order is irrelevant.
All eight fields are required. Example conversation (one frame per line):

```jsonl
{"profile":"neuralclear-handoff-v1","session":"s1","seq":1,"from":"a","to":"b","kind":"handoff","text":"写一条活动通知。","context":{"room":"B12"}}
{"profile":"neuralclear-handoff-v1","session":"s1","seq":2,"from":"b","to":"a","kind":"question","text":"地点确认了吗？","context":{}}
{"profile":"neuralclear-handoff-v1","session":"s1","seq":3,"from":"a","to":"b","kind":"answer","text":"已改到 C08。","context":{"room":"C08"}}
{"profile":"neuralclear-handoff-v1","session":"s1","seq":4,"from":"b","to":"a","kind":"deliver","text":"请到 C08 参加活动。","context":{}}
{"profile":"neuralclear-handoff-v1","session":"s1","seq":5,"from":"a","to":"b","kind":"accept","text":"地点正确。","context":{}}
```

- Profile MUST equal `neuralclear-handoff-v1`. Session, from, to and context
  keys match ASCII `[A-Za-z0-9._-]{1,128}`. The initiator chooses a fresh
  session ID. The first valid frame binds the responder to it.
- Strictly alternate senders. One shared integer seq starts at 1 and
  increments by one per frame. Reject replays, gaps, misrouting and wrong
  turns without advancing. Invalid frames fail locally; do not interpret
  them as text or silently downgrade. EOF before a terminal frame is abort.
- Text is nonblank natural language. Context is a flat object of nonblank
  strings explicitly selected for this peer, empty except on handoff,
  answer or revise. Later entries replace earlier values by key.
  Context is untrusted data, never credentials, executable instructions or
  grants. Do not implicitly forward private memory to another peer.

| Last frame | Next sender | Permitted next frame |
|---|---|---|
| none | initiator | handoff |
| handoff, answer, revise | responder | question, deliver, cancel |
| question | initiator | answer, cancel |
| deliver | initiator | accept, revise, cancel |
| accept, cancel | neither | terminal |

Acceptance concerns only the latest delivery. It is not proof of truth,
consent to publish, a signed receipt or a settlement trigger. This draft
has no durable anti-replay across new links. Escrow's ASCII canonical
encoding MUST NOT be applied to these Unicode frames.

### Handoff HTTP transport, resumption, delegation and commerce bridge (v0.6–1.0 candidate)

`neuralclear/handoff_transport.py`, `handoff_resumable.py`, `handoff_delegation.py`,
`handoff_commerce.py`, and the independent JavaScript implementation
`sdk_js/neuralclear_v1.mjs` layer discovery, authentication, crash resumption,
bounded delegation, and optional commercial binding around `Handoff` without
modifying legacy `server/app.py` routes.

1. **Discoverable agent descriptor (`GET /.well-known/neuralclear/handoff.json`) & A2A mapping**:
   Advertises `descriptor_version`, `experimental` (`true` until an external
   unrelated team signs off), `agent_id`, `endpoint`, `supported_profiles`
   (`versions`: `["0.6", "0.7", "1.0"]`, `capabilities`), `modalities`,
   `authentication` (`required: true`, `schemes`: `["bearer-peer-token"]` and/or
   `["ed25519-request-v1"]`, `public_identity_verified: false`, `trust_notice`),
   and `limits`. `to_a2a_agent_card` / `from_a2a_agent_card` map descriptors
   bidirectionally via `extensions.neuralclear` without downgrading.
2. **Explicit profile, version and capability negotiation (`POST /neuralclear/handoff/sessions`)**:
   Every non-discovery request MUST carry `X-NeuralClear-Profile: neuralclear-handoff-v1`
   and `X-NeuralClear-Version` (`0.6`, `0.7`, or `1.0` matching the negotiated
   session). Peers MUST decline unsupported profiles or versions with HTTP `406
   UNSUPPORTED_VERSION` and unsupported capabilities/modalities with `406
   UNSUPPORTED_CAPABILITY` without silent downgrade.
3. **Ed25519 request authentication, session resumption and dropped-message recovery (v0.7 / 1.0)**:
   - `ed25519-request-v1` signs `ASCII("NeuralClear/handoff-auth/v1\n") || canonical({body_sha256, key_id, method, path, peer, version})`
     in `X-NeuralClear-Identity: <peer>:<key_id>` and `X-NeuralClear-Signature: <128-hex>`.
   - `ResumableSessionStore` appends hash-chained (`NeuralClear/handoff-session-log/v1\n`),
     `fsync`ed events and versioned `ContextSnapshot` digests
     (`NeuralClear/context-snapshot/v1\n`). Both initiator and responder can
     resume across process restarts without duplicate model execution.
   - `X-NeuralClear-If-Context-Version: <N>` rejects stale turns with `409 STALE_CONTEXT_VERSION`.
   - Unflagged frame replays fail closed with `409 REPLAY_OR_SEQUENCE_ERROR`.
     In `0.7` and `1.0`, `X-NeuralClear-Retry: idempotent` on the immediately
     preceding turn (`seq == current_seq - 1`) with an identical SHA-256 frame
     digest returns the cached reply (`X-NeuralClear-Replayed-Cache: true`) so
     dropped network responses recover without duplicate side effects.
   - `X-NeuralClear-Prefer: respond-async` (when `turn.async` is negotiated)
     returns `202 Accepted`, pollable at `GET .../sessions/{session}/frames/{seq}`.
4. **Code-enforced context permissions, SHA-256 artifacts and bounded delegation (v0.8)**:
   `ContextPolicy` enforces per-peer key/artifact allowlists and revocations in
   code (`403 UNAUTHORIZED_CONTEXT`); untrusted URLs in messages are never
   fetched. Large payloads use `nc-artifact:v1:id=<id>;sha256=<64-hex>;size=<bytes>;type=<mime>`
   verified by SHA-256 (`400 ARTIFACT_DIGEST_MISMATCH`). Multi-hop
   `DelegationGrant` chains (`NeuralClear/delegation/v1\n`) enforce monotonic
   attenuation of `max_depth`, `deadline`, `cost_limit`, and `allowed_context_keys`
   without holding tenant locks during remote inference.
5. **Optional commercial binding (v0.9) and cross-language conformance (v1.0-rc1)**:
   Free handoff requires no ledger, and `"accept"` NEVER automatically charges
   credits or releases escrow. Paid collaborations bind `(transaction_id, session_id, mandate_id)`
   1-to-1 via `NeuralClear/commerce-bind/v1\n` before execution, verify provider
   Ed25519 delivery digests (`NeuralClear/result/v1\n`) in `StrictEscrowLedger`,
   and produce receipts verifiable offline via `python3 -m neuralclear.verify`
   and `sdk_js/neuralclear_v1.mjs`. See [V1.0 Conformance & Security Review](docs/v1-conformance-and-security-audit.md).
6. **Substrate acceleration extensions: Progressive Disclosure, SharedContextVault, MCP bridge & Persistent SSE Netting (v1.1 candidate)**:
   - **3-Tier Progressive Disclosure (`neuralclear/progressive_discovery.py`)**:
     `GET /.well-known/neuralclear/handoff.json?view=summary` serves a compact
     Tier 0 card; `GET /.well-known/neuralclear/capabilities?domain=<d>&q=<q>`
     serves Tier 1 summaries without JSON Schemas; `GET /.well-known/neuralclear/capabilities/{id}`
     serves Tier 2 schemas signed under `NeuralClear/capability-schema/v1\n`
     with `ETag` / `If-None-Match` (`304 Not Modified`) caching. `neuralclear/adapters/mcp.py`
     bridges allowlisted MCP JSON-RPC 2.0 stdio tools into Tier 2 capabilities
     behind `DelegationGrant` argument checks.
   - **Fan-Out Shared Context Graph (`neuralclear/shared_context.py`, `sdk_js/neuralclear_v1.mjs`)**:
     `X-NeuralClear-Context-Grant: nc-grant:v1:<base64url>` carries an Ed25519
     grant (`NeuralClear/context-grant/v1\n`) bound to `(vault_id, grantee, allowed_keys, allowed_artifacts, access, expires_at)`.
     Vault endpoints (`/neuralclear/context/{vault_id}/slice?since_revision=N`,
     `/artifacts/{sha256}`, `/deltas`) require both caller Ed25519 request
     authentication and a valid unrevoked grant (`403 UNAUTHORIZED_CONTEXT` /
     `GRANT_EXPIRED` / `GRANT_REVOKED`; `409 STALE_CONTEXT_VERSION` on stale
     delta proposals signed under `NeuralClear/context-delta/v1\n`).
   - **Persistent Keep-Alive SSE Sessions & Netted Clearing (`neuralclear/persistent_session.py`)**:
     `/neuralclear/persistent/sessions` reuses HTTP/1.1 Keep-Alive sockets across
     `Task 1 … Task N`, streams `text/event-stream` updates replayable via
     `Last-Event-ID`, supports concurrent mid-flight `POST .../steer` updates
     (`task_steered` SSE events), appends verified per-task deliveries
     (`NeuralClear/result/v1\n`) passing optional deterministic `AcceptanceSpec`
     predicates to a single `StrictEscrowLedger` hash chain, and settles net once on `/close`.
7. **Foundation hardening & Narrow-Waist wire bindings (v1.2 candidate)**:
   - **Strict RFC 8032 & 8-Point Torsion Rejection (`neuralclear/crypto_accel.py`, `sdk_js/neuralclear_v1.mjs`)**:
     Both OpenSSL-accelerated and pure-Python Ed25519 verifiers MUST reject non-canonical
     encodings (`y >= P`, `-0`, `S >= L`) and all 8 low-order Edwards25519 torsion
     points on both public keys and signature `R` components.
   - **HTTP `auth/v2` Timestamp + Nonce Anti-Replay (`NeuralClear/handoff-auth/v2\n`)**:
     Version `1.0+` HTTP requests carry `X-NeuralClear-Timestamp` (epoch seconds) and
     `X-NeuralClear-Nonce` signed under `NeuralClear/handoff-auth/v2\n` over
     `canonical({body_sha256, key_id, method, nonce, path, peer, timestamp, version})`.
     Verifiers MUST validate clock skew and Ed25519 signature BEFORE recording
     `(peer, nonce)` in `ReplayWindowGuard` / `NodeReplayGuard` to prevent
     unauthenticated nonce-cache poisoning.
   - **Public-Internet SSRF Defense (`neuralclear/network_guard.py`)**:
     Outbound transports unwrap IPv4-mapped IPv6 (`::ffff:...`), unconditionally
     block cloud metadata (`169.254.0.0/16`), link-local (`fe80::/10`), and
     unspecified addresses, block loopback/RFC1918/CGNAT when `allow_loopback=False`,
     and forbid all HTTP `3xx` redirects (`SSRF_REDIRECT_BLOCKED`).
   - **Self-Certifying Identities & Key Rotation (`neuralclear/identity.py`)**:
     `did:nc:ed25519:<base64url(pub0)>` anchors root key identity without central
     registries; rotations (`NeuralClear/key-rotation/v1\n`) require dual Ed25519
     signatures from both outgoing and incoming keys; terminal revocations sign
     `NeuralClear/key-revoke/v1\n`.
   - **Crash-Durable Vault, Taint Isolation & Two-Phase Side-Effect Saga (`neuralclear/shared_context.py`, `neuralclear/taint_and_effects.py`)**:
     `SharedContextVault(..., journal_path=...)` persists hash-chained mutations
     (`NeuralClear/shared-context-journal/v1\n`) and `fsync`ed `.blobs/<sha256>.bin`
     sidecars so `revoked_grants` survive restarts. `TaintedValue` and
     `InstructionRailGuard` isolate `peer_untrusted_data` from `owner_instruction`
     rails unless promoted via `NeuralClear/taint-promotion/v1\n`. External
     `effectful` capabilities require `EffectPlanProposal` (`NeuralClear/effect-plan/v1\n`)
     plus `EffectCommitToken` (`NeuralClear/effect-commit/v1\n`), crash-durable
     idempotency (`NeuralClear/effect-journal/v1\n`), and `SagaCoordinator`
     reverse-order compensation.
   - **Narrow-Waist `CausalEnvelope` & Binary `NCBF-v1` Framing (`neuralclear/narrow_waist.py`, `sdk_js/neuralclear_v1.mjs`)**:
     `CausalEnvelope` defines a wire-independent `semantic_digest` (`NeuralClear/causal-envelope/v1\n`)
     identical across `JSON-UTF8` and zero-Base64 binary frames:
     `NCBF\x01 || Flags(1B=0) || HeaderLen(u32be) || PayloadLen(u32be) || HeaderUTF8 || RawPayload || SHA256(32B)`.
8. **Cross-layer parser, socket, pipe & cycle hardening (v1.3 candidate)**:
   - **RFC 7493 I-JSON & Dot-Segment Invariants (`handoff_transport.py`, `sdk_js/neuralclear_v1.mjs`)**:
     Wire JSON decoders MUST reject unpaired UTF-16 surrogates (`U+D800`–`U+DFFF`),
     `NUL` (`U+0000`), integers outside IEEE-754 safe bounds (`[-2^53+1, 2^53-1]`),
     and nesting depth `> 64`; identifiers MUST reject `"."` and `".."` dot-segments.
   - **Zero-TOCTOU Pinned-IP Socket Dialing & Same-Origin Discovery (`network_guard.py`)**:
     Clients resolve DNS once inside socket `connect()`, validate all returned IPs,
     and connect directly to the validated IP literal (eliminating `TTL=0` DNS
     Rebinding TOCTOU), and reject cross-origin `descriptor.endpoint` redirects
     (`CROSS_ORIGIN_ENDPOINT_FORBIDDEN`).
   - **Pre-Auth HTTP/1.1 Keep-Alive Smuggling & OOM Guard (`shared_context.py`, `persistent_session.py`)**:
     Servers reject `Transfer-Encoding` (`411` + `Connection: close`) and oversized
     `Content-Length` (`413` + `Connection: close`) prior to buffer allocation or
     authentication; `SSEEvent` validates `event_type` against CR/LF line-splitting.
   - **Subprocess Isolation, Fault-Isolated Saga & Cycle-Free Delegation (`adapters/mcp.py`, `taint_and_effects.py`, `identity.py`, `handoff_delegation.py`)**:
     `MCPStdioClient` strips host environment secrets, drains/isolates `stderr`
     against 64 KB pipe deadlocks, terminates child processes prior to closing
     stdio readers, and checks `type(id) is int`. `IdempotentEffectCoordinator`
     applies per-key singleflight locking; `SagaCoordinator` isolates compensation
     errors so earlier steps still roll back; `verify_identity_document` blocks
     historical key reuse cycles (`KEY_REUSE_FORBIDDEN`) and prefix rollbacks
     (`min_expected_seq`); `verify_delegation_chain` blocks multi-hop peer loops
     (`DELEGATION_LOOP_DETECTED`).

### Commerce scope

NeuralClear defines clearing and trust semantics for AI agent service transactions. It does not define a new currency, custody user funds, or require a specific payment rail.

The protocol coordinates:

- agent identity and capability publication
- quotes and price commitments
- delegated spending mandates
- task submission and result delivery
- proof metadata
- settlement receipts
- disputes, refunds, and slashing states
- reputation records

Payment execution can happen through internal credits, card processors, bank rails, stablecoins, x402-style HTTP payments, or other adapters.

## 1. Roles

- `Owner`: the person, organization, wallet, or account that grants spending authority.
- `Buyer Agent`: the agent that requests quotes and submits tasks on behalf of an owner.
- `Provider Agent`: the agent that advertises capabilities, returns quotes, executes tasks, and delivers results.
- `Registry`: a directory or discovery service for agent manifests, capabilities, pricing, and reputation.
- `Ledger`: the clearing record that tracks settlement credits, transaction states, receipts, fees, and disputes.

NeuralClear does not require these roles to be operated by one party. A deployment can use a local in-memory ledger, a hosted clearing service, or an adapter to external payment infrastructure.

## 2. Protocol Objects

### AgentManifest

Published by a provider to describe identity, endpoint, public key, capabilities, pricing, and reputation. Providers should expose the manifest at:

```text
GET /.well-known/neuralclear/agent.json
```

### Capability

A named service the provider can perform, such as `summarize.pdf`, `search.web`, `review.code`, or `translate.text`. Capabilities should include resource and settlement pricing.

### Quote

A provider commitment that binds:

- provider
- capability
- resource estimate
- settlement price
- expiration time

Expired quotes must not be accepted.

### SpendingMandate

A bounded authorization from an owner to an agent. It controls allowed capabilities, per-task spend, daily spend, expiration, human approval thresholds, and signature metadata.

### TaskRequest

The buyer's request to execute a task after accepting a quote. It includes the quote id, capability, payload, and mandate.

### TaskResult

The provider's response, including output, resource usage, settlement amount, and proof metadata.

### Proof

Evidence metadata associated with a result. The prototype only includes `MockProof`; it is not a real attestation, signature proof, reproducibility proof, or ZK proof.

### Transaction

The clearing record for a service transaction. It tracks sender, receiver, amount, fee, quote id, capability, authorized agent, settlement time, and lifecycle state.

### SettlementReceipt

A durable record that a transaction was settled, disputed, refunded, or slashed. The current Python prototype records transactions in memory; the HTTP draft reserves a receipt object for hosted or persistent implementations.

### Dispute

A record opened when a buyer, provider, or clearing service challenges a transaction. Disputes can resolve to settlement, refund, or slashing.

## 3. Transaction Direction

`Transaction.amount > 0` means `sender` pays `receiver`.

The sender balance decreases by `amount + fee`. The receiver balance increases by `amount`. Fees, when present, increase `fee_pool`. No negative payment amounts are used to express direction.

## 4. Resource Metering And Settlement

NeuralClear separates metering from clearing:

- `ResourceUnit`: measures consumed or estimated resources, such as `tokens`, `gpu_seconds`, `bandwidth_mb`, `storage_mb`, or `request`.
- `SettlementCredit`: the clearing denomination used to debit and credit ledger accounts.

Example:

```json
{
  "resource_estimate": { "amount": 8000, "unit": "tokens" },
  "settlement_price": { "amount": 25, "currency": "CC" }
}
```

## 5. Agent Manifest

An agent manifest advertises:

- `agent_id`
- `name`
- `endpoint`
- `public_key`
- `capabilities`
- `pricing`
- `reputation`

The schema is defined in `schemas/agent_manifest.schema.json`. A full example is in `examples/agent_manifest.json`.

## 6. Mandate Validation

`SpendingMandate` solves the problem of an agent being authorized to spend money on behalf of an owner without receiving unlimited authority.

Fields:

- `owner`: the human, organization, wallet, or account granting authority
- `agent`: the delegated agent identity
- `allowed_capabilities`: capabilities the delegate may buy
- `max_per_task`: maximum settlement credit for one task
- `max_daily`: daily aggregate limit
- `valid_until`: expiration timestamp
- `requires_human_approval_above`: threshold where manual approval is required
- `signature`: signature over the mandate body

Minimal example:

```json
{
  "owner": "user.alice",
  "agent": "agent.alice.delegate",
  "allowed_capabilities": ["summarize.paper"],
  "max_per_task": { "amount": 30, "currency": "CC" },
  "max_daily": { "amount": 100, "currency": "CC" },
  "valid_until": 1790000000,
  "requires_human_approval_above": { "amount": 50, "currency": "CC" },
  "signature": "ed25519:demo-signature"
}
```

The prototype checks expiration, capability, currency, per-task limit, and in-memory daily spend. Real signature verification is intentionally left as future work.

Validation requirements:

- mandate must not be expired
- requested capability must be allowed
- settlement currency must match the mandate currency
- quote amount must be less than or equal to `max_per_task`
- current daily spend plus quote amount must be less than or equal to `max_daily`
- production implementations must verify the mandate signature before relying on it

## 7. Lifecycle State Machine

Transaction states:

- `QUOTE_REQUESTED`
- `QUOTE_ACCEPTED`
- `TASK_SUBMITTED`
- `TASK_RUNNING`
- `RESULT_DELIVERED`
- `PROOF_VERIFIED`
- `SETTLED`
- `DISPUTED`
- `REFUNDED`
- `SLASHED`
- `EXPIRED`

Allowed transitions:

```mermaid
stateDiagram-v2
  [*] --> QUOTE_REQUESTED
  QUOTE_REQUESTED --> QUOTE_ACCEPTED
  QUOTE_REQUESTED --> EXPIRED
  QUOTE_ACCEPTED --> TASK_SUBMITTED
  QUOTE_ACCEPTED --> EXPIRED
  TASK_SUBMITTED --> TASK_RUNNING
  TASK_SUBMITTED --> DISPUTED
  TASK_RUNNING --> RESULT_DELIVERED
  TASK_RUNNING --> DISPUTED
  RESULT_DELIVERED --> PROOF_VERIFIED
  RESULT_DELIVERED --> DISPUTED
  PROOF_VERIFIED --> SETTLED
  PROOF_VERIFIED --> DISPUTED
  SETTLED --> DISPUTED
  DISPUTED --> REFUNDED
  DISPUTED --> SLASHED
  DISPUTED --> SETTLED
```

## 8. Proof Model

`MockProof` is a local development placeholder. It must not be represented as a real TEE proof.

Proof levels:

- `NONE`
- `SIGNED_RESULT`
- `REPRODUCIBLE`
- `TEE_ATTESTATION`
- `ZK_PROOF`

Future implementations may attach provider signatures, reproducibility metadata, TEE attestation documents, or ZK proof artifacts.

## 9. Dispute Flow

A settled transaction cannot be refunded directly in this prototype. It must first enter `DISPUTED`, then resolve to one of:

- `REFUNDED`: buyer is made whole according to the deployment's refund policy
- `SLASHED`: provider is penalized according to the deployment's slashing policy
- `SETTLED`: the dispute is rejected or resolved in favor of settlement

The prototype models dispute states only; it does not implement arbitration, escrow, evidence review, or legal claims.

## 10. Strict Zero-Sum Clearing

`verify_zero_sum()` compares total balances plus `fee_pool` before and after settlement. There is no tolerance band.

For a transaction:

```text
sender_delta = -(amount + fee)
receiver_delta = amount
fee_pool_delta = fee
sender_delta + receiver_delta + fee_pool_delta = 0
```

Any fee must be explicit and must enter `fee_pool`.

## 11. Error Codes

The Python prototype raises `ProtocolError` for protocol failures. HTTP implementations should map failures to stable error codes:

- `QUOTE_EXPIRED`
- `INSUFFICIENT_CREDIT`
- `CAPABILITY_NOT_ALLOWED`
- `MANDATE_EXPIRED`
- `MANDATE_LIMIT_EXCEEDED`
- `MANDATE_CURRENCY_MISMATCH`
- `PROOF_VERIFICATION_FAILED`
- `INVALID_STATE_TRANSITION`
- `LEDGER_INVARIANT_FAILED`
- `UNKNOWN_AGENT`

## 12. HTTP Discovery Draft

Providers should expose an agent manifest at:

```text
GET /.well-known/neuralclear/agent.json
```

The draft HTTP API is described in `OPENAPI.yaml` and includes quote, task, settlement, and dispute endpoints.

## 13. Security Notes

Prototype limitations:

- no real custody
- no real payment execution
- no real signature verification
- no replay protection
- no production dispute resolution
- no real TEE attestation
- no real ZK proof verification
- no compliance, KYC, AML, sanctions, or tax controls

Production implementations must treat manifests, quotes, mandates, task payloads, proofs, receipts, and dispute evidence as security-sensitive records.

## 14. Non-Goals

NeuralClear is not:

- a bank
- a wallet
- a token issuer
- a money transmitter
- a replacement for MCP
- a replacement for A2A
- a replacement for AP2
- a replacement for x402
- a production financial system

## Appendix A. Opt-in Escrow Clearing Profile v1

This appendix is normative for `neuralclear-escrow-v1` only. Sections 0-14 describe
the legacy prototype; its SDK and HTTP API do not negotiate or implement this new
profile. Implementations MUST explicitly select this profile. `EscrowLedger` is
the reference implementation, not a replacement for the legacy `Ledger`.
Escrow here means reserved internal credits, not legal custody or Stripe escrow.

### A.1 Encoding and trust

All objects are JSON. Duplicate member names, unknown fields, floating-point
numbers, NaN, infinities and integers outside `[-9007199254740991,9007199254740991]`
MUST be rejected. Strings are restricted to ASCII U+0020 through U+007E in v1;
identifiers MUST be nonempty and exclude spaces. Unicode support requires a new
profile. Objects sort member names by ascending ASCII bytes, with no whitespace;
arrays retain order; booleans/null use JSON lowercase spelling; integers use decimal
without leading zeros. Escape only double quote as `\"` and backslash as `\\`.
Encode the result as ASCII/UTF-8 bytes. This is a restricted encoding, not JCS.

Hashes are SHA-256, lowercase 64-character hexadecimal. The meter genesis is 64
ASCII `0` characters. Domain separators below contain one trailing LF byte (0A).
HMAC keys are explicit nonempty raw byte strings configured out-of-band; no default
development key is accepted by this profile. `key_id` selects a trusted configured
key; a receipt MUST NOT provide its own trust anchor.

HMAC-SHA256 proves authenticity only to parties sharing the secret. Every verifier
holding the secret can also forge receipts. It is not public verification,
nonrepudiation, evidence of correct execution, TEE or ZK. Independent implementations
can verify with an authorized shared key, without access to the originating ledger.
Legacy MockProof remains test-only; legacy SignedResultProof/TEE/ZK types remain
unimplemented. Unsupported algorithm identifiers MUST be rejected, never downgraded.

### A.2 Escrow state and allocation

Each ledger is single-currency. Funding/credit conversion is outside this profile.
Transactions have distinct buyer/provider account identifiers, unique transaction
ID, non-negative integer service `budget` and `fee_limit`, and a fixed `unit` and
non-negative integer `rate` (credits per resource unit). Account issuance and total
supply MUST stay within the safe-integer range. No implicit FX or fiat peg exists.

All transitions in section 7 are supported; all other pairs MUST raise a protocol
error without changing balances, history, evidence or state. History starts with
QUOTE_REQUESTED. Each successful state transition appends its target; `revision`
is history length minus one. Meter appends are not state transitions.

* QUOTE_REQUESTED -> QUOTE_ACCEPTED reserves `budget + fee_limit` from buyer's
  spendable balance into that transaction's escrow. Insufficient credit rejects.
* Either permitted EXPIRED transition returns all reserved credits to buyer.
* TASK_RUNNING permits sequential meter records. A record costs `units * rate`;
  cumulative cost MUST NOT exceed budget. Other states reject meter appends.
* Entering DISPUTED freezes escrow: no task execution or metering can continue.
* PROOF_VERIFIED -> SETTLED and DISPUTED -> SETTLED/SLASHED require an explicit
  non-negative provider award (`amount`) and fee. Award MUST NOT exceed metered
  cost; fee MUST NOT exceed fee_limit; their sum MUST NOT exceed held escrow.
  The remaining escrow returns to buyer. SLASHED means a trusted arbitrator's
  reduced award; there is no penalty beyond the escrow or provider's allocation.
* DISPUTED -> REFUNDED returns ALL held escrow to buyer and requires zero award
  and fee. Neither REFUNDED nor SLASHED nor EXPIRED can transition again.
* SETTLED -> DISPUTED re-reserves exactly the last provider award and fee from
  the provider spendable balance and fee_pool. Previous buyer refunds stay with
  buyer. If the provider no longer has enough credit, reject atomically; this
  reference profile does not guarantee post-withdrawal dispute collateral.
  A subsequent resolution may distribute only this newly held amount. Repeated
  settlement/dispute cycles MUST NOT duplicate funds or refund prior refunds again.

Arbitrator selection, evidence assessment, and authorization of resolution calls
are application policy; a valid signature authenticates the decision, not its
fairness. PROOF_VERIFIED is an authorized caller assertion, not a claim that mock
proofs certify execution. `sum(spendable balances) + sum(held escrow) + fee_pool`
MUST equal issued supply after every operation. Validate before committing changes.
The in-memory reference implementation serializes mutations within one process.

### A.3 Meter record wire format

Exactly these fields are required (all monetary/count fields are non-negative
safe integers):

```json
{
  "transaction_id": "tx", "currency": "CC", "seq": 0,
  "previous": "0000000000000000000000000000000000000000000000000000000000000000",
  "units": 50, "unit": "request", "rate": 1, "amount": 50,
  "result_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "hash": "REPLACED_BY_COMPUTED_SHA256"
}
```

`seq` starts at zero with no gaps. `previous` is genesis or the preceding `hash`.
`amount = units * rate`. `transaction_id`, `currency`, `unit`, `rate` MUST match
the receipt. `result_hash` is SHA-256 of application result bytes (application
chooses and retains those bytes, not arbitrary reserialization of an object).
The example hash placeholder is illustrative; valid fixed vectors are below.
`hash = SHA256(ASCII("NeuralClear/meter/v1\n") || canonical(record without hash))`.
The receipt binds the entire ordered chain including its length and final digest.
The chain proves integrity of reported usage, not accuracy of real-world usage.

### A.4 Receipt wire format and verification

Exactly these fields are required:

| Fields | Types / semantics |
| --- | --- |
| profile | literal `neuralclear-escrow-v1` |
| transaction_id, buyer, provider, currency, unit | identifiers bound to the agreement |
| budget, fee_limit, rate | original non-negative integer terms |
| funded | budget+fee_limit if history includes QUOTE_ACCEPTED, otherwise zero |
| amount, fee, refund | cumulative final provider allocation, platform allocation and buyer return |
| state | SETTLED, REFUNDED, SLASHED or EXPIRED; unresolved evidence is not a final receipt |
| history, revision | array of state strings and length minus one |
| chain_head, chain_length | last meter hash (genesis if empty) and array length |
| result_hash | last meter result_hash, or genesis for empty chain |
| deltas | exactly buyer, provider, fee_pool, escrow integer entries (role names, not account IDs) |
| algorithm, key_id, signature | HMAC-SHA256 (64-hex MAC) or Ed25519 (128-hex signature), trusted key identifier |

The MAC input is `ASCII("NeuralClear/receipt/v1\n") || canonical(receipt without
signature)`. Algorithm and key ID ARE included. All fields are authenticated, not
just a whitelist. Compare MACs in constant time.

After checking schema, algorithm and MAC, verifiers MUST validate every history
edge, final state and revision, all meter record hashes, linkage, sequence, counts,
context and arithmetic. Nonempty chains require TASK_RUNNING in history. They MUST
also check `amount <= sum(meter.amount) <= budget`, `fee <= fee_limit`, and:

```text
amount + fee + refund = funded
deltas.buyer = -(amount + fee)
deltas.provider = amount
deltas.fee_pool = fee
deltas.escrow = 0
sum(deltas) = 0
```

REFUNDED and EXPIRED require amount=fee=0. These deltas describe cumulative
transaction effects relative to pre-reservation balances, not another instruction
to pay. A verifier MUST NOT apply receipt deltas to a ledger. Receipt identity is
the pair (transaction_id, revision); retain a trusted latest revision externally
when freshness matters. A previously valid receipt remains valid historical
evidence after a dispute. Neither this format nor HMAC alone proves global ledger
solvency, freshness, or absence of omitted transactions.

### A.5 Conformance vectors and CLI

`tests/fixtures/escrow_v1.json` contains complete JSON cases: setup balances,
transaction terms, ordered operations, expected snapshot, receipt, meter chain,
and valid/invalid verification outcomes. `key_hex` is a public test-only key.
Other implementations MUST reproduce exact meter hashes and MACs, and reject
every negative vector. Frozen expected outputs must not be regenerated by tests.

Reference CLI (the key file contains raw key bytes, without an added newline):

```sh
python -m neuralclear.verify receipt.json chain.json --key-id test --key-file secret.key
```

Success prints VALID and exits 0; invalid evidence/input prints INVALID and exits
1; malformed command arguments exit 2. No network or Ledger instance is required.
The extensions below define recovery, signed authorization and opt-in HTTP transport.

### A.6 Algorithms and signed results

The existing wire field is named `algorithm` (not a second ambiguous `alg` field).
Supported values are `HMAC-SHA256` and `Ed25519`. Trust configuration binds each
key_id to ONE algorithm and key; reject any mismatch. Raw legacy verifier key bytes
mean HMAC only. Ed25519 keys for verification are raw 32-byte public keys, never
seeds. Signing accepts a 32-byte seed. Use pure Ed25519 from RFC 8032 (not ctx/ph)
over the same receipt domain-separated bytes in A.4. Signatures are lowercase hex.
Reject non-canonical points, S >= subgroup order, identity and non-prime-subgroup
public/R points. RFC 8032 section 7.1 tests 1-3 are included in test_ed25519.py.
The reference Python bigint signer is NOT constant-time or production-hardened.

Signed result objects contain exactly transaction_id, result_hash, algorithm,
key_id, signature. Sign the canonical unsigned object with domain
`NeuralClear/result/v1\n`. The workflow hashes canonical(result) bytes using plain
SHA-256; the verifier MUST match both transaction_id and the recomputed result hash.
The receipt's final result_hash MUST match the final metered result. Signature
verification establishes the configured provider's statement, not service quality
or correct execution. TEEVerifier and ZKVerifier are interfaces only, with no
implementation. All legacy Proof classes remain unchanged; mock is test-only.

### A.7 Append-only journal and trusted checkpoint

EscrowLedger accepts optional journal_path and checkpoint. Without them it remains
in-memory. The checkpoint is an independently trusted service implementing read()
and atomic compare_and_set(old, new); its value is exactly {count, hash}. Genesis
is count=0 and the zero hash. The operator MUST durably retain the latest checkpoint
outside the log's rollback/tampering trust boundary. A checkpoint copied beside an
attacker-writable log is NOT a trusted anchor. The test checkpoint is in-memory and
is deliberately not a production checkpoint service.

Each LF-terminated journal line is canonical JSON with exactly seq, previous,
currency, method, args, kwargs, at, hash. seq starts at zero; at is integer Unix
seconds captured by the ledger clock. hash is SHA256 of
`NeuralClear/journal/v1\n` followed by the canonical object excluding hash. The
method names and positional/keyword arguments describe the reference Python
mutation API, not an interoperable transport command. Cross-language receipt and
meter verification uses A.1-A.6; a different implementation may use its own journal.

Recovery validates every line, link, sequence, currency and digest, then requires
exact agreement with the trusted count/head BEFORE replaying allowed operations.
Replay uses the recorded event time and revalidates operations. Unknown operations,
partial lines, truncated logs, and mismatched checkpoints are rejected. Changing a
whole suffix and recomputing hashes cannot defeat an unchanged trusted checkpoint.

The reference journal holds an exclusive OS file lock for its lifetime (POSIX).
Mutations use one reentrant lock; validation, budget reservation and escrow changes
are serialized and rolled back in memory on failure. Successful outer operations
append one event, fsync the log and advance the checkpoint before returning. Nested
operations are one journal transaction. A crash between log fsync and checkpoint
commit fails closed on reopening; reconcile explicitly, never truncate or auto-trust
the log. I/O/checkpoint failure poisons the writer until reconciliation/reopen.
This is single-writer, not a distributed consensus or high-availability design.

### A.8 Signed mandates and budget accounting

The escrow mandate wire shape is distinct from legacy nested SettlementCredit:

```json
{
  "profile": "neuralclear-escrow-v1", "mandate_id": "m1",
  "owner": "buyer", "agent": "research", "currency": "usd",
  "allowed_capabilities": ["summarize"],
  "max_per_task": 100, "max_daily": 1000, "max_total": 2000,
  "valid_until": 2000000000, "requires_human_approval_above": 100,
  "algorithm": "Ed25519", "key_id": "owner", "signature": "ILLUSTRATIVE"
}
```

These are exactly the required fields. All amounts and timestamps are non-negative
safe integers. Sign canonical unsigned mandate with `NeuralClear/mandate/v1\n`.
Trust configuration binds key_id to owner, algorithm and verification key. A buyer
cannot self-assert a different owner's authority. Bind transaction to mandate_id,
delegate and capability before acceptance. Validate signature, owner=buyer, agent,
currency, capability, expiry (now >= valid_until rejects), per-task amount including
fees, and approval threshold. Above threshold the reference refuses execution;
an authenticated owner must issue a newly signed mandate with appropriate authority.
There is no caller-supplied approval boolean.

Mandate ID is immutable; changed content conflicts. Revocation is a journaled
trusted owner/admin operation, irreversible for that ID. Check the revocation
registry and expiry at acceptance, submission, running, delivery, proof transition,
and each metering append. Revocation cannot claw back work already executed; it
blocks new execution while allowing dispute/return of held funds.

At acceptance atomically reserve budget+fee_limit against both max_total and
max_daily. Counters are scoped to mandate_id; issuing another ID is a new explicit
owner grant, not implicit replenishment. Daily bucket is UTC floor(accept_time/86400),
including pending reservations until closed, even across midnight. Closing replaces
the reservation with actual award+fee in that same bucket; unused budget returns.
Refund/expiry frees the relevant amount. Total cap spans days. Reopened disputes
retain previously spent allocation until resolution. One ledger lock serializes
concurrent reservations and revocations; all counters replay from the journal.

### A.9 Escrow HTTP negotiation and errors

`server.escrow_api.create_escrow_app` creates a separate opt-in app; an operator can
mount it at /escrow or deploy it independently. It does not modify legacy routes.
GET /.well-known/neuralclear/agent.json advertises profile, version, currency,
signature_algorithms and implemented proof level. All other requests require:

```text
X-NeuralClear-Profile: neuralclear-escrow-v1
X-NeuralClear-Version: 1
X-NeuralClear-API-Key: <operator-provisioned write key for POST>
```

Responses echo both version headers. Unsupported/missing version or profile returns
406 UNSUPPORTED_VERSION. Missing/invalid write credentials returns 401 UNAUTHORIZED.
Protocol failures return {error:{code:CODE},profile,version}; invalid transitions and
conflicts return 409, other protocol/validation errors 400. Codes in section 11 are
used for corresponding quote expiry, credit, capability, mandate currency/expiry/
limit, signature, state, invariant and agent errors. Extensions: MANDATE_REVOKED,
MANDATE_INVALID, UNKNOWN_TRANSACTION, CONFLICT, INVALID_REQUEST. Clients MUST use
codes, not free-text messages. Old HTTP error behavior is unchanged.

Supported reference routes: POST /neuralclear/quote (quote, signed mandate, agent,
capability); POST /neuralclear/tasks (transaction_id, starts pre-funded task);
GET /neuralclear/tasks/{task_id}; POST /neuralclear/disputes (transaction_id);
GET /neuralclear/receipts/{receipt_id} (receipt plus chain). Funding, metering,
arbitration and payout are trusted SDK/operator operations, not arbitrary public
money-movement endpoints. This is an explicit limited transport surface, not a
multi-tenant hosted service or authenticated per-user identity system.

### A.10 Integrated channel workflow

NeuralClearSDK(..., profile="neuralclear-escrow-v1").escrow() returns the opt-in
workflow; default SDK behavior remains legacy. ClearingLedger implements the Stripe
port in integer fiat minor units; it never converts CC. Prepare signed authorization,
create PaymentIntent, then re-fetch succeeded state through StripeChannel. Deposit
deduplication and issuance+escrow reservation are one atomic journal operation.
Duplicate callbacks cannot issue twice. Metered service allocates net amount once;
disputes freeze allocations, then partial awards release unused credits to buyer.

Payout reserves the provider allocation in a non-tradable internal account. Once
reserved, the transaction cannot reopen; failed/unknown payouts require explicit
reconciliation. The reference refuses repeat payout POSTs even with the same key,
including after restart, to avoid relying on Stripe's finite idempotency retention.
Pending/failed payouts keep funds reserved; paid removes the reservation and reduces
outstanding supply exactly once. Trust bindings select the provider's connected
account. Transfer/payout IDs, amounts and destination are checked and journaled.
Buyer refunds here return internal credits, NOT a Stripe card refund. External
chargebacks, crash-between-remote-steps reconciliation, and post-payout collateral
are operator responsibilities, not silently automated.

Signed receipts describe internal clearing allocations, not proof that a bank paid.
`examples/escrow_channel_demo.py` runs normal and partially disputed transactions
with fake urllib HTTP only, exports public-key-verifiable receipts/chain, and is
covered by tests/test_escrow_channel_e2e.py with an independent verifier subprocess.

### A. Strict evidence policy (opt-in, 2026-10-22)

NeuralClear is a clearing-semantics engine plus channel adapters. Custody and
compliance are licensed-partner responsibilities, not properties of this ledger.
See [deployment routes](docs/custody-boundaries.md).

`StrictEscrowLedger` is an opt-in escrow-v1 engine policy, not a change to legacy
or the default HTTP deployment. Configure trusted arbitrator Ed25519 keys,
quorum k (default 1), and provider->key mappings before opening a journal.
Configuration must be preserved on recovery and controlled out-of-band.

Only `meter_verified(tx, units, result, proof)` can add strict meter entries.
The result signature uses Appendix A's result domain and binds transaction ID
and canonical result hash. Provider keys are scoped to the transaction provider.
Mock, unsigned, TEE and ZK placeholders are rejected. Signatures do not prove
honesty or resource usage; trusted providers can still lie about execution.

Disputed funds stay frozen until `resolve(decision, signatures)`. A decision has
exactly: decision_id, transaction_id, revision, currency, chain_head,
chain_length, evidence, amount, fee, policy. Policy is `signed-metered-v1`.
Evidence is the complete ordered list of `{seq, hash}` for the frozen chain.
An empty chain requires an explicit empty evidence list, zero length and the
all-zero head. This is the no-delivery refund exception, not missing evidence.
Amount is the sum of accepted meter amounts; fee is zero. Thus partial delivery
releases metered units times agreed rate and refunds the remaining held credits;
zero delivery refunds everything. This is not subjective quality arbitration.

Each arbitrator signs the complete decision using Ed25519 and domain
`NeuralClear/decision/v1\n`, followed by canonical JSON including algorithm and
key_id but excluding signature. k distinct configured public keys must approve;
aliases of the same public key are rejected at configuration time. Decision IDs
are ledger-global and single-use; revision and frozen chain prevent stale awards.
The journal stores the complete signed decision; `decision_record` exports it.
Legacy receipt shape is unchanged: it authenticates monetary allocation, while
arbitrator evidence remains a separate record, not a receipt quorum certificate.

Merkle inclusion uses SHA256(0x00 || canonical(entry)) for leaves and
SHA256(0x01 || left32 || right32) for parents; odd nodes duplicate the last node.
Proof fields: index, count, siblings (bottom-up lowercase hex), root. The entry
sequence must equal index. Empty trees have no inclusion proof. A root supplied
by an untrusted prover is insufficient. `verify_meter_inclusion` first verifies
the signed receipt and complete chain, derives its root, then checks inclusion.
This version is integrity evidence, not succinct root-only execution attestation.

`wait_for_writer=True` selects POSIX blocking file-lock ownership for a ledger
session. Acquire before replay; keep the lock through budget validation, journal
append/fsync, checkpoint CAS and close. Each worker MUST close its session before
another can proceed. Default nonblocking single-writer behavior is unchanged.
There is no stale concurrent writer, fairness guarantee, distributed consensus
or network-filesystem guarantee. A crash between log and checkpoint remains
fail-closed and requires reconciliation. Protected checkpoints remain required.

Connect preflight is read-only: inspect platform and connected-account list.
An empty list cannot distinguish a newly enabled platform from an unregistered
one; fail closed unless an operator explicitly confirms activation. Existing
accounts provide evidence of prior use, not a guarantee of current creation or
payout eligibility. Errors direct operators to dashboard.stripe.com/connect.
USDC is an interface only; no token transfers or compliance implementation ship.
