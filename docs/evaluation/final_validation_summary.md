# Final Validation Summary — TrustMemory Release Candidate (`integration/final-release`)

Date: 2026-12-27 · Host: Windows 11 AMD64, Python `3.13.5`, SQLite `3.49.1`, Node `v24.4.1`, npm `11.17.0`
Release commit: `ab10234f358c1df85147c5f804bcd29441bf611c` (merge of `origin/feat/ui` `1eff2f2` onto `origin/integration/backend-final-integration` `73a1c98`; zero conflicts, zero whitespace errors)

## Automated Test & Build Runs on `integration/final-release` (`ab10234`)

| Suite / Check | Command | Result | Duration | Exit Code |
| --- | --- | --- | ---: | ---: |
| Transfer & Mode 2 gate | `pytest backend/tests/transfer -ra` | **19 passed**, 1 warning | 12.24s | `0` |
| Orchestration | `pytest backend/tests/orchestration -ra` | **44 passed** | 2.40s | `0` |
| Member 3 verification | `pytest backend/tests/verification -ra` | **69 passed**, 2 warnings | 41.03s | `0` |
| Member 3 evaluation | `pytest backend/tests/evaluation -ra` | **7 passed**, 1 warning | 187.35s | `0` |
| **Complete backend suite** | `pytest backend/tests --tb=short` | **807 passed**, 3 warnings | 371.54s | `0` |
| Frontend unit tests | `node --test frontend/tests/experience/*.test.ts frontend/tests/memory/*.test.ts` | **21 passed**, 0 failed | 0.47s | `0` |
| Frontend production build | `npm --prefix frontend run build` | **Passed** (`tsc -b && vite build`, 84 modules) | 1.61s | `0` |
| Real browser suite (`transfer.browser.mjs`) | Headless Chromium at `320, 390, 768, 1024, 1440, 1920` px | **All 6 widths passed** + 403 error + real isolated curator recovery | — | `0` |
| Live Groq replay UI import | Headless Chromium import of `raw_redacted.json` + `summary.json` | **Passed** (`0` alerts, `0` POSTs, `120B`/`20B`/`9.88x`/`DIRECT TRANSFER`/`withheld`) | — | `0` |
| Clean-clone startup (`--no-hardlinks`, no `.env`) | Uvicorn from temp clone of `integration/final-release` | **`CLEAN_CLONE_OK`** (`61` paths, all `6` `/api/v1/transfer/*` paths) | 12s | `0` |
| 4-part deterministic demo | `python scripts/evidence_bounded_demo.py` | **Passed** (`withdrawn_count=2`, `state=1.0`, `holder=1.0`, `decision=1.0`, `derived_zombie_blocked=true`) | — | `0` |
| 8-scenario `transfer_safety` | `python -m backend.app.evaluation.transfer_safety --output data/evaluation/transfer-safety-final-release-20261227` | **Passed** (`8/8` full, `1` zombie on `ablate_no_lineage_recovery`) | — | `0` |

## 8-Scenario Transfer-Safety Results (`transfer-safety-final-release-20261227`)

| Policy / Ablation | Correct | Beneficial | Harmful | Incompatible | Zombies | Probes | Verif Calls | Elapsed (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `no_sharing` | 5/8 (0.625) | 0 | 0 | 0 | 0 | 0 | 0 | 129.29 |
| `unchecked_sharing` | 2/8 (0.250) | 3 | 3 | 3 | 2 | 0 | 0 | 187.85 |
| `trustmemory_current` | 6/8 (0.750) | 2 | 0 | 0 | 1 | 0 | 8 | 6206.97 |
| **`trustmemory_evidence_bounded`** | **8/8 (1.000)** | **2** | **0** | **0** | **0** | **1** | **8** | **6755.08** |
| `__ablate_no_contract` | 5/8 (0.625) | 0 | 0 | 0 | 0 | 0 | 8 | 6587.16 |
| `__ablate_no_probe_gate` | 7/8 (0.875) | 2 | 0 | 0 | 0 | 0 | 8 | 6418.50 |
| `__ablate_no_lineage_recovery` | 7/8 (0.875) | 2 | 0 | 0 | **1** | 1 | 8 | 6737.37 |

## Separate Benchmarks & Historical Runs

- **Population benchmark (Windows vs. UI author's local macOS run kept separate):** [population_benchmark_comparison.md](population_benchmark_comparison.md).
- **Live Groq cold Mode 2 (`73a1c98`) & replay import:** [live_mode2_transfer_evidence.md](live_mode2_transfer_evidence.md).
- **Prior UI handoff (including Qwen3.5 9B 137.5s live run & 42 responsive checks):** [UI_BACKEND_HANDOFF_REVIEW.md](../integration/UI_BACKEND_HANDOFF_REVIEW.md), [OLLAMA_UI_CHECKPOINT.md](../member3/OLLAMA_UI_CHECKPOINT.md), [GROQ_LIVE_VALIDATION.md](../member3/GROQ_LIVE_VALIDATION.md).

## Honest Scope of Checks Not Re-Executed in This Session

- `contextual-help.browser.mjs` ran through all 6 routes' contextual Help dialogs cleanly at 1440 px, then waited on `/knowledge.html` search results because `vite preview` does not proxy `/api/v1` without the Vite dev server or `page.route`.
- The 12-case Groq-only matrix and fresh 0-episode Groq cold run were not re-executed on `ab10234` (no live Groq key entered in this session); the verified `73a1c98` cold run (`20261226T112934Z`) and prior Groq-only matrix are cited accurately with their exact SHAs.
- Local Ollama `qwen3.5:9b` was not running on this Windows machine (previously verified on the UI author's machine).
