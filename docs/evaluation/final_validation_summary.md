# Final Validation Summary — TrustMemory Release Candidate

Date: 2026-12-26 · Host: Windows 11 AMD64, Python `3.13.5`, SQLite `3.49.1`, Node `v24.4.1`, npm `11.17.0`

## Sequential Test Runs on `feat/mode2-evidence-bounded-orchestration`

| Suite / Experiment | Command | Result | Duration | Exit Code |
| --- | --- | --- | ---: | ---: |
| Transfer & Mode 2 gate | `pytest backend/tests/transfer -ra` | **17 passed**, 1 warning | 6.40s | `0` |
| Orchestration | `pytest backend/tests/orchestration -ra` | **44 passed** | 1.53s | `0` |
| Member 3 verification | `pytest backend/tests/verification -ra` | **69 passed**, 2 warnings | 28.72s | `0` |
| Member 3 evaluation | `pytest backend/tests/evaluation -ra` | **7 passed**, 1 warning | 111.91s | `0` |
| **Complete backend — Run #1** | `pytest backend/tests -ra` | **793 passed**, 3 warnings | 181.41s | `0` |
| **Complete backend — Run #2 (consecutive)** | `pytest backend/tests -ra` | **793 passed**, 3 warnings | 181.44s | `0` |
| 4-part deterministic demo | `python scripts/evidence_bounded_demo.py` | **Passed** (`withdrawn_count=2`, `state=1.0`, `holder=1.0`, `decision=1.0`, `derived_zombie_blocked=true`) | — | `0` |
| 8-scenario `transfer_safety` | `python -m backend.app.evaluation.transfer_safety --output data/evaluation/transfer-safety-release-20261226` | **Passed** | — | `0` |

## 8-Scenario Transfer-Safety Results (`transfer-safety-release-20261226`)

| Policy / Ablation | Correct | Beneficial | Harmful | Incompatible | Zombies | Probes | Verif Calls | Elapsed (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `no_sharing` | 5/8 (0.625) | 0 | 0 | 0 | 0 | 0 | 0 | 61.97 |
| `unchecked_sharing` | 2/8 (0.250) | 3 | 3 | 3 | 2 | 0 | 0 | 87.57 |
| `trustmemory_current` | 6/8 (0.750) | 2 | 0 | 0 | 1 | 0 | 8 | 2819.87 |
| **`trustmemory_evidence_bounded`** | **8/8 (1.000)** | **3** | **0** | **0** | **0** | **1** | **8** | **3151.76** |
| `__ablate_no_contract` | 5/8 (0.625) | 0 | 0 | 0 | 0 | 0 | 8 | 3071.48 |
| `__ablate_no_probe_gate` | 7/8 (0.875) | 2 | 0 | 0 | 0 | 0 | 8 | 2907.46 |
| `__ablate_no_lineage_recovery` | 7/8 (0.875) | 2 | 0 | 0 | **1** | 1 | 8 | 3188.68 |

## Separate Benchmarks & Live Evidence

- **Frozen 576-task PS12 population benchmark:** [population_benchmark_comparison.md](population_benchmark_comparison.md) (SHA-256 `2b420e7a7c531a53458fd998db3f88f755ec17bd698332420ac24afecb59d05f`, unchanged).
- **Live Groq Mode 2 Experiments A/B/C (`http://localhost:8011`):** [live_mode2_transfer_evidence.md](live_mode2_transfer_evidence.md).
- **Fresh zero-episode disposable-DB live Groq run (`http://localhost:18021`):** scripted in `scripts/run_final_cold_groq_mode2.py`; awaits local user Groq key prompt in `scripts/launch_groq.py --port 18021`.
- **Frontend:** unchanged on backend release branch (`origin/feat/ui` at `9ca353b` carries parallel UI/Ollama updates); prior verified frontend baseline on `2ab3e33` is `19/19` unit tests and `npm --prefix frontend run build` passed.

## Post-Merge Integration Verification

Recorded directly in the release report after executing `pytest backend/tests -ra` on the merged `integration/backend-final-integration` branch.
