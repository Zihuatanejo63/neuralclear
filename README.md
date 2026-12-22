# NeuralClear

NeuralClear is an open protocol prototype for agents to **communicate,
hand off work and optionally transact**. Two models can collaborate without
a wallet, a shared chat history or a common model vendor.

## Start with a conversation

Run from the repository root with Python 3.10+ and two running local
Chat Completions servers. Substitute the exact model names reported by each
server. No model, API key, or network service is bundled.

```sh
python3 examples/agent_handoff.py --editor 18864:qwen3-4b --writer 18865:other-model
```

Alternatively, with an authenticated Codex CLI and an available model,
`--writer codex:gpt-6-luna` sends the fictional workshop brief and updates
to that external service and consumes account quota. Use only sample data.
The writer asks for clarification; the editor supplies a changed room and a
requirement. The writer returns a notice. The editor checks the new room,
time, event name, laptop requirement and length, allowing one revision.
Nothing is published or purchased. For an offline test with stub responses:
`python3 -m unittest tests.test_handoff`.

To reproduce the local/cloud experiment, start llama.cpp with your own
Qwen3-4B GGUF in one terminal, then run the last command in a second:

```sh
llama-server -m /path/to/qwen3-4b.gguf --alias qwen3-4b --host 127.0.0.1 --port 18864 -c 4096 -np 1 --reasoning off --no-webui
python3 examples/agent_handoff.py --editor 18864:qwen3-4b --writer codex:gpt-6-luna
```

Observed on 2026-12-17 with those configured models (fictional task,
real inference; wording varies). The program controls turn order and review,
not the wording of the question or the draft:

> Editor: 请先向我核实最新安排，再为学员撰写一条90字以内的活动通知。
>
> Writer: 请问“星港工作坊”周六14:00在B12举办的安排是否仍是最新的？
>
> Editor: “星港工作坊”周六14:00已调整至C08举行，参加者需自带电脑。
>
> Writer: 星港工作坊周六 14:00 在 C08 举行，请参加者自带电脑。

### Cross-network HTTP handoff (V0.6, experimental)

`neuralclear/handoff_transport.py` adds an opt-in, stdlib-only HTTP transport
around the same `Handoff` state machine while leaving legacy `server/app.py`
routes untouched:

```sh
python3 examples/agent_handoff_http.py --editor 18864:qwen3-4b --writer 18865:other-model
```

Two separate processes run authenticated HTTP endpoints, discover
`/.well-known/neuralclear/handoff.json`, negotiate `neuralclear-handoff-v1`
version `0.6` (declining unsupported versions without downgrade), enforce
per-peer `ContextPolicy` permissions in code, and exchange larger attachments
via URL-free SHA-256 `ArtifactRef` digests rather than inline message bytes.
An HTTP or HTTPS endpoint URL does not imply verified public identity; peer
credentials are bound out of band, untrusted URLs in messages are never
fetched, and handoff acceptance never triggers charges or escrow release.

Offline transport and cross-language conformance checks (no API keys required):

```sh
python3 -m unittest tests.test_handoff tests.test_handoff_transport tests.test_handoff_conformance
node tests/conformance/handoff_v06_node.mjs --vectors tests/fixtures/handoff_v06.json
```

[Architecture](ARCHITECTURE.md) · [Wire specification](SPEC.md) · [Roadmap](ROADMAP.md)

## Optional commerce

The commerce layer is a **clearing-semantics engine plus channel adapters**, not a
licensed custodian or compliance clearing service. Custody and compliance must
be provided by licensed partners. See [deployment boundaries](docs/custody-boundaries.md)
and the [2026-10-22 independent-assessment response](docs/protocol-gap-audit.md).

Opt-in `StrictEscrowLedger` adds signed-delivery metering, evidence-bound quorum
decisions and deterministic refunds; it does not prove service quality. Merkle
inclusion proves integrity, not execution. TEE/ZK remain unimplemented.

It standardizes how agents quote, authorize, execute, verify, settle, and dispute service transactions. NeuralClear does not issue money, custody funds, or replace payment rails; it defines the transaction semantics around agent services.

## Why NeuralClear

Agent ecosystems need more than message passing. A buyer agent needs to know:

- which provider can perform a capability
- how the task is priced
- whether it is authorized to spend on behalf of an owner
- what proof level comes with the result
- how balances move after settlement
- how disputes, refunds, slashing, and expiration are represented

NeuralClear is a small Python protocol prototype for those clearing semantics. Actual payment can be handled by adapters such as internal credits, Stripe, stablecoins, x402-style HTTP payment, or other rails.

## Core Flow

```mermaid
flowchart LR
  A["Buyer agent"] -->|QUOTE_REQUESTED| B["Provider agent"]
  B -->|Quote: resource estimate + settlement price| A
  A -->|Mandate check + QUOTE_ACCEPTED| L["NeuralClear ledger"]
  A -->|TASK_SUBMITTED| B
  B -->|TASK_RUNNING / RESULT_DELIVERED| A
  A -->|PROOF_VERIFIED| L
  L -->|SETTLED: sender pays receiver| C["Balances + fee_pool"]
  A -->|DISPUTED| D["Refund / Slash / Settle"]
```

`Transaction.amount > 0` always means `sender` pays `receiver`.

## Quick Run

```bash
python3 examples/demo.py
python3 examples/marketplace/demo_marketplace.py
python3 -m unittest discover
```

The demo prints a `TaskResult` and ledger snapshot. Tests cover payment direction, insufficient credit, zero-sum clearing, registration, discovery, mandate limits, quote expiration, and dispute state transitions.

## HTTP Draft

The draft HTTP surface is in [OPENAPI.yaml](OPENAPI.yaml). A provider can expose a manifest at:

```text
/.well-known/neuralclear/agent.json
```

See [examples/well-known/agent.json](examples/well-known/agent.json) for a concrete manifest.

## Local Sandbox

Install the optional HTTP dependencies:

```bash
python3 -m pip install -e ".[http]"
```

Run the reference server:

```bash
NEURALCLEAR_API_KEY=dev_neuralclear_key \
NEURALCLEAR_DB=./neuralclear-sandbox.db \
uvicorn server.app:app --port 8000
```

Use the CLI from another terminal:

```bash
export NEURALCLEAR_BASE_URL=http://127.0.0.1:8000
export NEURALCLEAR_API_KEY=dev_neuralclear_key

python3 -m client.cli agents list
python3 -m client.cli agents search summarize.pdf
python3 -m client.cli agent register examples/well-known/agent.json
python3 -m client.cli quote request agent.pdf_summarizer summarize.pdf
python3 -m client.cli task submit quote_xxx --text "Summarize this PDF text."
python3 -m client.cli receipts list
python3 -m client.cli balances
```

Protected write endpoints require:

```text
X-NeuralClear-API-Key: dev_neuralclear_key
```

The sandbox dashboard is available at:

```text
http://127.0.0.1:8000/dashboard/agents
http://127.0.0.1:8000/dashboard/transactions
http://127.0.0.1:8000/dashboard/receipts
http://127.0.0.1:8000/dashboard/disputes
http://127.0.0.1:8000/dashboard/balances
```

For local persistence across restarts, set:

```bash
NEURALCLEAR_DB=./neuralclear-sandbox.db uvicorn server.app:app --port 8000
```

Docker Compose is also supported:

```bash
cp .env.example .env
docker compose up --build
```

Developer docs are in [docs/quickstart.md](docs/quickstart.md), [docs/api-reference.md](docs/api-reference.md), and [docs/deployment.md](docs/deployment.md).

## Protocol Objects

`ResourceUnit` measures resources such as tokens, GPU seconds, bandwidth, or storage.

```json
{ "amount": 8000, "unit": "tokens" }
```

`SettlementCredit` is the value used for clearing.

```json
{ "amount": 25, "currency": "CC" }
```

`AgentInfo` advertises identity, endpoint, public key, capabilities, pricing, and reputation. See [examples/agent_manifest.json](examples/agent_manifest.json) and [schemas/agent_manifest.schema.json](schemas/agent_manifest.schema.json).

`SpendingMandate` delegates spending authority from an owner to an agent, bounded by capability, per-task amount, daily amount, expiration, and human-approval threshold. See [examples/spending_mandate.json](examples/spending_mandate.json).

`Quote` binds a provider, capability, resource estimate, settlement price, and expiration. See [examples/quote.json](examples/quote.json).

`Transaction` records sender, receiver, settlement amount, optional fee, capability, quote, and lifecycle state. See [examples/transaction.json](examples/transaction.json).

`TaskResult` returns output, resource usage, settlement amount, and a proof object. See [examples/task_result.json](examples/task_result.json).

## Proof Levels

The current implementation includes `MockProof` for local development only. It is not a real TEE proof.

Supported proof level names:

- `NONE`
- `SIGNED_RESULT`
- `REPRODUCIBLE`
- `TEE_ATTESTATION`
- `ZK_PROOF`

## Relationship To A2A, MCP, AP2, And x402

- A2A lets agents communicate and coordinate. NeuralClear adds quote, mandate, settlement, proof, receipt, dispute, and reputation semantics around commercial service transactions.
- MCP connects models and agents to tools, data, and workflows. NeuralClear can clear commercial usage around MCP-style tool calls.
- AP2-style authorization motivates `SpendingMandate`: an owner can grant bounded spending authority without giving an agent unlimited payment power.
- x402-style payment-gated HTTP can execute machine-native payment. NeuralClear can decide when payment is due and produce the receipt, proof, and dispute record around it.

NeuralClear is intended to compose with these protocols, not replace them.

## Current Status

Current stage: V0.6 experimental cross-network handoff transport (`neuralclear-handoff-v1` @ `0.6`) plus V0.4 clearing sandbox and opt-in `neuralclear-escrow-v1` engine.

Next milestone: V0.7 resumable context snapshots and external independent implementation review.

Prototype only. Not production ready.

This repository does not implement real custody, compliance clearing, verified public PKI identity from endpoint URLs, real TEE attestation, real ZK verification, identity recovery, finality guarantees, or subjective quality arbitration. Treat the handoff profile as experimental until an external independent implementation passes the conformance vectors and security review completes.

Suggested GitHub About text:

```text
Prototype clearing, authorization, proof, and dispute layer for AI agent-to-agent service transactions.
```
