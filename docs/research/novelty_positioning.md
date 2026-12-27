# Research Positioning & Novelty Analysis

Date: 2026-12-26 · Branch: `feat/evidence-bounded-transfer`

## Core Principle

> A lesson being `VERIFIED` does not mean it is universally applicable. It means its claims are supported within a particular, experimentally established evidence boundary.

TrustMemory **does not** claim to have invented vector retrieval, hypergraphs, provenance, persistent memory, independent verification, versioning, or rollback. Those ideas are well established in the 2025–2026 literature reviewed below.

Our defensible engineering contribution is the **integrated, executable combination** of:
1. **Verified Applicability Contracts** — explicit machine-readable validity envelopes separating correctness from performance claims, where missing/unknown fields never act as wildcards.
2. **Counterfactual Transfer Gate** — a deterministic 3-way decision layer (`DIRECT_TRANSFER` / `PROBE_REQUIRED` / `ABSTAIN`) executing isolated disposable-SQLite probes before trusting near-boundary transfers.
3. **Lineage-Complete Recovery** — real dependency-graph invalidation propagating revocation to derived lessons, agent-held delivery receipts, and dependent decisions with measured **State**, **Holder**, and **Decision** closure.
4. **Independence-Aware Evidence (evaluation helper)** — `assess_evidence_independence` is evaluated in an adversarial echo-amplification scenario (`transfer_safety`); it is not yet enforced inside the live verification admission path.

## Literature Comparison Matrix (Primary 2025–2026 Sources)

| Existing Work | Main Contribution | Memory Representation | Admission Strategy | Applicability / Transfer Checks | Evidence Provenance | Conflict Handling | Revocation / Recovery | Evaluation | Overlap with TrustMemory | Remaining Opportunity |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **MAGE** (`arXiv:2608.29678`, 2026) | Diachronic multimodal hypergraph curation for MAS | Heterogeneous temporal hypergraph (agents, tools, docs, errors, decisions) | Role-aware curation | Boundary/role scoping | Temporal event edges | Graph-level curation | Lifecycle management | Multimodal MAS tasks | Provenance, role-aware retrieval, lifecycle | Executable counterfactual transfer probing in receiving DB environment |
| **Agora** (`arXiv:2609.18094`, 2026) | Git DAG as shared memory for AutoResearch | Append-only DAG of immutable commits | Peer verification & commit lineage | Diversity-aware recommendation | Git commit DAG | Branching/merge | Immutable history | Multi-session research | Lineage, contribution verification | Runtime applicability contracts & automated downstream recovery closure |
| **ChronoMem** (`arXiv:2607.27773`, 2026) | Version control & semantic rollback for LLM memory | Global memory snapshots per write | Hybrid lexical-semantic undo mapping | N/A (user/agent undo) | Snapshot history | Rollback | Post-exposure semantic rollback | Undo/error recovery | Versioning & rollback | Propagating revocation across derived lessons + agent-held copies + decision closure |
| **Revoked but Still Authoritative** (`arXiv:2609.08258`, 2026) | Empirical study of revocation enforcement failures | Agent-memory systems | Retrieval guard | Revocation status check | Revocation tracking | N/A | Retrieval-time guard against stale reuse | Revocation compliance | Retrieval-time blocking of revoked knowledge (zombie memory) | Unifying revocation guard with derived-lesson closure and applicability probing |
| **From Untrusted Input to Trusted Memory** (`arXiv:2606.04329`, 2026) | Taxonomy of 4 write channels & 9 vulnerabilities + MPBench | Persistent LLM memory | Defense against indirect injection | Security focus | Write-channel tracking | N/A | Poisoning mitigation | MPBench | Untrusted-data separation & evidence-gated admission | Scope-conditioned causal transfer safety for benign-but-misapplied optimizations |
| **MemSecBench** (`arXiv:2607.27080`, 2026) | Write–Execute–Forget lifecycle security benchmark | Long-term agent memory | Task-grounded lifecycle audit | Persistence → action tracking | Context lineage (310 cases / 48 contexts) | Selective repair test | Forget/repair evaluation | Lifecycle poisoning | End-to-end persistence → consequence → repair testing | Measuring state, holder, and decision closure on real executable SQLite workloads |
| **MemoryDojo** (Microsoft/RPI, Nov 2026) | Multi-session poisoning benchmark across 5 memory systems | 5 agent memory architectures | Indirect poisoning resilience | Cross-session propagation | 155 long-horizon trajectories | Memory-aware poison | N/A (benchmark) | 4 domains, 5 systems | Multi-session downstream consequence tracking | Benign-context mismatch probing + deterministic recovery |
| **C-PAQ** (DAI 2026, accepted) | Counterfactual provenance-aware quorum | Multi-agent fact verification | Quorum with lineage independence | Counterfactual checks | Independence-aware ancestry | Echo-resistant quorum | N/A | Fact verification | Preventing copied/echoed reports from counting as independent support | Coupling lineage independence with executable DB probes & lifecycle recovery |
| **MultiAgentBench** (ACL 2025) | Evaluating collaboration & competition (MARBLE) | Interactive MAS environments | Milestone KPIs | Topology analysis (star/chain/tree/graph) | Coordination logs | Competition/collaboration | N/A | Multi-agent task suites | Structured MAS evaluation | Transfer-safety metrics (beneficial vs negative transfer, abstention, zombie rate) |
| **LLM Agent Memory Survey** (AACL/IJCNLP 2026) | Unified representation–management taxonomy | Tokens, intermediate reps, parameters | Construction / update / query taxonomy | Framing only | Framing only | Framing only | Framing only | Survey | Conceptual vocabulary | Concrete end-to-end implementation with executable contracts |
| **From Private Experience to Collective State** (2026 preprint) | 89-paper survey (OTGE: Object, Transition, Guarantee, Evaluation) | Collective memory lifecycle | Admission, scoping, propagation, reconciliation | Frames handoff sufficiency | Frames provenance | Reconciliation | Highlights gaps in revocation & recovery closure | Survey | Directly motivates our **state/holder/decision closure** and **handoff sufficiency** metrics | Implementing & measuring all three in an executable SQLite multi-agent runtime |

## What Is Already Established vs. Proposed vs. Demonstrated Here

- **Already in literature:** Hypergraph memory, Git DAG lineage, snapshot rollback, retrieval-time revocation guards, poisoning benchmarks, echo-resistant quorum concepts, OTGE survey taxonomy.
- **Already in TrustMemory (`2ab3e33`):** Alpha/Beta/Gamma runtime, persistent SQLite memory (WAL/FK/FTS5), real SQLite baseline-vs-candidate verifier, durable evidence store, live Groq cold-start transfer (`120b` → `20b`), 776 passing backend tests.
- **Implemented & demonstrated in this branch (`feat/evidence-bounded-transfer`):**
  - `ApplicabilityContract` built from real `EvidenceStore` observations (`unknown` never wildcards).
  - `CounterfactualTransferGate` (`DIRECT_TRANSFER` / `PROBE_REQUIRED` / `ABSTAIN`) with isolated SQLite sandbox probing and persisted `TransferDecisionTrace`.
  - `LineageStore` tracking real `DERIVED_FROM`, `DELIVERED_TO`, and `DECIDED_WITH` edges with BFS cascading revocation and `state_closure`, `holder_closure`, and `decision_closure` metrics.
  - `assess_evidence_independence` rejecting echoed/LLM-only consensus *(implemented as an evaluated mechanism helper in `transfer_safety`; not yet enforced in the live admission path)*.
  - `trustmemory_transfer_safety_v1` benchmark + 3 ablations + 4-part judge demonstration script.

*Note: We explicitly avoid claiming global scientific "first" novelty. The contribution is a grounded, reproducible systems synthesis demonstrated on executable database tasks.*
