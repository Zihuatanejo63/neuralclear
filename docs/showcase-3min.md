# NeuralClear 3-Minute Developer Showcase

See **why** agents need an HTTP-grade underlying substrate instead of screen polling or repeatedly copying entire chat transcripts and 100+ tool schemas. Everything runs locally on your machine with zero API keys, zero accounts, and zero external network calls.

## Minute 1: Reproduce the 4-Way Inter-Agent Benchmark

```sh
# Optional for 8.5x faster constant-time Ed25519 (falls back cleanly to pure Python if omitted)
pip install cryptography

python3 -B benchmarks/run_four_way_benchmark.py --tasks-per-specialist 3
```

Compare all four architectures executing the **exact same 9-task, 3-specialist workflow** (`research → design → engineering`) with 100 registered tools and a 48 KB multimodal SVG asset:

| Mode | Wire Bytes | Schema/DOM Prompt Bytes | Private Leaks | Settlements | Offline Receipt | Local Wall Time |
| :--- | ---: | ---: | ---: | ---: | :---: | ---: |
| UI / Screen-Polling Loop | 352,350 B | 350,226 B | 0 | 9 | NO | ~50 ms |
| Stateless 100-Tool API | 1,263,663 B | 822,213 B | 18 | 9 | YES | ~50 ms |
| Plain Bilateral A2A | 150,048 B | 270 B | 6 | 3 | NO | ~18 ms |
| **NeuralClear V1.3 Substrate** | **71,365 B (-94.35%)** | **3,740 B (-99.55%)** | **0** | **3 (netted)** | **YES** | **~145 ms** |

## Minute 2: Verify Cross-Language Python ↔ Node.js Parity

```sh
# 23 bilateral handoff conformance vectors
node tests/conformance/handoff_v06_node.mjs --vectors tests/fixtures/handoff_v06.json

# 10 escrow-v1 receipt & meter chain vectors
node sdk_js/neuralclear_v1.mjs --verify-escrow-vectors tests/fixtures/escrow_v1.json

# Full Python + cross-language test suite (183 tests, works with or without cryptography)
python3 -B -m unittest discover -v
```

## Minute 3: Explore the Three Core Substrate Building Blocks

1. **Progressive Disclosure + Real MCP Bridge** (`neuralclear/progressive_discovery.py`, `neuralclear/adapters/mcp.py`): Keep initial capability discovery under ~400 bytes, fetch signed Tier 2 JSON Schemas with `ETag` / `304`, and wrap allowlisted MCP JSON-RPC 2.0 stdio tools behind `DelegationGrant` bounds with stripped child `env`.
2. **Scoped Fan-Out Context Graph** (`neuralclear/shared_context.py`): Store project files once in a crash-durable `SharedContextVault` and hand each specialist a short-lived, revocable `nc-grant:v1` token so confidential fields never leave the caller.
3. **Persistent Keep-Alive SSE + Side-Effect Safety** (`neuralclear/persistent_session.py`, `neuralclear/taint_and_effects.py`): Reuse 1 TCP socket per specialist, send non-destructive mid-flight `steer` updates, gate external mutations behind `EffectPlan → EffectCommitToken` + fault-isolated `SagaCoordinator` rollback, and verify deliveries with deterministic `AcceptanceSpec` predicates before metering.

See [SPEC.md](../SPEC.md) · [ARCHITECTURE.md](../ARCHITECTURE.md) · [Benchmark Details](benchmark-four-way-substrate.md).
