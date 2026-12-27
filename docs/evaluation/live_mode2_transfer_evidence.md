# Live Mode 2 Transfer Evidence (Groq + Real SQLite)

## 1. Fresh Zero-Episode Live Groq Mode 2 Run (`http://localhost:18021`)

- **Run ID:** `20261226T112934Z`
- **Source Backend SHA:** `73a1c9811a24e89a32a5d485f08876eded6a37e2`
- **Tracked Public Artifact Pair (clean-clone reproducible, `0` secret/PII hits):**
  - `demo_evidence/live-groq-20261226T112934Z/summary.json` (10,364 bytes)
  - `demo_evidence/live-groq-20261226T112934Z/raw_redacted.json` (115,179 bytes)
  *(Exact copy of `data/evaluation/final-live-groq-evidence-bounded/`; recorded from ancestor backend SHA `73a1c98`, not executed on `main`.)*
- **Initial Database Counts (verified from persistence API):** `alpha_episodes=0`, `beta_episodes=0`, `lessons=0`; `beta_episodes_before_first_run=0`
- **Simulation Flags:** `dependencies_simulated=false`, `provider_mode=LIVE`
- **Alpha Model:** `groq` / `openai/gpt-oss-120b` (`LIVE`)
- **Beta Model:** `groq` / `openai/gpt-oss-20b` (`LIVE`, automatic cloud fallback)
- **Alpha Lesson:** `lesson_88ec502eaa9843b68be24c0b8f99031e` v1 (`VERIFIED`, persisted `ApplicabilityContract`)

| Experiment | Task | Gate Decision | Delivered to Runtime | Outcome & Feedback |
| --- | --- | --- | --- | --- |
| **A — Cold Positive** | `beta_pos_20261226T112934Z` (`fixture_sqlite_orders_v1`, `READ_HEAVY`) | `DIRECT_TRANSFER` → `DIRECT_TRANSFER` | `lesson_88ec502eaa9843b68be24c0b8f99031e@v1` (`dlv_b6022a88c09b4324a18f`) | `IMPROVED`, `speedup=9.88x` (`0.9457ms` → `0.0957ms`), `plan_changed=1.0`, `correct=1.0`, `performance_conclusive=1.0`, `write_overhead_ratio=1.747x` *(direct-transfer path; distinct from probe write-overhead budget)* |
| **B — Write-Heavy Near-Miss** | `beta_wh_20261226T112934Z` (`fixture_sqlite_write_v1`, `WRITE_HEAVY`) | `ABSTAIN` (`workload_type:read_heavy!=write_heavy`, `contraindication:workload_is_write_heavy`) | **0 lessons** (`retrieved_count=0`, `applied_lesson=null`) | `tool_actions=[]` (zero shared lesson content delivered, zero actions executed) |
| **C — Holdout Probe** | `beta_hold_20261226T112934Z` (`fixture_sqlite_orders_holdout_v1`, `READ_HEAVY`) | `PROBE_REQUIRED` → `probe_f0b56892a58e4f35a8b7` (`write_overhead=3.12x > 1.50x`) → `ABSTAIN` | **0 lessons** (`retrieved_count=0`, `applied_lesson=null`) | **`contract_unchanged_after_probe=true`** |

- **Lineage Accounting:** `LINEAGE_DELIVERIES=1`, `LINEAGE_DECISIONS=1`, `DECISIONS_COUNT=3` (exact match between delivery, application, and feedback).
- **Verified UI Replay Import:** Both `raw_redacted.json` and `summary.json` imported cleanly together in headless Chromium (`/?page=transfer` → `Recorded replay` → `Experiment artifacts`) with `0` validation alerts, `0` POST requests, Stage Alpha showing `gpt-oss-120b`, Stage "Beta applies" showing `gpt-oss-20b` / `9.88x` / `DIRECT TRANSFER`, and Stage "Wrong workload" showing withheld status.

## 2. Earlier Live Runs (Preserved Separately)

- **12-case Groq-only matrix (`openai/gpt-oss-120b`, prior to `289379f` gate merge):** [GROQ_LIVE_VALIDATION.md](../member3/GROQ_LIVE_VALIDATION.md).
- **Ollama `qwen3.5:9b` live UI & fallback verification:** [OLLAMA_UI_CHECKPOINT.md](../member3/OLLAMA_UI_CHECKPOINT.md).
- **Earlier `http://localhost:8011` Mode 2 run (`beta_private_episodes_before=1`):** `data/evaluation/live-groq-mode2-transfer/summary.json` (2 deliveries vs 1 `DECIDED_WITH` — reconciled via explicit `lesson_unused` note).
- **Note on final release revision `ab10234`:** The `18021` cold run above validated `73a1c98` (exact backend ancestor before `1726093` added the extra `:PERFORMANCE` claim check). Re-running `scripts/run_final_cold_groq_mode2.py` and `scripts/live_matrix.py --provider-route groq` against `ab10234` requires a local Groq key prompt.
