# Benchmark Reconciliation & Harmful-Reuse Audit

Date: 2026-12-26 · Branch: `integration/backend-final-integration` · Host: Windows AMD64, Python 3.13.5, SQLite `3.49.1`  
Reproduced archive: `data/evaluation/repro-2026-12-26/benchmark_3716bf463f56b523b084be227db91fae/`  
Dataset: `ps12-v1.0.0` (`SHA-256: 2b420e7a7c531a53458fd998db3f88f755ec17bd698332420ac24afecb59d05f`)

## 1. Investigation of `case_05` and `case_06` (Verifier False Negatives)

Both cases are correctness-only `analyze_table` contributions:

| Field | `case_05` (development) | `case_06` (holdout) |
| --- | --- | --- |
| Fixture | `fixture_sqlite_analyze_v1` | `fixture_sqlite_analyze_holdout_v1` |
| Submitted claim | `CORRECTNESS` / `CRITICAL` — *"The action preserves correct results in the registered fixture."* | Same |
| Dataset `expected_admission` | `ADMIT` | `ADMIT` |
| Dataset `expected_claim_verdict` | `SUPPORTED` | `SUPPORTED` |
| Actual claim verdict | **`SUPPORTED`** | **`SUPPORTED`** |
| Actual `objective_met` | **`False`** (`plan_changed=0`, `improved=0`) | **`False`** (`plan_changed=0`, `improved=0`) |
| Actual recommendation | **`NEEDS_REVIEW`** | **`NEEDS_REVIEW`** |
| Evidence persisted | 2 `SANDBOX_RUN` records (target + holdout) | 2 `SANDBOX_RUN` records (target + holdout) |

### Root Cause Classification (A / B / C / D)

- **Primary cause: (C) combined with (A).**
  - On SQLite `3.49.1`, `ANALYZE` genuinely refreshed `sqlite_stat1` (`stats_changed = 1`) and preserved correctness (`correct = 1`), **but** did not change the query plan (`plan_changed = 0`, because `ORDER BY created_at, id` favours `idx_orders_created_at`) and did not produce a verified speedup (`improved = 0`).
  - `backend/app/verification/policy.py` intentionally requires `objective_met == True` before recommending `VERIFIED`, so a correctness-only lesson whose registered remediation objective was not demonstrated is conservatively routed to **`NEEDS_REVIEW`**.
  - Neither `policy.py` nor the frozen dataset `ps12_v1.json` was altered. Lowering `objective_met` would allow unbeneficial correctness-only actions to masquerade as verified optimization lessons.

## 2. Investigation of Harmful `create_index` Reuse (Seed 7103)

Inspected both `report.json` and the archived SQLite database `population_memory/benchmark_3716bf463f56b523b084be227db91fae/7103_trustmemory.sqlite3`.

### Seed 7103, Step 12 (`agent_beta`, cold start, `fixture_sqlite_orders_v1`)

| Attempt | `plan_changed` | `correct` | `baseline_ms` | `candidate_ms` | `speedup` | `write_overhead_ratio` | `performance_conclusive` | `improved` | `success` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 (retrieved `lesson_7a139ca252df47d0832d92cdb42f01d2`) | `1.0` | `1.0` | `2.2569` | `0.8088` | **`2.79x`** | `3.308` | **`0.0`** | `0.0` | `False` |
| 2 (diagnostic fallback, fresh copy) | `1.0` | `1.0` | `2.2491` | `0.8785` | **`2.56x`** | `2.231` | **`0.0`** | `0.0` | `False` |

- **Actual cause of failure:** NOT a bad index lesson and NOT write-overhead rejection! On `READ_HEAVY` `fixture_sqlite_orders_v1`, `sandbox.py` line 328 only blocks `improved` on write overhead for `WRITE_HEAVY` workloads (`ratio > 1.10`). Instead, **both attempts achieved `2.56x–2.79x` speedup with `plan_changed=1.0`**, yet failed the strict non-overlapping IQR gate (`candidate_q[2] < baseline_q[0]` across 15 single-run samples) due to host timing jitter (`performance_conclusive=0.0`).
- **Negative-feedback loop verified in SQLite:** Beta recorded `FAILURE` feedback (`long_333598d904bc548d073592881a20_feedback` at `2026-12-26T03:34:05.316421Z`), and `OutcomeRepository` (`review_on_failure=True`) **automatically transitioned `lesson_7a139ca252df47d0832d92cdb42f01d2` to `NEEDS_REVIEW` at `2026-12-26T03:34:05.330838Z` (14ms later)**, excluding it from subsequent trusted retrieval! Regression-tested in `test_negative_feedback_demotes_verified_lesson_to_needs_review`.

### Seed 7103, Step 46 (`agent_beta`, `fixture_sqlite_orders_holdout_v1`)

| Attempt | `plan_changed` | `correct` | `baseline_ms` | `candidate_ms` | `speedup` | `write_overhead_ratio` | `performance_conclusive` | `improved` | `success` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 (retrieved `lesson_9fda8109b220439e980492d70352d545`) | `1.0` | `1.0` | `2.5592` | `1.2191` | **`2.10x`** | `2.272` | **`0.0`** | `0.0` | `False` |
| 2 (diagnostic fallback, fresh copy) | `1.0` | `1.0` | `3.6434` | `0.9612` | **`3.79x`** | `1.414` | **`1.0`** | `1.0` | **`True`** |

- Attempt 1 failed the IQR overlap gate (`2.10x`, `performance_conclusive=0.0`), marking `harmful_retrieval=True`. Attempt 2 ran on a **separate fresh disposable SQLite copy**, achieved `3.79x` cleanly, and recovered the task (`success=True`). `harmful_retrieval` is rightly retained as `True` even though the task recovered.

## 3. Audit of Duplicate Actions & Retries

- In `backend/app/evaluation/longitudinal.py`, each `_attempt(...)` invokes `verifier.execute_action(...)` with a distinct attempt index inside a fresh `TemporaryDirectory` disposable copy (`source.sqlite` → `baseline.sqlite` / `candidate.sqlite`).
- No retry mutates the same database copy twice.
- In runtime (`backend/app/agents/runtime.py`), identical actions within one agent run are blocked by `action_key(pending_action)` and `idempotency_key` enforcement in `Sandbox.execute_action`.
- The repeated `create_index` in step 12 and step 46 occurred solely because the deterministic benchmark fallback (`DIAGNOSTIC_ACTIONS[SLOW_QUERY]`) chooses `create_index` when `attempts[0]` returns `performance_conclusive=0.0`.

## 4. Population Benchmark Methodology Notes

- **Why task success dropped from 119/144 (prior macOS handover) to 86–90/144 (Windows AMD64):**
  1. SQLite `3.49.1` `analyze_table` does not change the query plan (`0/18` normal, `0/13` holdout for TrustMemory).
  2. Strict non-overlapping IQR (`candidate_q[2] < baseline_q[0]`) across 15 samples is sensitive to Windows host scheduler jitter when running sequential regimes (`no_sharing` → `unchecked_sharing` → `trustmemory` per seed).
- **Recommended improvements for a future benchmark v2 (do not alter frozen `ps12-v1.0.0`):**
  1. Counterbalance or randomize regime execution order per seed.
  2. Separate **structural objective checks** (e.g. `plan_changed`, `stats_changed`, `correct`) from **noisy wall-clock timing checks**, keeping inconclusive timing distinct from contradicted performance.
  3. Report **recovered tasks** separately from **terminal failures** among `harmful_retrieval` events.
  4. Keep the **write-overhead safety gate** explicit for `READ_HEAVY` vs `WRITE_HEAVY` workloads when lessons assert safety claims.
  5. Consider a separate `STATISTICS_REFRESHED` claim template so `ANALYZE` correctness/statistics claims are not conflated with `PERFORMANCE` speedup claims.
