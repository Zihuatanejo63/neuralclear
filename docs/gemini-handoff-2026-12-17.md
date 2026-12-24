# NeuralClear Agent Handoff: Gemini Continuation

Updated: 2026-12-17

## What the project is becoming

The user wants NeuralClear to grow from an agent-payment/clearing prototype
into an open, model- and platform-independent foundation for agents to
communicate, hand off context and work together. The user's long-term thesis
is that an AI-native operating system ("The One", explicitly deferred to a
future project) may replace app-centric interaction. People will express
intent to an agent; that agent should find peers and collaborate without
requiring a dedicated app workflow or brittle prompt language.

Natural language should remain a first-class, model-interpreted content
format. Do not impose task-specific machine prompts on capable models.
However, deterministic protocol metadata is still needed for identity,
addressing, session sequencing, context disclosure, permissions, lifecycle,
transport errors and optional commercial accountability. Keep that envelope
minimal, extensible and independent of inference/model vendor. Do not define
how intelligence thinks.

## Current repository evidence

- Current branch at handoff: `codex-local-rounds-2026-10-22`.
- Base commit before V0.5 local work: `54bd57f9db348d3c8b50f4537a1436b96434b460`.
- V0.5 files described below have now been published in this branch. Check
  the branch HEAD on GitHub before relying on that statement.
- Main is a different line. Do not merge/rebase it without explicit user
  decision. Do not assume sibling production-gateway branches are integrated.
- Existing legacy SDK, HTTP sandbox, registry, SQLite, CLI, dashboard,
  credits and opt-in escrow/Stripe code must be preserved. Do not silently
  reinterpret sandbox credits as fiat or describe test-mode Stripe as
  production custody/compliance.

## Completed V0.5 experiment

- `neuralclear/handoff.py`: stdlib-only bilateral turn protocol
  `neuralclear-handoff-v1` with handoff, question, answer, deliver, revise,
  accept and cancel. Bounded UTF-8 JSONL frames, strict peer/session/sequence/
  turn checks, and explicit context strings. Invalid frames are rejected.
- `examples/agent_handoff.py`: two independent processes/models. A local
  Qwen3-4B agent and Codex GPT-6-Luna exchanged a fictional workshop brief.
  The receiver noticed an obsolete room, asked a natural-language question,
  received an update and delivered a corrected notice; the initiator checked
  required fields before accepting.
- One private note was deliberately not included in the selected context.
  This demonstrates explicit projection in the example, not a general
  privacy/security guarantee.
- Model backends remain operator-configured. The Codex adapter needs an
  authenticated supported CLI model; model availability is not guaranteed.
  A loopback Chat Completions server is supported for the other peer.
- `tests/test_handoff.py`: protocol state, invalid/replayed frames and
  two-process flow using stub model responses.
- `SPEC.md`: experimental handoff wire profile.
- `ARCHITECTURE.md`: layer boundaries and safety assumptions.
- `ROADMAP.md`: milestones through independent implementations.
- `README.md`: quickstart and recorded sample exchange.
- Verification at handoff: full pytest suite **145 passed, 252 subtests
  passed** (Python 3.13). This includes existing tests.
- No commit/push occurred before this handoff instruction; publish only the
  specifically scoped files. The user workspace also contains unrelated
  dirty items including `index.html`, `.DS_Store`, `blog/`, `launch/`,
  `preview-active-style.*` and several existing docs. Do not stage, alter,
  or clean those.

## User's product requirements, extracted from the discussion

1. Treat NeuralClear as a possible open foundation for an "Internet of
   Agents", not merely a payment SDK, marketplace, or chat app.
2. Preserve natural language and multimodal artifacts as primary expressive
   content. Stronger future models should understand ordinary human language;
   avoid mandatory prompt DSLs and unnecessary schemas for meaning.
3. Define only the stable interoperability substrate: peer identity/address,
   discovery, communication/session, explicit context handoff, delegated
   authority, task lifecycle, evidence/verification and optional settlement.
4. Be model-, platform-, language-, transport- and payment-rail-agnostic.
   Reuse existing internet infrastructure and interoperate with A2A/MCP/AP2/
   x402 where it fits; do not duplicate them merely to own a protocol.
5. Keep commercial clearing optional. Free collaboration must work without
   a ledger. A chat response or acceptance must never by itself authorize
   spending, release escrow, publish an artifact or perform another
   irreversible action.
6. Context transfer must be explicit, scoped to a recipient, revocable where
   feasible, and avoid leaking private memory or credentials. A receiving
   agent's text and self-asserted identity are untrusted.
7. Let agents ask clarifying questions, revise work, cancel and hand work
   onward. Support asynchronous/long-running tasks and recovery eventually.
8. Build a real cross-network prototype: two agents on separate processes/
   hosts, different models/vendors, natural-language exchange, explicit
   context transfer, work completion and independently checked result.
9. Keep existing clearing/escrow, hash-metering, signed-mandate, receipt and
   independent-verifier work intact and separately testable.
10. Do not claim production custody/compliance, real customer activity,
    unsupported performance gains, or stable third-party interoperability.
    Measure latency, quality, model calls/tokens, bytes and failures before
    making speed claims.
11. The One personal AI OS is a future, separate product; do not start building
    it as part of this NeuralClear task.

## Next task: V0.6 interoperable network transport

Continue from this branch, after inspecting current HEAD/status.

1. Define a minimal transport adapter around the existing handoff state
   machine. Keep the local-pipe demo working. Add an opt-in HTTP transport;
   do not alter legacy `server/app.py` route behavior.
2. Add explicit capability/profile/version negotiation. A peer must decline
   unsupported profile versions without silently downgrading.
3. Add a discoverable agent descriptor that advertises endpoint, supported
   profiles, modalities, authentication requirement and limits. Do not imply
   public identity verification just because an HTTPS URL exists.
4. Expose only the minimum session/frame operations. Apply authentication,
   authorization, payload and rate limits, session expiry, peer binding,
   sequence/replay checks and safe cancellation. No arbitrary tool execution
   or general URL fetch from untrusted messages.
5. Ensure context permissions are checked by code, not by natural-language
   claims. Use references/digests for large artifacts rather than injecting
   all bytes in messages. State the trust model and limitations.
6. Add a two-server/process test that discovers, negotiates, exchanges a
   question/context update/delivery, validates the result, and handles
   unsupported versions, unauthorized context, replay, timeout and cancel.
   Use local stub models in automated tests; do not require API credentials.
7. Add at least one language-neutral conformance vector and validate it from
   an independent implementation (or clearly mark that cross-language
   validation remains pending).
8. Update README, SPEC, ARCHITECTURE and ROADMAP to match actual code.
   Keep the handoff profile experimental until the independent
   implementation/security criteria are met.
9. Run the full test suite, report exact results and any environment skips.
10. Do not change website files, unrelated dirty files, existing Stripe
    evidence or secrets. Do not merge to main, deploy, or claim production
    readiness. Ask before commit/push unless the user separately authorizes.

## Acceptance criteria

- Two distinct agent processes communicate over a network transport using
  ordinary language; the local pipe path remains intact.
- Receiver can request clarification, receive only intentionally shared
  context, deliver a result and be accepted/rejected under explicit rules.
- Unsupported versions, wrong peers/turns, replay, oversized/malformed
  frames and unauthorized context fail closed.
- No handoff action causes a charge or escrow release.
- Existing escrow and commercial tests remain green.
- The spec is sufficient for an independent implementation and includes
  positive and negative vectors; do not claim this criterion met until a
  second implementation actually passes them.
