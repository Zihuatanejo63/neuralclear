# NeuralClear: work first, commerce by agreement

An agent should be able to ask a peer to continue a job without installing
its software, sharing a full transcript, or opening an account. Natural
language carries purpose. Deterministic code constrains what a message can do.
See [VISION.md](VISION.md) for the strategic separation between **NeuralClear**
(the open Internet-of-Agents protocol) and **The One** (a future separate AI OS).

## Boundaries

| Boundary | Reference implementation | What crosses it |
| --- | --- | --- |
| Application / model | `examples/agent_handoff.py`, `examples/agent_handoff_http.py` | Selected facts, natural language, and verified artifact digests; no model-specific tokens on the wire |
| Collaboration state | `neuralclear/handoff.py`, `sdk_js/neuralclear_v1.mjs` | Ordered, addressed JSONL turns (`handoff`, `question`, `answer`, `deliver`, `revise`, `accept`, `cancel`) |
| Identity & resumption | `neuralclear/handoff_resumable.py` | Ed25519 request signatures (`NeuralClear/handoff-auth/v1`), hash-chained session logs, versioned `ContextSnapshot` digests, and dropped-message recovery |
| Context & delegation guard | `ContextPolicy`, `ArtifactStore`, `neuralclear/handoff_delegation.py` | Per-peer key/artifact allowlists, revocation, SHA-256 `ArtifactRef` checks, Ed25519 attenuated multi-hop delegation chains, and lock-free fan-out |
| Transport & discovery | `neuralclear/handoff_transport.py`, `sdk_js/neuralclear_v1.mjs` | Local pipes or peer-authenticated HTTP (`0.6`, `0.7`, `1.0`), A2A Agent Card mapping, and `406` no-downgrade negotiation |
| Commercial bridge (optional) | `neuralclear/handoff_commerce.py`, `mandates.py`, `strict_escrow.py` | 1-to-1 signed `(transaction_id, session_id, mandate_id)` binding and Ed25519 delivery byte verification |
| Accounting & verification | `core.py`, `sdk.py`, `journal.py`, `verify.py`, `sdk_js/neuralclear_v1.mjs` | Zero-sum credits or opt-in signed escrow receipts verified offline across Python and Node.js |
| External funding (optional) | `stripe_channel.py` | Explicit processor operations, never an implication of handoff acceptance |

Existing SDK entry points and legacy `server/app.py` routes stay unchanged.
All handoff modules in `neuralclear/` use only the Python standard library, and
`sdk_js/neuralclear_v1.mjs` uses only built-in Node.js modules (`node:crypto`,
`node:http`, `node:fs`).

## Trust model and extension rules

Keep transport, model inference, and task-specific review outside the turn
state machine. Never treat a peer's text, URL, or self-declared identity as
authority:

- **Key possession vs. public PKI**: Ed25519 request signatures authenticate a
  configured peer key, while `public_identity_verified: false` prevents
  conflating an HTTP/HTTPS URL with real-world operator endorsement.
- **Code-enforced disclosure & attenuation**: `ContextPolicy` blocks ungranted
  keys and URLs in code; `issue_delegation_grant` / `verify_delegation_chain`
  guarantee downstream delegates can only narrow—never widen—`max_depth`,
  `deadline`, `cost_limit`, and `allowed_context_keys`.
- **Crash & network recovery without duplicate side effects**: Durable session
  journals reconstruct exact turn state across restarts, and explicit
  `X-NeuralClear-Retry: idempotent` recovers dropped HTTP responses from cached
  turn outputs without re-invoking models.
- **Explicit settlement gate**: Free collaborations run without any ledger.
  Commercially bound collaborations require a pre-work signed `SpendingMandate`
  and `CommercialBinding`, plus an explicit post-verification settlement call;
  a conversational `"accept"` never releases escrow by itself.

See [docs/v1-conformance-and-security-audit.md](docs/v1-conformance-and-security-audit.md)
for the complete cryptographic domain table, cross-language error matrix, and
external third-party sign-off criteria.
