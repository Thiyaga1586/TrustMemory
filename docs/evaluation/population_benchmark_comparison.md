# Population Benchmark Comparison (Frozen PS12 v1.0.0)

- **Dataset:** `ps12-v1.0.0` (`SHA-256: 2b420e7a7c531a53458fd998db3f88f755ec17bd698332420ac24afecb59d05f`, **unchanged**)
- **Schedule SHA-256:** `737457c057c407cda30f65b5fa4653451c28ed603e79e0624f8c95b7ae062a6d`
- **Seeds:** `[917, 1847, 7103]` · **Tasks/seed/policy:** `48` · **Total executions:** `576` · **Tool budget:** `2`
- **Runner:** [ps12_four_policy_benchmark.py](../../scripts/ps12_four_policy_benchmark.py) (shares `ensure_applicability_contract` and `CounterfactualTransferGate` with Mode 2)
- **Live LLM:** `false` (deterministic SQLite execution on Python `3.13.5`, SQLite `3.49.1`, Windows 11)
- **Counterbalanced order:** `917: [no, unchk, curr, eb]`, `1847: [unchk, curr, eb, no]`, `7103: [curr, eb, no, unchk]`
- **Saved local artifacts:** `data/evaluation/ps12-four-policy-20261226/{report.md,report.json}` (git-ignored)

## Aggregate Results (144 Tasks per Policy)

| Metric | `no_sharing` | `unchecked_sharing` | `trustmemory_current` | `trustmemory_evidence_bounded` |
| --- | ---: | ---: | ---: | ---: |
| Task success | 92/144 (0.639) | 95/144 (0.660) | 94/144 (0.653) | 97/144 (0.674) |
| Beneficial transfer | 0/144 (0.000) | 11/144 (0.076) | **34/144 (0.236)** | 33/144 (0.229) |
| Negative transfer (of retrieved) | N/A | 82/118 (0.695) | **0/69 (0.000)** | 1/67 (0.015) |
| Harmful retrieval (of retrieved) | N/A | 82/118 (0.695) | **0/69 (0.000)** | 1/67 (0.015) |
| Cold-agent success | 7/9 (0.778) | 7/9 (0.778) | **8/9 (0.889)** | 7/9 (0.778) |
| Cold-agent transfer | 0/9 (0.000) | 2/9 (0.222) | **4/9 (0.444)** | 3/9 (0.333) |
| Holdout success | 31/44 (0.705) | 31/44 (0.705) | 31/44 (0.705) | 35/44 (0.795) |
| False acceptance | 0/12 (0.000) | 12/12 (1.000) | **0/12 (0.000)** | **0/12 (0.000)** |
| Abstentions (total) | 0 | 0 | 0 | 0 |
| Duplicate diagnostic steps (median) | 10 | 5 | **1** | 4 |
| Diagnostic steps (median) | 28 | 26 | 25 | **23** |
| Verification calls (total) | 0 | 0 | 36 | 39 |
| Counterfactual probe calls (total) | 0 | 0 | 0 | 0 |
| Median tasks to 80% | 5 | 5 | 5 | 5 |

## Paired Task-Success Comparisons (144 Matched Tasks)

| A vs B | A-only | B-only | Both ok | Both fail | Net (A-B) | Exact McNemar p (approx.) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `trustmemory_evidence_bounded` vs `trustmemory_current` | 9 | 6 | 88 | 41 | +3 | 0.607 (not significant) |
| `trustmemory_evidence_bounded` vs `no_sharing` | 10 | 5 | 87 | 42 | +5 | 0.302 (not significant) |
| `trustmemory_evidence_bounded` vs `unchecked_sharing` | 8 | 6 | 89 | 41 | +2 | 0.791 (not significant) |

## Honest Interpretation

1. **Zero probes, zero abstentions (`DIRECT_TRANSFER: 67`, `PROBE_REQUIRED: 0`, `ABSTAIN: 0`, `no_candidate: 77`):** Member 2's strict retrieval (`strict_eligibility=True`, `check_lesson_scope`) already filtered out mismatched engine, workload, fixture, table, and version candidates *before* the gate ran. This frozen benchmark therefore does **not** exercise near-boundary probing or abstention.
2. **Task-success differences are NOT statistically significant:** The `+3` delta over `trustmemory_current` stems largely from `fixture_sqlite_analyze_holdout_v1` (`0/13` → `4/13`) under Windows SQLite wall-clock variance, not from the new transfer gate.
3. **Single negative transfer (`1/67`):** `seed=7103, step=42, agent_alpha, fixture_sqlite_orders_v1` achieved `3.10x` speedup, `plan_changed=1.0`, `correct=1.0`, `write_overhead_ratio=1.23x`, failing only the strict non-overlapping IQR gate (`performance_conclusive=0.0`).
4. **What IS strongly demonstrated:** Both TrustMemory policies cut **false acceptance** (`0/12` vs `12/12` unchecked), collapse **harmful retrieval** (`0.0–1.5%` vs `69.5%` unchecked), roughly triple **beneficial transfer** (`22.9–23.6%` vs `7.6%` unchecked), and reduce median diagnostic steps (`23–25` vs `28`). Near-boundary probing, contraindication abstention, and lineage recovery are measured separately in the 8-scenario mechanism suite ([transfer_safety_results.md](transfer_safety_results.md)).

## Reproduction Command

```powershell
.\.venv\Scripts\python.exe scripts/ps12_four_policy_benchmark.py --output data/evaluation/ps12-four-policy-repro
```

## Separate Study — UI Author's Local Machine Run (`feat/ui`, macOS)

Kept strictly separate from the Windows study above (`frontend/public/research/population.json`):

- **576 tasks** (`4` policies × `3` seeds × `48` tasks, same frozen `ps12-v1.0.0` dataset).
- **Task success:** `119/144` tied across **all four** policies (`no_sharing`, `unchecked_sharing`, `trustmemory_current`, `trustmemory_evidence_bounded`).
- **Beneficial transfer:** `0/144` no-sharing, `16/144` unchecked, `47/144` for both verified TrustMemory policies.
- **Negative transfer:** `82/132` unchecked, `0/95` for both verified TrustMemory policies.
- **No population-wide task-success advantage** is claimed for the new gate; probe and abstention paths were not exercised by the frozen workload. See [UI_BACKEND_HANDOFF_REVIEW.md](../integration/UI_BACKEND_HANDOFF_REVIEW.md).
