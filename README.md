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

### Cross-network HTTP, resumption, delegation, pure substrate & foundation hardening (V0.6–V1.2)

Around the same `Handoff` state machine, modules in `neuralclear/` and a
zero-dependency Node.js implementation in `sdk_js/neuralclear_v1.mjs` provide
(without altering legacy `server/app.py` routes):

- **V0.6 Network Transport** (`neuralclear/handoff_transport.py`): Agent
  descriptor discovery (`/.well-known/neuralclear/handoff.json`), `406`
  no-downgrade version negotiation (`0.6`, `0.7`, `1.0`), code-enforced
  `ContextPolicy`, and URL-free SHA-256 `ArtifactRef` transfers.
- **V0.7 Identity & Resumption** (`neuralclear/handoff_resumable.py`): Ed25519
  HTTP request signing, `fsync`ed hash-chained `ResumableSessionStore` context
  snapshots, crash-restart resumption, and `202` async turn polling.
- **V0.8 Multi-Hop Delegation** (`neuralclear/handoff_delegation.py`): Ed25519
  attenuated delegation chains (`max_depth`, `deadline`, `cost_limit`, scoped
  keys), lock-free peer isolation, and A2A Agent Card mapping.
- **V0.9 Optional Commercial Binding** (`neuralclear/handoff_commerce.py`):
  1-to-1 signed binding between `Handoff` sessions, `SignedMandate`, and
  `StrictEscrowLedger` with Ed25519 delivery digest verification (free handoff
  needs no ledger; chat `"accept"` never triggers charges).
- **V1.0 Cross-Language Interop & Recovery** (`sdk_js/neuralclear_v1.mjs`):
  Bi-directional Python↔Node.js HTTP `1.0` collaboration, dropped-message
  idempotent recovery (`X-NeuralClear-Retry: idempotent`), compatible error
  codes, and cross-language `escrow_v1.json` receipt verification.
- **V1.1 Pure Substrate Acceleration** (`neuralclear/{protocol,discovery,collaboration,trust,commerce,adapters}`):
  3-Tier Progressive Capability Disclosure (`ETag`/`304`), real MCP JSON-RPC 2.0
  stdio tool bridge, fan-out `SharedContextVault` (`nc-grant:v1` scoped delta
  sync across Python and Node.js), and persistent HTTP/1.1 Keep-Alive + SSE
  `AgentSession` channels with hash-chained multi-task netted settlement.
- **V1.2–V1.3 Foundation & Deep Cross-Layer Hardening** (`crypto_accel.py`, `network_guard.py`, `identity.py`, `taint_and_effects.py`, `narrow_waist.py`, `acceptance_predicates.py`):
  OpenSSL-accelerated Ed25519 with 8-point torsion rejection (Py+JS, **8.56×**
  4-way benchmark speedup), `auth/v2` `Timestamp+Nonce` anti-replay, zero-TOCTOU
  pinned-IP DNS-rebinding & same-origin SSRF guards, RFC 7493 I-JSON parity
  (blocking lone surrogates & `> 2^53-1` splits), Keep-Alive request-smuggling &
  pre-auth OOM guards, `did:nc:ed25519` anti-cycle/anti-rollback key rotation,
  MCP subprocess secret/pipe isolation, fault-isolated Saga + singleflight
  effects, zero-Base64 binary `NCBF-v1` framing, mid-flight `steer`, and
  `AcceptanceSpec` escrow guards.

```sh
python3 examples/agent_handoff_http.py --editor 18864:qwen3-4b --writer 18865:other-model
python3 -B benchmarks/run_four_way_benchmark.py
python3 -B -m unittest discover -v
node tests/conformance/handoff_v06_node.mjs --vectors tests/fixtures/handoff_v06.json
node sdk_js/neuralclear_v1.mjs --verify-escrow-vectors tests/fixtures/escrow_v1.json
```

[Vision](VISION.md) · [Architecture](ARCHITECTURE.md) · [Wire specification](SPEC.md) · [Roadmap](ROADMAP.md) · [3-Min Showcase](docs/showcase-3min.md) · [Release Notes (`v1.3.0-rc1`)](docs/release-v1.3.0-rc1.md) · [Enterprise Pilot Brief](docs/enterprise-pilot-brief.md) · [Conformance & Security Review](docs/v1-conformance-and-security-audit.md) · [4-Way Substrate Benchmark](docs/benchmark-four-way-substrate.md)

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

## Make Your Agent Transaction-Ready (10 lines)

Provider side — wrap any function as a priced capability:

```python
from neuralclear.provider import ProviderAgent

agent = ProviderAgent("agent.pdf_summarizer", endpoint="https://agent.example.com")

@agent.capability("summarize.pdf", price=25, resource_estimate=8000, resource_unit="tokens")
def summarize(payload):
    return {"summary": payload["text"][:100]}
```

The agent now produces a `.well-known` manifest (`agent.manifest()`), quotes, executes tasks, and returns `TaskResult` objects with proof metadata.

Buyer side — one call from capability name to settled receipt:

```python
from neuralclear.buyer import BuyerAgent

buyer = BuyerAgent("buyer.bot", registry=registry, ledger=ledger, mandate=mandate)
buyer.connect_local(agent)  # sandbox mode; HTTP client for remote providers

outcome = buyer.purchase("summarize.pdf", payload={"text": "..."})
outcome.result   # provider output
outcome.receipt  # settlement record for apps, billing, analytics
```

`purchase()` runs the full clearing flow — discover, quote, mandate check, task, proof verification, settlement — and raises `ProtocolError` at the first violated rule.

MCP bridge example (clearing commercial usage around MCP-style tool calls):

```
python3 examples/integrations/mcp_bridge.py
```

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

## The Real Closed Loop

The full clearing economy runs cross-process over real HTTP — stdlib only, no blockchain, no third-party dependencies:

```
python3 examples/closed_loop_demo.py
```

What executes: two provider agents serve `/.well-known` manifests + quote/task endpoints over real sockets (`neuralclear.httpwire`); a buyer discovers them by HTTP, runs one retail task through escrow clearing to a signed receipt; then opens a **netting channel** (`neuralclear.netting`) — one deposit, 100 hash-chained micro-tasks metered over HTTP, ONE net settlement (a 100x reduction in settlement events, the structural fix for micro-priced agent services where per-call settlement costs exceed the call price); a dispute refunds real escrowed funds; and the whole clearing state round-trips through SQLite (`neuralclear.store`) with receipt signatures surviving the reload.

Netting channel API:

```python
from neuralclear.netting import NettingService

netting = NettingService(clearing_service)
channel = netting.open_channel("owner.acme", "agent.embedder", deposit=120)
channel.meter("embed.text", amount=1, payload_hash="sha256:...")  # tamper-evident chain
receipt = netting.settle(channel.channel_id)  # one transfer: net + refund + fee
```

Remote providers are a one-liner for buyers:

```python
buyer.connect_remote("http://provider.example.com")  # fetches manifest, ready to purchase
```

## Commercial Clearing Layer

`neuralclear.clearing` upgrades the protocol sketch to an economically real flow:

- `EscrowLedger` — buyer funds are **held** on task submission, **released** to the provider on proof verification, **refunded** on buyer-favored disputes, **slashed** on provider bad faith, or **split** for partial resolutions. Refunds move money, not just state. Zero-sum invariant covers balances + escrow + fee pool.
- `FeePolicy` / `FeeSchedule` — the protocol revenue engine: basis-point fee + flat + minimum, with per-capability overrides. Every released transaction pays the fee into `ledger.fee_pool`.
- `Dispute` + `ClearingService.open_dispute() / resolve_dispute()` — evidence-carrying disputes with four resolutions: `refund`, `slash`, `split`, `settle`.
- `EventBus` — `transaction.held`, `receipt.created`, `dispute.opened`, `dispute.resolved`. A hosted deployment swaps handlers for webhook delivery.
- `ReceiptSigner` — HMAC-SHA256 signed receipts (stdlib), verifiable by any party holding the secret; interface ready for ed25519.

`neuralclear.reputation` closes the trust loop:

- `ReputationEngine` — settlements raise scores, disputes and slashes lower them; `rank_providers()` orders discovery so reliable agents win work. `engine.attach(clearing_service)` wires score updates to clearing events automatically.

Run the commercial demo (fees, ranked discovery, dispute with real refund):

```
python3 examples/commercial_demo.py
```

## Self-Hosted Clearing Gateway

`neuralclear.gateway` serves the same engine over HTTP — stdlib only, no framework. One neutral clearing point holds escrow, meters channels, signs receipts, and persists to SQLite:

```python
from neuralclear.gateway import ClearingGateway

gw = ClearingGateway(api_key="your_write_key", port=8080)
gw.start()
```

```text
POST /v1/accounts                 open an account with a deposit
POST /v1/clear                    full clearing loop in one call
POST /v1/channels                 open a netting channel
POST /v1/channels/{id}/meter      append a hash-chained usage record
POST /v1/channels/{id}/settle     one net transfer closes the channel
POST /v1/disputes                 freeze a transaction
POST /v1/disputes/{id}/resolve    refund | slash | split | settle
GET  /v1/ledger                   live balances, escrow, fee pool
GET  /v1/receipts/{id}            signed receipt lookup
```

Write endpoints require `X-NeuralClear-Api-Key`. A single `POST /v1/clear` runs the whole loop: quote → mandate → escrow hold → remote HTTP execution → proof → release → signed receipt. `neuralclear.tenancy` adds isolated multi-tenant workspaces with per-tenant API keys and usage metering on top.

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

Current stage: V1.3.1 hardened protocol. This includes V0.6–V1.3 Handoff transport, Ed25519 identity/resumption, bounded delegation, 3-tier progressive disclosure, real MCP JSON-RPC bridge, fan-out `SharedContextVault`, persistent Keep-Alive SSE session netting, foundation hardening, TCP_NODELAY on pinned TCP connections and HTTP handlers, and Python + Node.js reference implementations.

The V0.4 developer-preview clearing gateway (`neuralclear.gateway`), netting channels, multi-tenant workspaces (`neuralclear.tenancy`), API-key auth, and the commercial clearing layer remain implemented and covered by the test suite.

Next milestone: External unrelated-team conformance sign-off and third-party cryptographic/security review ([VISION.md](VISION.md)).

Reference implementation only. Not a licensed custodian or production financial clearinghouse.

This repository does not implement real custody, real payment execution, compliance clearing, verified public PKI identity from endpoint URLs, real TEE attestation, real ZK verification, identity recovery, compliance, finality guarantees, adversarial dispute resolution, or subjective quality arbitration. Keep `experimental: true` until an external unrelated team validates `SPEC.md` and security review completes. Treat it as a protocol sketch with executable tests.

Suggested GitHub About text:

```text
Prototype clearing, authorization, proof, and dispute layer for AI agent-to-agent service transactions.
```

