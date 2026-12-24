# Enterprise Pilot Brief: Multi-Agent Security, Efficiency & Internal Clearing Gateway

> **Commercial Scope Boundary**: This pilot deploys NeuralClear **L1–L4 + internal-credit L5** (`internal chargeback / metering only`) inside a customer's VPC or private cloud. No external customer funds, payment custody, or money transmission is required. External multi-party fiat settlement remains gated behind licensed payment/custody partners (see [custody-boundaries.md](custody-boundaries.md)).

---

## 1. The Enterprise Problem (Why Teams Adopt Now)

Engineering and platform teams running dozens of internal agents across LangGraph, MCP tools, Python, and Node.js services hit four immediate production blockers:

1. **Runaway Token & Context Costs**: Re-sending 100+ tool schemas and full project bundles on every inter-agent hop inflates prompt tokens and latency.
2. **Data Leakage & Prompt Injection Across Departments**: Finance, Legal, and Engineering agents share unstructured context blobs with no code-enforced field-level ACLs or trust-rail separation.
3. **Uncontrolled External Side Effects**: Multi-agent workflows calling write APIs (DNS, DB, ERP, email) lack cryptographic dry-run approval tokens, crash-durable idempotency, and fault-isolated rollback.
4. **No Cross-Team Audit Trail or Cost Attribution**: Teams cannot prove *who authorized what*, *which agent produced which artifact*, or allocate internal compute/API budgets fairly across business units.

## 2. Measurable Value Proposition (Anchored in Repo Benchmarks)

| Enterprise Pain Point | NeuralClear V1.3 Mechanism | Verified Reference Metric |
| :--- | :--- | :--- |
| Tool-schema prompt bloat | 3-Tier Progressive Disclosure + `ETag`/`304` | **-99.55%** schema prompt bytes (`822 KB → 3.7 KB`) |
| Redundant context copying | `SharedContextVault` + `nc-grant:v1` deltas | **-94.35%** total wire bytes vs. stateless API (`-52.44%` vs. A2A) |
| Sensitive field exposure | Code-enforced allowlists + durable `revoked_grants` | **0 leaks** (vs. 18 in stateless / 6 in plain A2A) |
| Unsafe tool execution | `TaintedValue` + `EffectCommitToken` + singleflight Saga | Exact-once execution; fault-isolated reverse rollback |
| Unverified / junk deliveries | `AcceptanceSpec` + Ed25519 delivery digests | Rejects off-schema payloads before metering |
| Cross-dept cost chargeback | `StrictEscrowLedger` netted session receipts | **3** netted hash-chained receipts across **9** tasks |

## 3. Recommended 4-Week Pilot Design (Low Risk, Fast ROI)

- **Target Customer**: AI platform teams or enterprises operating 5–50+ heterogeneous agents (Python/Node.js + MCP servers) with measurable LLM token spend and internal security review requirements.
- **Week 1 — Drop-In Bridge**: Wrap 10–20 existing MCP tools behind `MCPCapabilityBridge` and `ProgressiveCatalog`; measure baseline vs. Tier 0/1/2 prompt-token savings.
- **Week 2 — Scoped Context & Audit**: Move one multi-specialist workflow (e.g., *research → design → engineering*) onto `SharedContextVault` with `nc-grant:v1` least-privilege scopes and durable hash-chained journals.
- **Week 3 — Side-Effect Safety Gate**: Enable `InstructionRailGuard` + two-phase `EffectPlan → EffectCommitToken` + `SagaCoordinator` on 1–2 write capabilities.
- **Week 4 — Internal Chargeback & Readout**: Produce offline-verifiable internal department metering receipts (`neuralclear.verify`), compile measured Token/latency/leak-prevention ROI, and confirm expansion path.

## 4. Production Hardening Roadmap (Open Core → Enterprise Control Plane)

- **Included today in OSS reference repo**: Zero-dependency Python + Node.js protocol engine, `auth/v2` anti-replay, 8-point torsion-hardened Ed25519, pinned-IP SSRF guard, RFC 7493 I-JSON parity, `NCBF-v1` binary framing, and 183 automated tests.
- **Enterprise Control Plane add-ons (commercial tier)**: Multi-replica HA storage backend (PostgreSQL/Raft replacing single-writer POSIX file locks), SSO/RBAC admin UI for `nc-grant:v1` revocation & `did:nc` key lifecycle, centralized SIEM/audit export, and HSM/KMS signer plugins.
