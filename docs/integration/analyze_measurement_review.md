# ANALYZE Measurement & Policy Review

Date: 2026-12-26 · Host: Windows AMD64, Python 3.13.5, SQLite `3.49.1`

## Observed Problem

In the committed live-model matrix (`data/live-matrix-final/summary.json`), all three `analyze_table` runs failed to achieve `VERIFIED`:
- `analyze_table` Mode 1 → `NEEDS_REVIEW` (`correctness`: `SUPPORTED`, `objective_met`: `False`)
- `analyze_table` Mode 2 → `QUARANTINED` (`claim_001` `improved`: `CONTRADICTED`, `claim_002` `correct`: `SUPPORTED`, `claim_003` `scope`: `SUPPORTED`)
- `analyze_table` Mode 3 → `NEEDS_REVIEW` (`correctness`: `SUPPORTED`, `objective_met`: `False`)

The same behavior reproduced on this Windows AMD64 host when running `backend/tests/verification/test_sqlite_sandbox.py::test_analyze_real_stats`.

## Direct Repeated Measurement on SQLite 3.49.1 (5 runs per fixture)

| Fixture | Checksum | Rows | `stats_before` | `stats_after` | `plan_before` | `plan_after` |
| --- | --- | --- | --- | --- | --- | --- |
| `fixture_sqlite_analyze_v1` | `8bd5294253f5` | 16,000 | `idx_orders_created_at: 16000 6`, `idx_orders_existing: 16000 16000` | `idx_orders_created_at: 16000 6`, `idx_orders_existing: 16000 16` | `SEARCH orders USING INDEX idx_orders_created_at (created_at>?)` | `SEARCH orders USING INDEX idx_orders_created_at (created_at>?)` |
| `fixture_sqlite_analyze_holdout_v1` | `b7a1a4293ebe` | 24,000 | `idx_orders_created_at: 24000 8`, `idx_orders_existing: 24000 24000` | `idx_orders_created_at: 24000 8`, `idx_orders_existing: 24000 24` | `SEARCH orders USING INDEX idx_orders_created_at (created_at>?)` | `SEARCH orders USING INDEX idx_orders_created_at (created_at>?)` |

### Timing Spread Across 5 Runs

`fixture_sqlite_analyze_v1`:
| Run | Baseline (ms) | Candidate (ms) | Speedup | `plan_changed` | `stats_changed` | `improved` | `concl` | `correct` | `write_ratio` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 18.4678 | 15.5037 | 1.191x | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 0.707 |
| 2 | 20.1401 | 15.6743 | 1.285x | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 0.783 |
| 3 | 13.1919 | 10.7847 | 1.223x | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 0.769 |
| 4 | 10.8100 | 10.6946 | 1.011x | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 0.835 |
| 5 | 11.5867 | 22.4055 | 0.517x | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 1.096 |

`fixture_sqlite_analyze_holdout_v1`:
| Run | Baseline (ms) | Candidate (ms) | Speedup | `plan_changed` | `stats_changed` | `improved` | `concl` | `correct` | `write_ratio` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 23.9069 | 19.0011 | 1.258x | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 0.599 |
| 2 | 18.8135 | 21.5549 | 0.873x | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 0.532 |
| 3 | 23.9723 | 17.9147 | 1.338x | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 1.253 |
| 4 | 23.7802 | 17.2698 | 1.377x | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 1.604 |
| 5 | 15.4952 | 14.0474 | 1.103x | 0.0 | 1.0 | 0.0 | 1.0 | 1.0 | 1.067 |

## Root Cause (Four Separate Claims)

1. **Statistics refreshed:** **TRUE** (`stats_changed = 1.0` in 10/10 runs; `idx_orders_existing` updated from `16000 16000` → `16000 16` and `24000 24000` → `24000 24`).
2. **Query plan changed:** **FALSE** (`plan_changed = 0.0` in 10/10 runs). On SQLite `3.49.1`, even with accurate statistics, the planner keeps `idx_orders_created_at (created_at>?)` because the query includes `ORDER BY created_at, id`, avoiding a temp B-tree sort.
3. **Query correctness preserved:** **TRUE** (`correct = 1.0` in 10/10 runs).
4. **Query performance improved:** **FALSE** (`improved = 0.0` in 10/10 runs). Speedup swings from `0.517x` to `1.377x` are pure host measurement variance on an unchanged query plan.

## Why Verdicts Diverged by Mode

- **Modes 1 & 3** only submitted a `CORRECTNESS` claim (`SUPPORTED`), so `policy.recommend` returned **`NEEDS_REVIEW`** because `objective_met` remained `False`.
- **Mode 2** ran `ExperienceExtractor`, which automatically emitted a `PERFORMANCE` claim (`claim_001` = `improved`). In `sandbox.py` line 326, `performance_conclusive` evaluates to `1.0` whenever `baseline["plan"] == candidate["plan"]`. Thus `improved = 0.0` + `performance_conclusive = 1.0` marks `claim_001` as **`CONTRADICTED`**, producing **`QUARANTINED`**.

## Policy Decision & Test Alignment

Per non-negotiable engineering rules:
- **Do NOT weaken** verifier thresholds or IQR requirements.
- **Do NOT modify** frozen benchmark fixtures to manufacture a speedup.
- `NEEDS_REVIEW` and `QUARANTINED` are **honest, correct evidence-policy outcomes** on SQLite 3.49.1 when `ANALYZE` refreshes statistics without changing the plan or achieving a verified speedup.
- **Tests aligned to evidence (not hardcoded `VERIFIED`):**
  - `test_sqlite_sandbox.py::test_analyze_real_stats`: asserts `correct == 1`, `stats_changed == 1`, `stats_before != stats_after`, `plan_changed == float(plan_before != plan_after)`, and when `plan_changed == 0`, asserts `improved == 0` and `performance_conclusive == 1.0`.
  - `test_real_verifier.py::test_all_action_families_verify`: asserts `fixture_runs == 2` and evidence persistence; for `analyze_table`, asserts `VERIFIED` only if `performance` claim is `SUPPORTED`, else `QUARANTINED` / `NEEDS_REVIEW`.
  - `test_real_verifier.py::test_analyze_correctness_only_vs_performance_claim`: verifies that a correctness-only `ANALYZE` claim returns `SUPPORTED` while keeping recommendation `NEEDS_REVIEW` when `improved != 1`.
  - `test_live_modes.py::test_each_action_through_each_mode`: checks persisted `SANDBOX_RUN` evidence for `analyze_table` and asserts `VERIFIED` only when `improved == 1` on target and holdout, else `NEEDS_REVIEW` / `QUARANTINED`.
- **Follow-up improvement for a future contract/fixture revision (v2):** add a distinct `STATISTICS_REFRESHED` claim predicate separate from `PERFORMANCE`, and consider an `analyze` fixture/query pair where stale statistics actually flip the plan on SQLite 3.49+.
