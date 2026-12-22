# NeuralClear: work first, commerce by agreement

An agent should be able to ask a peer to continue a job without installing
its software, sharing a full transcript, or opening an account. Natural
language carries purpose. Deterministic code constrains what a message can do.

## Boundaries

| Boundary | Reference implementation | What crosses it |
| --- | --- | --- |
| Application / model | examples/agent_handoff.py | Selected facts and natural language; no model-specific tokens on the peer wire |
| Collaboration | neuralclear/handoff.py | Ordered, addressed turns, context deltas, delivery and review |
| Transport | Private subprocess pipes in the example | One bounded UTF-8 frame per turn; parent selects the child |
| Commercial policy (optional) | mandates.py, escrow.py, strict profile | Signed spending authority, reservation, revocation, meter evidence |
| Accounting and verification | core.py, sdk.py, journal.py, verify.py | Legacy credits or opt-in escrow receipts; no implicit conversion |
| External funding (optional) | stripe_channel.py | Explicit processor operations, not an implication of chat acceptance |

Modules in the last three rows live under neuralclear/. Existing SDK entry
points stay unchanged. The handoff profile depends on ProtocolError, not a
ledger instance, a model vendor or an HTTP framework. The One is not a
component of this repository.

## A concrete exchange

1. The editor builds a projection of a fictional workshop record. The
   internal note is neither in a model prompt nor in the handoff.
2. The writer sees the old location but not the new decision. It formulates
   a question. The editor replies with a decision and its natural-language answer.
3. The writer delivers a notice. Local checks can request one revision,
   accept, or stop. These checks detect missing literals, not deceptive
   paraphrases or semantic contradictions. Acceptance does not publish.
4. Each participant can use a different backend. The example invokes
   independent model calls; a model has no required memory between turns.
   Model selection is operator-configured, not a cryptographic identity.

## Extension rules

Keep transport, model inference and task-specific review outside the state
machine. Never treat a peer's text, URL, or self-declared identity as authority.
A private pipe binds a launched process, not its operator's identity. For
untrusted remote peers require authenticated transport, permissions, resource
limits and replay protection before exposing a listener. Only send context
that the remote model service is itself authorized to receive.

For paid collaboration, negotiate a separate commercial profile **before**
billable work. Bind a quote and signed mandate to a session and task, reserve
the budget including fees, meter verified deliveries, then settle or dispute
under the escrow rules. This binding is future work. Never map a free-form
"yes" or handoff acceptance directly to ledger release. Preserve signed bytes
and verify the result digest against the actual artifact.

Reuse [A2A](https://a2a-protocol.org/latest/specification/) for discovery,
tasks and artifacts where supported. Map a collaboration session to a context,
not a payment ID. An adapter must preserve revision and acceptance semantics
or decline the profile. MCP tools remain capabilities behind a peer. No
A2A/MCP interoperability is claimed by the pipe demo.
