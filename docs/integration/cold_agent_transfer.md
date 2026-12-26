# Isolated Cold-Start Alpha-to-Beta Transfer Report

Date: 2026-12-26 · Environment: Windows AMD64, Python 3.13.5, SQLite `3.49.1`

## Script & Output Bundle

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
