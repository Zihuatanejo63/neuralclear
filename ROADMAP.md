# NeuralClear roadmap

Milestones are acceptance gates, not promises of releases. The personal OS
("The One") is outside scope. Keep every non-commercial interaction usable
without a ledger.

## Existing foundation (0.1-0.4 workstreams)

Preserve the Python SDK, HTTP sandbox, registry, SQLite, CLI, dashboard,
credits, signed mandates, escrow-v1 fixtures and independent verifier.
Stripe test evidence is not production custody. Stablecoin and x402
integration remain proposals. Review sibling gateway branches separately;
do not mix credit balances with fiat or assume branches are merged to `main`.

## 0.5 / Bilateral handoff (completed local baseline)

- Two independent processes exchange natural language and selected facts over
  bounded UTF-8 JSONL frames (`neuralclear/handoff.py`, `examples/agent_handoff.py`).
- A clarification changes the final output; an invalid draft gets a revision
  or cancellation. No private note, payment, tool permission or shared memory.
- Verified with two different models and offline transport regression tests.

## 0.6 / Interoperable network transport (experimental, implemented in repo)

- Minimal transport adapter (`HandoffTransport`, `PipeHandoffTransport`) plus
  opt-in stdlib HTTP server/client (`HTTPHandoffServer`, `HTTPHandoffClient` in
  `neuralclear/handoff_transport.py`), preserving legacy `server/app.py` routes
  and the local-pipe demo.
- Discoverable agent descriptor (`GET /.well-known/neuralclear/handoff.json`)
  advertising endpoint, supported profiles/versions/capabilities, modalities,
  authentication requirement (`public_identity_verified: false`), and operational
  limits, with fail-closed version/capability negotiation (`406`, no downgrade).
- Code-enforced per-peer `ContextPolicy`, revocable SHA-256 `ArtifactRef`
  transfer (`nc-artifact:v1:...`), peer-bound auth, payload/rate limits, session
  expiry, replay rejection, turn timeouts, safe cancellation, and zero general
  URL fetching or tool execution (`tests/test_handoff_transport.py`).
- Language-neutral positive/negative vectors (`tests/fixtures/handoff_v06.json`)
  validated by Python and an in-repo zero-dependency Node.js validator plus live
  Node-to-Python HTTP interop (`tests/conformance/handoff_v06_node.mjs`,
  `tests/test_handoff_conformance.py`).
- **Remaining before lifting experimental status**: validation by an external,
  independently authored implementation, A2A adapter mapping, signed remote
  delivery byte binding for strict gateway integration, and controlled latency/
  token/completion benchmarks across UI, direct API, and handoff.

## 0.7 / Resumable work

- Durable versioned context snapshots, explicit deltas, persistent anti-replay
  across restarts, expiry, and crash recovery after both processes restart
  without duplicate side effects.

## 0.8 / Delegation across operators

- Select peers by declared constraints, availability and evidence.
  Bound delegation depth, cost and time. Do not hold tenant locks during
  remote inference. Test isolation with slow and failing peers.

## 0.9 / Optional commercial binding

- Bind accepted quotes, mandates, meter events and delivery digests to
  specific collaborations. Test both dispute and normal settlement and
  verify receipts independently. No charge from chat alone.
- Reconcile processor events separately. Require licensed partners for
  custody and compliance. Retain a free profile in the same release.

## 1.0 / Independent implementations

Two unrelated teams can collaborate from the spec alone across languages,
recover from dropped messages and prove compatible error handling. Publish
conformance results, security review and version negotiation rules before
declaring a stable protocol.
