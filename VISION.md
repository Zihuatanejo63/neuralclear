# NeuralClear Vision: The Open Underlying Protocol for the Internet of Agents

> **Mission**: *To enable any agent, anywhere, to discover, communicate, share bounded context, collaborate, and optionally clear value with any other agent—without sharing a vendor, model, or runtime.*

Status: Pure inter-agent infrastructure charter (aligned with `codex-local-rounds-2026-10-22`).

---

## 1. Why Agents Need an HTTP-Grade Underlying Substrate

Today, many agents collaborate by imitating human computer operation (`observe screen → parse DOM/pixels → click/type → wait for render → re-screenshot`), or by forcing humans to manually copy chat logs, re-upload files, and re-explain permissions across isolated AI platforms.

As models grow stronger, natural language and multimodal representations replace brittle prompt DSLs—**intelligence needs fewer rules to express intent, while cross-boundary collaboration still requires strict, deterministic rules for trust and execution**:

| Concern | Governed By | Principle |
| --- | --- | --- |
| Intent, reasoning, decomposition, and creative synthesis | **Agent Models** | *Content may be fluid (natural language, files, code, 3D scenes, or future latent states).* |
| Identity, discovery, session order, context permissions, delegation bounds, delivery evidence, and clearing | **NeuralClear Protocol** | *Authority, boundaries, and state transitions must be deterministic and verified in code.* |

**Strict Scope Boundary (Pure Underlying Infrastructure)**:
NeuralClear is **exclusively** the underlying inter-agent protocol and clearing substrate—analogous to **TCP/IP + HTTP + TLS**, never a consumer AI operating system, browser, or end-user super-app. By refusing to build a competing human-facing entry point, NeuralClear remains strictly vendor-neutral so any personal assistant, enterprise orchestrator, CLI coding agent, or robotics runtime can adopt it as common infrastructure.

---

## 2. Five-Layer Protocol Stack (Modular & Opt-In)

Every layer in NeuralClear is independently usable. Free tasks never touch a ledger; public capability lookups never require heavy ceremony; high-trust or commercial tasks progressively activate cryptographic guards:

```text
                    External Caller / Host Runtimes
        (Personal Agents · Enterprise Gateways · CLI Tools · Robotics)
                                   │
═══════════════════════════════════╪═══════════════════════════════════
  L5  Commerce (Optional)          │  Quote · Hash-Chained Metering ·
                                   │  Session Netting · Escrow · Dispute
───────────────────────────────────┼───────────────────────────────────
  L4  Trust & Authority            │  Ed25519 Identity · ContextGrant ·
                                   │  Delegation Chains · Signed Receipts
───────────────────────────────────┼───────────────────────────────────
  L3  Collaboration                │  Bilateral Handoff · Persistent
                                   │  Sessions · Async/SSE · Fan-Out DAG
───────────────────────────────────┼───────────────────────────────────
  L2  Context & Progressive Schema │  SharedContextVault · SHA-256 Deltas
                                   │  · 3-Tier Progressive Disclosure
───────────────────────────────────┼───────────────────────────────────
  L1  Connectivity & Adapters      │  HTTP Keep-Alive · Stdio Pipes ·
                                   │  A2A Agent Cards · MCP JSON-RPC
═══════════════════════════════════╧═══════════════════════════════════
```

---

## 3. Five Mechanisms That Make Inter-Agent Collaboration Fast

Speed in an agent network comes from eliminating redundant inference, redundant context copies, and redundant handshakes—not from moving a virtual mouse faster:

1. **Native Machine Discovery (`/.well-known/`)**: Every agent endpoint exposes machine-readable descriptors compatible with A2A Agent Cards, declaring endpoints, supported profiles, modalities, auth schemes, and explicit operational limits.
2. **Progressive Capability Disclosure**: Instead of stuffing hundreds of tool schemas into model context before a conversation starts, peers inspect a compact summary (`Tier 0`), match domains in natural language (`Tier 1`), and pull exact input/output schemas (`Tier 2` with `ETag` / `304` caching) only when invoking a specific capability.
3. **Fan-Out Shared Context Graph (`Context → B / C / D`)**: Instead of transmitting the entire project repeatedly to every specialist agent, an orchestrator stores content-addressed project state once in a `SharedContextVault` and issues short-lived, revocable, least-privilege `ContextGrant` tokens (`nc-grant:v1`) so each peer pulls only its authorized keys and incremental `since_revision` deltas.
4. **Persistent Session Channels & Real-Time Streaming**: Peers authenticate and negotiate once, reuse a persistent `AgentSession` across `Task 001 … Task N`, stream live execution milestones over Server-Sent Events (`text/event-stream` with `Last-Event-ID` recovery), and settle accumulated hash-chained usage net once at session close.
5. **Lock-Free Parallel Coordination**: Multi-agent fan-out executes concurrently without holding caller or tenant locks across remote network I/O, isolating slow or failing peers with deterministic timeouts and attenuated `DelegationGrant` chains.

---

## 4. Seven Foundational Capabilities & Five Agnostic Principles

| Capability | Question Answered | NeuralClear Substrate |
| --- | --- | --- |
| **1. Identity** | *Who are you—even after key rotation?* | Self-certifying `did:nc:ed25519` + dual-signed key rotation chains (`public_identity_verified: false` without external PKI) |
| **2. Discovery** | *How do I find and understand you?* | `/.well-known/neuralclear/handoff.json`, A2A Agent Card mapping, and 3-tier progressive disclosure |
| **3. Communication** | *How do we coordinate & steer work?* | `neuralclear-handoff-v1`, Narrow-Waist `CausalEnvelope` (`JSON-UTF8` + zero-Base64 binary `NCBF-v1`), persistent SSE + mid-flight `steer` |
| **4. Context** | *How do we share working state safely?* | `ContextPolicy`, `ArtifactRef`, crash-durable `SharedContextVault` (`nc-grant:v1`), and `TaintedValue` prompt-injection isolation |
| **5. Delegation & Effects** | *What are you authorized to change?* | Attenuated `DelegationGrant` chains, `SpendingMandate`, and two-phase `EffectPlan` → `EffectCommitToken` + `SagaCoordinator` rollback |
| **6. Trust** | *How do we prove & accept what was delivered?* | Ed25519 delivery digests (with 8-point torsion defense), deterministic `AcceptanceSpec` predicates, Merkle proofs, offline verifiers |
| **7. Settlement** | *How do we clear value?* | Optional zero-sum credits, `StrictEscrowLedger` multi-task session netting, and rail adapters (Stripe / x402 ports) |

Every protocol decision is tested against five long-term invariants—*if future models are 100× or 10,000× more capable and exchange multimodal tensors or world-model deltas instead of plain text, does this substrate stay foundational without getting in their way?*
1. **Language & Modality Agnostic**: Human prose, code, JSON, or zero-Base64 binary `NCBF-v1` tensors/meshes/audio share the exact same `CausalEnvelope` semantic digest.
2. **Model Agnostic**: Zero assumptions about model weights, vendors, tokenizers, or hidden chain-of-thought.
3. **Platform Agnostic**: Runs identically over stdio pipes, localhost sockets, enterprise gateways, or SSRF-guarded public HTTP.
4. **Payment Agnostic**: Collaboration works for free with zero ledger; paid flows decouple clearing semantics from specific payment rails.
5. **Intelligence Agnostic**: Protocol code governs identity continuity, taint boundaries, side-effect commit tokens, and cryptographic evidence—never how agents think.

---

## 5. Ecosystem Composition & Ground-Truth Boundaries

- **Compose with open standards**: Interoperate with **A2A** for discovery and task envelopes, bridge **MCP** JSON-RPC servers behind policy-guarded agent capabilities, align with **AP2**-style bounded mandates, and plug into **Stripe / x402** payment rails.
- **Authority lives in code, never in prose**: Peer text enters strictly as `peer_untrusted_data` (`TaintedValue`), URLs and HTTP redirects are blocked against SSRF, and conversational `"accept"` never authorizes external side effects, signs legal agreements, or releases escrow.
- **Honest engineering status**: NeuralClear is an open protocol specification, reference engine (Python + Node.js), and offline verifier—not a licensed custodian, money transmitter, or regulated clearinghouse. Custody and financial compliance belong to licensed partners.
