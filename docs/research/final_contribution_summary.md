# Final Contribution Summary — Evidence-Bounded Collective Intelligence

## Positioning Against 2025–2026 Literature

TrustMemory does **not** claim global scientific novelty for individual primitives already established in prior work:
- Temporal/graph memory & provenance (MAGE `2608.29678`, Agora `2609.18094`)
- Versioning & rollback (ChronoMem `2607.27773`)
- Revocation enforcement (Revoked but Still Authoritative `2609.08258`)
- Memory poisoning benchmarks (MemSecBench `2607.27080`, MemoryDojo 2026)
- Counterfactual / echo-resistant quorum (C-PAQ, DAI 2026)

See [novelty_positioning.md](novelty_positioning.md) for the full comparison matrix.

## What TrustMemory Actually Implements and Demonstrates

TrustMemory contributes an **integrated, executable, fail-closed pipeline** inside live multi-agent orchestration (`ModeService.run_mode_2`):

1. **Verified Applicability Contracts** — explicit machine-readable validity envelopes separating correctness from performance claims, carrying contraindications, and treating `unknown` as non-compatible (never wildcard).
2. **Two-Stage Gate-Aware Mode 2 Delivery** — bounded Stage-A discovery of cross-agent `VERIFIED` candidates evaluated exclusively by the backend `CounterfactualTransferGate` (Stage B). Rejected lessons never reach `AgentRuntime` or any LLM prompt; Member 2 strict retrieval remains untouched.
3. **Isolated Counterfactual Probing** — near-boundary candidates (`PROBE_REQUIRED`) trigger a disposable-SQLite experiment bound to `(lesson_id, lesson_version, task_fingerprint, workload, engine_version)` and enforced against write-overhead budgets (`1.10x` write-heavy / `1.50x` read-heavy). Single probes never widen the global contract.
4. **Lineage-Complete Recovery** — WAL SQLite sidecar (`<memory_db>.transfer.sqlite3`) tracking `DERIVED_FROM`, `DELIVERED_TO`, and `DECIDED_WITH` edges with cycle-safe BFS cascading revocation, `pending_memory_sync` fail-closed reconciliation, and explicit `state_closure`, `holder_closure`, and `decision_closure` ratios.
5. **Independence-Aware Corroboration** — lineage-deduplicated confirmation preventing copied/echoed LLM claims from counting as independent verification.

## Honest Scope of Claims

- **Strongest empirical claims:** mechanism correctness & ablation sensitivity on the 8-scenario transfer-safety suite (`8/8` vs `6/8` current vs `2/8` unchecked; retrievability-based zombie detection), real zero-false-accept / low-harmful-retrieval safety on the frozen 576-task PS12 benchmark (`0/12` false accept, `0.0–1.5%` vs `69.5%` unchecked harmful retrieval), and live Groq Mode 2 gate authorization & abstention (`DIRECT_TRANSFER` / `ABSTAIN` / `PROBE_REQUIRED` → `ABSTAIN`).
- **Explicit non-claims:** no statistically significant task-success gain over `trustmemory_current` on frozen `ps12_v1`; single live speedups (`13.54x`, `9.06x`, `10.53x`) are not population averages; independent LLM action invention is distinct from shared-memory transfer.
