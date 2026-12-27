# Validation Results — Evidence-Bounded Collective Intelligence

Date: 2026-12-26 · Branch: `feat/evidence-bounded-transfer` (base: `integration/backend-final-integration` at `2ab3e33331541c1af7dd68b0139c9dd49b0102f7`)
Host: Windows AMD64 (`Windows-11-10.0.26300-SP0`), Python `3.13.5`, SQLite `3.49.1`, Node `v24.4.1`, npm `11.17.0`

## Automated Test Suites (Sequential Runs on `feat/evidence-bounded-transfer`)

| Suite | Command | Result | Exit Code | Notes |
| --- | --- | --- | ---: | --- |
| Transfer-safety suite | `pytest backend/tests/transfer -ra` | **7 passed**, 0 failed, 1 warning (5.30s) | `0` | Covers applicability contracts, unknown-never-wildcard, 3-way gate, isolated probe, lineage cascade, independence deduplication, and `/api/v1/transfer/*` routes |
| Member 3 verification | `pytest backend/tests/verification -ra` | **69 passed**, 0 failed, 2 warnings (28.33s) | `0` | No weakened thresholds; includes evidence-bound `ANALYZE` & integration hardening tests |
| Member 3 evaluation | `pytest backend/tests/evaluation -ra` | **7 passed**, 0 failed, 1 warning (222.01s) | `0` | Sequential run; coordinator timeout `600s` |
| **Complete backend suite** | `pytest backend/tests -ra` | **783 passed**, 0 failed, 3 warnings (220.92s) | `0` | `776` integration baseline + `7` new transfer-safety tests |

*(The 3 warnings in the complete suite are 1 `StarletteDeprecationWarning` from `fastapi/testclient.py` and 2 intentional Pydantic serialization warnings in negative contract-validation tests.)*

## Frontend Checks (Baseline `2ab3e33`; `frontend/` Unchanged on This Branch)

- `node --test frontend/tests/experience/examples.test.ts frontend/tests/memory/conflictFormat.test.ts frontend/tests/memory/format.test.ts`: **19 passed**, 0 failed (1.68s), exit code `0` (verified on base `2ab3e33`).
- `npm --prefix frontend run build`: **Passed** (`tsc -b && vite build`, 69 modules, 3 HTML entry points, 3.53s), exit code `0` (verified on base `2ab3e33`).

## Executable Demonstrations & Benchmarks

| Run | Command | Result | Exit Code | Key Evidence |
| --- | --- | --- | ---: | --- |
| 4-part Evidence-Bounded demo | `python scripts/evidence_bounded_demo.py` | **Passed** | `0` | Part A: `VERIFIED` + contraindications (`workload_is_write_heavy`, `write_overhead_ratio_exceeds_write_heavy_budget:2.022`). Part B: exact `DIRECT_TRANSFER`; holdout `PROBE_REQUIRED` → `DIRECT_TRANSFER` (`probe_cf18574831f14245bbdb`, `4.27x`). Part C: write-heavy near-miss `ABSTAIN`. Part D: `withdrawn_count=2`, `state_closure=1.0`, `holder_closure=1.0`, `decision_closure=1.0`, `derived_zombie_blocked=true`. |
| Transfer-safety benchmark + 3 ablations | `python -m backend.app.evaluation.transfer_safety --output data/evaluation/transfer-safety-v1` | **Passed** | `0` | Dataset SHA-256 `f1dbc22cb18cfe32bc73d9b092cce9727239b55c3e20ca307645a1b6a74e9a47`. `trustmemory_evidence_bounded`: **8/8 (1.000)**, 3 beneficial, 0 harmful, 0 incompatible, 0 zombies, 1 probe, 3335.72 ms. Full comparison in [transfer_safety_results.md](evaluation/transfer_safety_results.md). |
| Live Groq cold-start Alpha-to-Beta transfer (base `2ab3e33`) | HTTP against `http://localhost:8011` (`scripts/launch_groq.py`) | **Passed** | `0` | Alpha (`groq` / `openai/gpt-oss-120b` / `LIVE`): `create_index` → `13.54x`, `3/3` claims `SUPPORTED`, `VERIFIED` (`lesson_2fbf6fdb049d47878cb0c3daa98282a9` v1). Cold Beta (`groq` / `openai/gpt-oss-20b` / `LIVE` via automatic fallback, `0` private episodes): retrieved exact Alpha lesson → `APPLIED` → `9.06x`, `IMPROVED`. 5/5 negative starter-pack checks returned HTTP `200` with `0` lessons. |
| Frozen `ps12-v1.0.0` benchmark reproduction (base `2ab3e33`) | `python -m backend.app.evaluation --output data/evaluation/repro-2026-12-26 --idempotency-key repro-win-20261226` | **Passed** | `0` | Verification: `38/40` (`0/26` false accept; 2 missed admits are SQLite 3.49.1 `analyze_table` non-plan-change cases). Repeated 432-task: `no_sharing` 90/144, `unchecked_sharing` 89/144 (79/114 harmful), `trustmemory` 86/144 (34/144 transfers, 2/67 harmful, 0/12 false accept). See [integration/validation_results.md](integration/validation_results.md) and [integration/benchmark_reconciliation.md](integration/benchmark_reconciliation.md). |

## Verified Boundaries & Safety Guarantees

- **Zero migrations:** Member 2's checksummed SQLite migrations remain untouched. `LineageStore` uses a separate WAL sidecar (`<memory_db_path>.transfer.sqlite3`).
- **No weakened thresholds:** Member 3's verifier thresholds and frozen `data/benchmark/ps12_v1.json` are unchanged.
- **No fake fallback in live mode:** Live Groq runs reported `is_simulated=false` across all four dependencies. Deterministic scripts/benchmarks explicitly declare `live_llm=false`.
- **No secret leakage:** `scripts/launch_groq.py` and `.env` remain local and uncommitted.

## Honest Limitations & External Blockers

1. **Transfer-safety suite sample size:** `trustmemory_transfer_safety_v1` contains 8 deterministic scenarios without live LLM calls; it proves mechanism correctness and ablation sensitivity, not broad statistical superiority.
2. **SQLite host timing sensitivity:** Concurrent test suites can trigger IQR spread failures; sequential runs are required for reproducible timing evidence.
3. **Live `/api/v1/transfer/*` HTTP test on running user server:** The user's pre-existing `http://localhost:8011` instance was started before `transfer.router` was added to `backend/app/main.py`; `/api/v1/transfer/*` routes are verified through FastAPI `TestClient` in `backend/tests/transfer/test_evidence_bounded_transfer.py` and have not been restarted on port `8011` to avoid interrupting the user's credentialed session.
4. **SQLite 3.49.1 `ANALYZE` behavior:** `ANALYZE` refreshes `sqlite_stat1` (`correct=1`) without changing the query plan (`plan_changed=0`, `improved=0`), which honestly leaves performance claims unsupported (`CONTRADICTED`/`NEEDS_REVIEW`).
5. **Local Ollama fallback:** `ollama.exe` is installed, but `127.0.0.1:11434` was unreachable during validation; the third-tier Ollama `qwen3.5:9b` fallback remains unverified.
6. **Prior uncommitted Mac branch:** `feat/integrated-experience` referenced in the handover doc is not present on any remote branch.
