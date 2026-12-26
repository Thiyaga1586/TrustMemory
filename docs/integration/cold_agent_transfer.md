# Cold-Start Alpha-to-Beta Transfer Report

Date: 2026-12-26 · Environment: Windows AMD64, Python 3.13.5, SQLite `3.49.1`

## 1. Live Groq Cold-Start Transfer (`http://localhost:8011`) — PASSED

Executed against the user's running `scripts/launch_groq.py` backend with **all four dependencies `LIVE` (`is_simulated: false`)** and **completely empty initial memory** (`alpha_episodes_before = 0`, `beta_episodes_before = 0`, `lessons_before = 0`).

- Output bundle: `data/evaluation/live-groq-cold-transfer/` (`initial_state.json`, `alpha_run.json`, `beta_starter_pack.json`, `beta_run.json`, `negative_cases.json`, `summary.json`)
- **Alpha (`Mode 2`, `agent_alpha`, `fixture_sqlite_orders_v1`):**
  - HTTP `200`, `COMPLETED` / **`VERIFIED`** (`4053.9 ms`)
  - Provider: **`groq`**, Model: **`openai/gpt-oss-120b`**, Mode: **`LIVE`**, `repair_attempts: 0`, `2` calls
  - Executed `create_index` (`simulated: false`): **`13.54x` speedup** (`1.3842ms` → `0.1022ms`), `correct: 1.0`, `improved: 1.0`, `plan_changed: 1.0`, `write_overhead_ratio: 1.431`
  - Verification: `verification_dd4306baa53e4da1ada337e218e0fc5c` (`is_simulated: false`), **3/3 claims `SUPPORTED`**
  - Admitted lesson: **`lesson_2fbf6fdb049d47878cb0c3daa98282a9` v1**
- **Beta cold-start check:** `beta_episodes_before_beta = 0` (verified via `GET /api/v1/memory/episodes?agent_id=agent_beta`)
- **Beta (`Mode 2`, `agent_beta`, `fixture_sqlite_orders_v1`):**
  - HTTP `200`, `COMPLETED` / **`VERIFIED`** (`5831.3 ms`)
  - Provider: **`groq`**, Model: **`openai/gpt-oss-20b`**, Mode: **`LIVE`**, `repair_attempts: 0`, `2` calls *(demonstrates automatic live `LiveFallbackProvider` failover from `120b` → `20b`!)*
  - Retrieved `starter_pack_agent_beta_f1bf9a83119f2365` (`memory_mode: LIVE`, `is_simulated: false`)
  - `memory_usage.status`: **`APPLIED`** (`retrieved_count: 1`, `applied_lesson_id: lesson_2fbf6fdb049d47878cb0c3daa98282a9`, version `1`)
  - Executed `create_index` (`simulated: false`): **`9.06x` speedup** (`1.6436ms` → `0.1815ms`), `correct: 1.0`, `improved: 1.0`, `plan_changed: 1.0`, `write_overhead_ratio: 2.262`
  - Outcome feedback: **`IMPROVED`** persisted for `lesson_2fbf6fdb049d47878cb0c3daa98282a9`
  - Verification: `verification_6fb3f27eb7374275a9006bc927a8649c` (`is_simulated: false`), **3/3 claims `SUPPORTED`**
- **Positive & Negative `POST /api/v1/memory/starter-packs` checks (all HTTP `200`):**
  - Compatible task: retrieved `lesson_2fbf6fdb049d47878cb0c3daa98282a9` v1 (`VERIFIED`)
  - `wrong_engine` (`POSTGRESQL`): `0` lessons (`excluded: true`)
  - `wrong_workload` (`WRITE_HEAVY`): `0` lessons (`excluded: true`)
  - `wrong_fixture` (`fixture_sqlite_write_v1`): `0` lessons (`excluded: true`)
  - `wrong_table` (`["other_table"]`): `0` lessons (`excluded: true`)
  - `wrong_version` (`3.20.0`): `0` lessons (`excluded: true`)

---

## 2. Offline Isolated Script Run (`scripts/cold_transfer_experiment.py`) — PASSED

- Script: `scripts/cold_transfer_experiment.py`
- Isolated workspace: `data/evaluation/live-cold-transfer/` (fresh `memory.sqlite3` + `evidence.sqlite3`; default `data/memory/` and `data/verification/` untouched)
- Run command:
  ```powershell
  .\.venv\Scripts\python.exe scripts/cold_transfer_experiment.py --output data/evaluation/live-cold-transfer
  ```
- Exit code: **`COLD_TRANSFER_EXIT=0`** (duration ~11s)

## Dependencies Used (Honest Labelling)

| Dependency | Implementation | Mode | Simulated? |
| --- | --- | --- | --- |
| Provider | `FakeProvider` | `FAKE` | **Yes** (no live Groq key configured in this environment) |
| Collective memory | `LiveMemoryAdapter` (`MemoryServices`) | `LIVE` | **No** (real SQLite WAL + FTS5) |
| Verifier | `RealVerifier` (`EvidenceStore`) | `LIVE` | **No** (real baseline/candidate SQLite experiments) |
| Action executor | `Sandbox` | `LIVE` | **No** (real disposable SQLite fixture copies) |

## Observed Transfer Result

- `alpha_status`: `COMPLETED`
- `alpha_lifecycle`: `VERIFIED`
- `beta_private_episodes_at_entry`: `0` (verified directly from persisted `episodes` table)
- `beta_starter_pack_count`: `1`
- `beta_retrieved_exact_alpha_lesson`: `true`
- `beta_memory_usage_status`: `APPLIED`
- `beta_applied_lesson_id`: `lesson_0ddd075038f446b2b9d556c884715f2e`
- `beta_feedback_recorded`: `true`
- `negative_cases_all_passed`: `true` (7/7)
- `restart_persistence_verified`: `true` (re-opened fresh `MemoryServices` and `RealVerifier` instances on the same SQLite files; verified lesson, verification report, evidence records, and owner-scoped Alpha/Beta episodes all survived restart)

## Negative Transfer Results (7/7 Passed)

| Case | Observed Result |
| --- | --- |
| `different_engine` | PASS (`retrieved=0`) |
| `incompatible_version` | PASS (`retrieved=0`) |
| `incompatible_workload` | PASS (`retrieved=0`) |
| `wrong_fixture` | PASS (`retrieved=0`) |
| `wrong_table_context` | PASS (`retrieved=0`) |
| `incompatible_fault_type` | PASS (`retrieved=0`) |
| `contradictory_contribution_quarantined` | PASS (`QUARANTINED`, excluded from StarterPack) |

## Evidence Bundle Files (`data/evaluation/live-cold-transfer/`)

- `initial_state.json`, `alpha_run.json`, `candidate_lesson.json`, `verification_report.json`
- `evidence/*.json` (per-evidence record and full measured payload)
- `memory_admission.json`, `beta_starter_pack.json`, `beta_run.json`, `beta_feedback.json`
- `negative_cases.json`, `summary.json`, `report.md`

## Limitation

Agent reasoning in this run used **`FakeProvider` (`FAKE`)** because no `LLM_API_KEY` was configured in this environment. Memory, SQLite fixture execution, independent verification, evidence storage, lifecycle admission, negative-case exclusion, and restart recovery were all **real (`LIVE`)**. Re-run with `--provider openai_compatible` once live Groq credentials are supplied.
