# NeuralClear roadmap

Milestones are acceptance gates, not promises of commercial custody. The
personal AI OS (**The One**, see [VISION.md](VISION.md)) remains a separate
future project outside this repository. Every non-commercial interaction works
without a ledger.

## Existing foundation (0.1-0.4 workstreams — preserved)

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
- **External governance gates before removing `experimental: true`**:
  1. Conformance validation by an unrelated external team from `SPEC.md` alone.
  2. External third-party cryptographic/security review and constant-time key
     backends for production deployments.
  3. Licensed custody/compliance partners for any real-money settlement rail.
