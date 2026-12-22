# NeuralClear roadmap

Milestones are acceptance gates, not promises of releases. The personal OS
is outside scope. Keep every non-commercial interaction usable without a ledger.

## Existing foundation (0.1-0.4 workstreams)

Preserve the Python SDK, HTTP sandbox, registry, SQLite, CLI, dashboard,
credits, signed mandates, escrow-v1 fixtures and independent verifier.
Stripe test evidence is not production custody. Stablecoin and x402
integration remain proposals. Review the gateway candidate separately;
do not mix credit balances with fiat or assume branches are merged.

## 0.5 / Bilateral handoff (current experiment)

- Two independent processes exchange natural language and selected facts.
- A clarification changes the final output. An invalid draft gets a revision
  or cancellation. No private note, payment, tool permission or shared memory.
- Reproduce with two different models and offline transport regression tests.

## 0.6 / Interoperable transport

- Publish language-neutral vectors and an independent second implementation.
- Negotiate profile support via A2A discovery. Preserve native text and
  artifacts, support asynchronous progress and authenticated cancellation.
- Verify signed result bytes across the remote boundary; remove the dependency
  on mock reconstruction before connecting the strict gateway.
- Benchmark the same task with UI, direct API and handoff: compare completion
  quality, p50/p95 time, inference turns, bytes, token use and retries.

## 0.7 / Resumable work

- Versioned context snapshots, explicit deltas, artifact digests, expiry,
  least-privilege grants, revocation and per-peer disclosure checks.
- Resume after both processes restart without duplicate side effects.
  Reject stale decisions and unauthorized artifact access.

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
