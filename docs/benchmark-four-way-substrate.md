# Four-Way Inter-Agent Collaboration Benchmark (`V1.1` Pure Substrate)

Reproduce locally with zero external dependencies:

```sh
python3 -B benchmarks/run_four_way_benchmark.py --tasks-per-specialist 3
```

## 1. Experimental Workload

All four architectures execute the **exact same 9-task, 3-specialist launch workflow**
(`agent_research` → `agent_design` → `agent_eng`, 3 tasks per specialist) over
real loopback TCP/HTTP servers:

- **Provider directory**: 100 distinct capabilities across 5 domains with full
  input/output JSON Schemas (`~82 KB` raw JSON per full dump).
- **Project state**: 5 structured brief entries (including 2 confidential owner
  entries `owner.private_margin_floor` and `owner.private_bank_account` that
  must NOT reach external specialists) plus a `49,152 B` (`48 KB`) multimodal
  SVG brand kit required only by `agent_design`.

## 2. Measured Results (`tasks_per_specialist = 3`, 9 Total Tasks)

| Architecture Mode | HTTP Reqs | TCP Conns | Total Wire Bytes | Schema / DOM Prompt Bytes | Settlements | Private Leaks | Offline Receipt Verified | Localhost Wall Time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: |
| **Mode 1**: Simulated UI / Screen-Polling Loop | 36 | 36 | 352,350 B | 350,226 B | 9 | 0 | NO | ~51 ms |
| **Mode 2**: Stateless Full-Schema (100 tools) + Full-Context API | 9 | 9 | 1,263,663 B | 822,213 B | 9 | 18 | YES | ~823 ms |
| **Mode 3**: Plain Bilateral A2A (Point-to-Point Context Copies) | 12 | 12 | 150,048 B | 270 B | 3 | 6 | NO | ~19 ms |
| **Mode 4**: NeuralClear Pure Substrate (`Progressive` + `SharedContext` + `Keep-Alive SSE` + `Netting`) | 39 | 7 (`3` session sockets) | **71,365 B** | **3,740 B** | **3** | **0** | **YES** | ~1,234 ms |

### Key Empirical Findings & Honest Engineering Caveats

1. **94.35% Wire Byte Reduction vs. Stateless API & 52.44% vs. Plain A2A**:
   - Mode 2 re-transmits all 100 tool schemas and the 48 KB project bundle on
     every call (`1.26 MB`).
   - Mode 3 copies the 48 KB project bundle 3 separate times (`A → B`, `A → C`,
     `A → D`, `150 KB`).
   - Mode 4 stores the 48 KB SVG once in `SharedContextVault`; only
     `agent_design` pulls that binary asset (`49,152 B` of Mode 4's `71,365 B`
     total!), publishes a compact `design.tokens` delta, and `agent_eng` pulls
     only the authorized delta (`since_revision`) while confidential `owner.private_*`
     keys suffer **zero leaks**.
2. **99.55% Schema Prompt Reduction (`3,740 B` vs. `822,213 B`)**:
   - `ProgressiveCatalog` serves a `< 400 B` Tier 0 card, lightweight Tier 1
     domain matches, and Tier 2 schemas only for the 3 invoked capabilities,
     hitting `HTTP 304 Not Modified` on repeat checks.
3. **Persistent Socket Reuse & Multi-Task Netting**:
   - Across all 9 tasks, `PersistentSessionHTTPServer` accepts exactly **1 TCP
     connection per specialist** (`3` session sockets total), streams real-time
     SSE milestones, and settles **net once per specialist** (`3` hash-chained
     Ed25519 receipts verified offline).
4. **Why Localhost Wall Time Is Higher in Cryptographic Modes (`~1.23 s`)**:
   - This benchmark runs against instant in-memory stub handlers over
     `127.0.0.1` (zero browser rendering delay, zero WAN RTT, zero LLM token
     prefill latency) while executing ~40 RFC 8032 Ed25519 sign/verify
     operations in **pure-Python reference bigint arithmetic** (`neuralclear/ed25519.py`,
     ~25–30 ms per operation).
   - In real cross-network LLM deployments—where prefilling `822 KB` (~205k
     tokens) in Mode 2 or rendering/screenshotting 36 browser steps in Mode 1
     adds **10–60+ seconds** of model/UI latency and native C/Rust/OpenSSL
     Ed25519 takes `< 0.1 ms` per signature—eliminating 94%+ of wire bytes and
     99.5% of schema tokens dominates end-to-end latency and inference cost.
