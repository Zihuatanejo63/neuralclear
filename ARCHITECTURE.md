# NeuralClear: work first, commerce by agreement

An agent should be able to ask a peer to continue a job without installing
its software, sharing a full transcript, or opening an account. Natural
language carries purpose. Deterministic code constrains what a message can do.

## Boundaries

| Boundary | Reference implementation | What crosses it |
| --- | --- | --- |
| Application / model | `examples/agent_handoff.py`, `examples/agent_handoff_http.py` | Selected facts, natural language, and verified artifact digests; no model-specific tokens on the wire |
| Collaboration state | `neuralclear/handoff.py` | Ordered, addressed JSONL turns (`handoff`, `question`, `answer`, `deliver`, `revise`, `accept`, `cancel`) |
| Context & artifact guard | `ContextPolicy`, `ArtifactRef`, `ArtifactStore` in `neuralclear/handoff_transport.py` | Code-enforced per-peer key/artifact allowlists, revocation, inline byte caps, and SHA-256 digest verification |
| Transport (opt-in) | `PipeHandoffTransport`, `HTTPHandoffServer`, `HTTPHandoffClient` in `neuralclear/handoff_transport.py` | Local pipes or peer-authenticated HTTP sessions with discovery and fail-closed version negotiation |
| Commercial policy (optional) | `mandates.py`, `escrow.py`, `strict_escrow.py` | Signed spending authority, reservation, revocation, meter evidence |
| Accounting and verification | `core.py`, `sdk.py`, `journal.py`, `verify.py` | Legacy credits or opt-in escrow receipts; no implicit conversion |
| External funding (optional) | `stripe_channel.py` | Explicit processor operations, never an implication of handoff acceptance |

Existing SDK entry points and legacy `server/app.py` routes stay unchanged.
Both `neuralclear/handoff.py` and `neuralclear/handoff_transport.py` use only
the Python standard library and do not depend on a ledger instance, a model
vendor, or FastAPI. The One personal OS is outside the scope of this repository.

## Concrete exchanges (pipe and HTTP)

1. The editor projects only permitted keys from a fictional workshop record
   via `ContextPolicy`. The private `internal` note is blocked by code and
   never enters a prompt or wire frame, regardless of what the peer asks in
   natural language.
2. In the V0.6 HTTP flow (`examples/agent_handoff_http.py`), the editor
   discovers the writer's descriptor (`GET /.well-known/neuralclear/handoff.json`),
   negotiates `neuralclear-handoff-v1` version `0.6` (`406` on mismatch, no
   silent downgrade), and passes a larger workshop handbook as a URL-free
   content-addressed reference (`nc-artifact:v1:id=...;sha256=...;size=...;type=...`)
   instead of inlining raw bytes into the message.
3. The writer verifies the handbook's SHA-256 digest from an authorized session
   endpoint, spots the outdated room (`B12`), asks a natural-language question,
   receives the updated `C08` decision, and delivers a draft notice. Local
   checks can request one revision, accept, or cancel. Acceptance does not
   publish, create a quote, charge credits, or release escrow.
4. Each participant runs in its own OS process and can invoke a different model
   backend. Model selection is operator-configured, not a cryptographic identity.

## Trust model and extension rules

Keep transport, model inference, and task-specific review outside the turn
state machine. Never treat a peer's text, URL, or self-declared identity as
authority:

- **Discovery is not public PKI**: Reachability of an HTTP or HTTPS endpoint
  does not prove who operates the remote agent (`public_identity_verified: false`).
  Peer Bearer credentials and `RemotePeerConfig` endpoints are bound out of band.
- **Code-enforced permissions**: Context keys and session-scoped artifacts are
  checked deterministically by `ContextPolicy` and `ArtifactStore`. Untrusted
  URLs in `text` or `context` are never fetched, and arbitrary tool execution
  is never exposed on the transport surface.
- **Bounded resources and fail-closed state**: Payload limits, sliding-window
  rate limits, session TTL expiry, turn timeouts, sequence/session replay
  checks, and safe cancellation close or reject invalid turns without mutating
  collaboration state. Sessions in V0.6 are held in memory; crash-resumable
  snapshots belong to V0.7.

For paid collaboration, negotiate a separate commercial profile **before**
billable work. Bind a quote and signed mandate to a session and task, reserve
the budget including fees, meter verified deliveries, then settle or dispute
under the escrow rules (V0.9). Never map a free-form "yes" or handoff
acceptance directly to ledger release.

Reuse [A2A](https://a2a-protocol.org/latest/specification/) for discovery,
tasks, and artifacts where supported, mapping a collaboration session to a
context rather than a payment ID. `neuralclear-handoff-v1` remains
**experimental** until an external independent implementation and security
review validate the specification.
