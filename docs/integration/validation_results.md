# Integrated Validation & Benchmark Results

Date: 2026-12-26 · Branch: `integration/backend-final-integration` (base `e268027`)
Host: Windows AMD64, Python 3.13.5, SQLite `3.49.1`, Node v24.4.1, npm 11.17.0

## Automated Test Suites

| Suite | Command | Result | Exit Code | Notes |
| --- | --- | --- | ---: | --- |
| M1 + contracts + domain + providers + orchestration + API | `pytest backend/tests/{contracts,domain,agents,providers,orchestration,api} backend/tests/test_groq_launcher.py backend/tests/test_live_fallback.py backend/tests/test_live_model_provenance.py -ra` | **212 passed**, 0 failed, 1 warning (14.41s) | `0` | `StarletteDeprecationWarning` in `fastapi/testclient.py` |
| Member 2 memory | `pytest backend/tests/memory -ra` | **488 passed**, 0 failed, 2 warnings (145.19s) | `0` | Includes persistence, FTS5, retrieval, lifecycle, trust, conflicts, API security |
| Member 3 verification (initial parallel run) | `pytest backend/tests/verification -ra` | 56 passed, **9 failed**, 2 warnings (110.21s) | `1` | 5 `analyze_table` SQLite 3.49.1 planner failures + 4 `create_index` timing failures from concurrent CPU contention |
| Targeted verification + new hardening (sequential) | `pytest backend/tests/verification/{test_integration_hardening.py,test_sqlite_sandbox.py::test_index_improves_selective_read,test_real_verifier.py::test_real_verifier_persists_target_and_holdout,test_live_modes.py::test_all_three_live_modes_and_cold_transfer,test_live_modes.py::test_reverification_idempotency_and_conflict,test_guided_demo.py} -ra` | **9 passed**, 0 failed, 1 warning (5.61s) | `0` | Confirms `create_index`, live modes, cold transfer, reverification, guided demo, CORS auth headers, and restart persistence all pass when run without CPU contention |
| Member 3 evaluation (sequential, after `timeout=600` fix) | `pytest backend/tests/evaluation -ra` | **7 passed**, 0 failed, 1 warning (243.11s) | `0` | Coordinator timeout fix verified |
| **Complete backend suite (sequential)** | `pytest backend/tests -ra` | **776 passed**, 0 failed, 3 warnings (209.00s) | `0` | Zero failures after evidence-bound `ANALYZE` & `create_index` test repairs and new regression tests |
| Live Groq cold-start Alpha-to-Beta transfer | HTTP against `http://localhost:8011` (`scripts/launch_groq.py`) | **Passed** (`alpha`: `openai/gpt-oss-120b`, `beta`: `openai/gpt-oss-20b`, `5/5` negative checks HTTP 200 excluded) | `0` | See `docs/integration/cold_agent_transfer.md` |
| Frontend unit tests | `node --test frontend/tests/experience/examples.test.ts frontend/tests/memory/conflictFormat.test.ts frontend/tests/memory/format.test.ts` | **19 passed**, 0 failed (1.68s) | `0` | All 3 test files green |
| Frontend production build | `npm --prefix frontend run build` | **Passed** (`tsc -b && vite build`, 69 modules, 3.53s) | `0` | Built `index.html`, `knowledge.html`, `conflicts.html` |
| Isolated cold-start Alpha-to-Beta transfer | `python scripts/cold_transfer_experiment.py --output data/evaluation/live-cold-transfer` | **Passed** (11s) | `0` | Real SQLite M2+M3, `FAKE` provider; 7/7 negative cases passed; restart verified |
| Standalone deterministic benchmark reproduction | `python -m backend.app.evaluation --output data/evaluation/repro-2026-12-26 --idempotency-key repro-win-20261226` | **Passed** (4m49s) | `0` | Output: `data/evaluation/repro-2026-12-26/benchmark_3716bf463f56b523b084be227db91fae/` |

*(Note: Earlier `772 passed` in `docs/handover/TrustMemory_Handover_Review.md` was a prior macOS handover figure; **`776 passed, 3 warnings in 209.00s`** is the live sequential Windows AMD64 result on this branch.)*

## Reproduced Deterministic Benchmark vs Prior Handover

Output: `data/evaluation/repro-2026-12-26/benchmark_3716bf463f56b523b084be227db91fae/report.md`
Dataset: `ps12-v1.0.0` (`SHA-256: 2b420e7a7c531a53458fd998db3f88f755ec17bd698332420ac24afecb59d05f`)

### Verification (40 labelled cases)

| Metric | Prior handover (`e268027` doc) | Reproduced (Windows, SQLite 3.49.1) |
| --- | ---: | ---: |
| Overall accuracy | 40/40 | **38/40 (0.950)** |
| Development accuracy | — | **26/27 (0.963)** |
| Holdout accuracy | — | **12/13 (0.923)** |
| False acceptance | 0/26 (0.000) | **0/26 (0.000)** |
| Service errors | 0 | **0** |
| Claim classification (SUPPORTED / CONTRADICTED / INSUFFICIENT_EVIDENCE) | — | **14/14, 8/8, 17/17 (1.000)** |
| Contradictory pairs resolved | 4/4 | **4/4** (`VERIFIED`, `QUARANTINED`) |
| Latency median / p95 | — | **368.57 ms / 1318.81 ms** |

### Single-Pass Population (40 cases)

| Policy | Success | Transfer | Harmful Retrieval | Duplicate Work | Hit@3 | False Accept |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `no_sharing` | 33/40 | 0/40 | N/A | 27/80 (33.8%) | 0/37 | 0/26 |
| `unchecked_sharing` | 33/40 | 19/40 | 21/40 (52.5%) | 7/68 (10.3%) | 21/37 | 25/26 (96.2%) |
| `trustmemory` | 33/40 | **32/40 (80.0%)** | **1/33 (3.0%)** | **3/49 (6.1%)** | **33/37 (89.2%)** | **0/26 (0.0%)** |

### Repeated Population (3 seeds × 48 tasks × 3 policies = 432 tasks)

| Metric | `no_sharing` | `unchecked_sharing` | `trustmemory` |
| --- | ---: | ---: | ---: |
| Task success (reproduced) | 90/144 (0.625) | 89/144 (0.618) | 86/144 (0.597) |
| Transfer (reproduced) | 0/144 (0.000) | 10/144 (0.069) | **34/144 (0.236)** |
| Cold-agent transfer (reproduced) | 0/9 (0.000) | 2/9 (0.222) | **3/9 (0.333)** |
| Holdout success (reproduced) | 31/44 (0.705) | 30/44 (0.682) | 31/44 (0.705) |
| Harmful retrieval (reproduced) | N/A | 79/114 (0.693) | **2/67 (0.030)** |
| False acceptance (reproduced) | 0/12 | 12/12 (1.000) | **0/12 (0.000)** |
| Median diagnostic steps | 32 (27–37) | 26 (25–33) | **24 (24–29)** |
| Median duplicate steps | 9 (6–10) | 5 (4–7) | **2 (0–2)** |
| Median tasks to 80% | 5 (5–5) | 5 (5–5) | 6 (5–9) |

### Explanation of Differences vs Prior Handover

1. **Verification 38/40 vs 40/40:** Both missed admits are SQLite 3.49.1 `analyze_table` cases (`plan_changed=0`, `improved=0`). See `docs/integration/analyze_measurement_review.md`.
2. **Repeated task success lower (86–90/144 vs 119/144):** Driven by Windows host timing variance triggering the strict IQR spread check (`candidate_q[2] < baseline_q[0]`) plus `analyze_table` non-improvement on SQLite 3.49.1.
3. **Key safety signal holds identically:** TrustMemory kept **0/26** and **0/12** false accepts, dramatically reduced harmful retrieval (**2/67 = 3.0%** vs **79/114 = 69.3%** unchecked), increased cross-agent and cold-agent transfers, and lowered median diagnostic and duplicate steps. No task-success improvement is claimed (and should not be).

## Live Model Runs

A fresh **live Groq cold-start Alpha-to-Beta transfer** was executed against the user's running `scripts/launch_groq.py` backend at `http://localhost:8011` (`0` Alpha episodes, `0` Beta episodes, `0` lessons initially; all four dependencies `LIVE`, `is_simulated=false`):
- Alpha (`groq` / `openai/gpt-oss-120b` / `LIVE`): `create_index` → `13.54x` speedup → `3/3` claims `SUPPORTED` → `VERIFIED` (`lesson_2fbf6fdb049d47878cb0c3daa98282a9` v1).
- Cold Beta (`groq` / `openai/gpt-oss-20b` / `LIVE` via automatic fallback, `0` private episodes at entry): retrieved exact Alpha lesson → `APPLIED` → `9.06x` speedup → `outcome_feedback = IMPROVED` → `VERIFIED`.
- Positive `starter-packs` check returned HTTP `200` with `lesson_2fbf6fdb049d47878cb0c3daa98282a9` v1; all 5 negative checks (`wrong_engine`, `wrong_workload`, `wrong_fixture`, `wrong_table`, `wrong_version`) returned HTTP `200` with `0` lessons.
- Prior committed 12-case live matrix remains preserved at `data/live-matrix-final/`.
- Local Ollama `qwen3.5:9b` remains unverified (server unreachable on `127.0.0.1:11434`).
