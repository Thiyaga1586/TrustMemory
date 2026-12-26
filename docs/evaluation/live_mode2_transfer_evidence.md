# Live Mode 2 Transfer Evidence (Groq + Real SQLite)

## Completed Live Mode 2 Run (`http://localhost:8011`)

- **Artifact:** `data/evaluation/live-groq-mode2-transfer/summary.json` (git-ignored)
- **Provider / Model:** `groq` / `openai/gpt-oss-20b` (`provider_mode: "LIVE"`, `simulated: false`, `dependencies_simulated: false`)
- **Source Alpha lesson:** `lesson_2fbf6fdb049d47878cb0c3daa98282a9` v1 (`VERIFIED`, persisted `ApplicabilityContract`)
- **Beta initial state on `8011`:** `beta_private_episodes_before: 1` *(NOT a strict zero-episode fresh DB — see disposable `18021` runner below)*

| Experiment | Task | Gate Decision | Delivered to Runtime | Typed Action & Feedback |
| --- | --- | --- | --- | --- |
| **A — Positive** | `fixture_sqlite_orders_v1` (`READ_HEAVY`) | `DIRECT_TRANSFER` (`candidates=2, authorized=2, blocked=0`) | `lesson_2fbf6fdb049d47878cb0c3daa98282a9@v1` (`dlv_0c9c8f4922d64e3282e0`), `lesson_23ba311cdc3844f4a35f1d673aa8a6e7@v1` (`dlv_3935bd926ff24347ac4f`) | `create_index` executed; `outcome_feedback=IMPROVED` linked to `lesson_2fbf6fdb049d47878cb0c3daa98282a9@v1` |
| **B — Write-heavy near-miss** | `fixture_sqlite_write_v1` (`WRITE_HEAVY`) | `ABSTAIN` (`workload_type:read_heavy!=write_heavy`, `contraindication:workload_is_write_heavy`) | **0 lessons delivered** (`retrieved_count=0`, `applied_lesson_id=null`) | No shared lesson applied (`outcome_feedback=null`). *(Groq independently proposed `create_index` from the task text itself — demonstrating withheld shared memory, not LLM inability to invent the action.)* |
| **C — Holdout probe** | `fixture_sqlite_orders_holdout_v1` (`READ_HEAVY`) | `PROBE_REQUIRED` → isolated probe `probe_f481d198c731459b85a6` (`write_overhead=2.08x > 1.50x`) → `ABSTAIN` | **0 lessons delivered** (`retrieved_count=0`, `applied_lesson_id=null`) | `tool_actions=[]`; **`contract_unchanged_after_holdout_probe: true`** |

### Delivery vs. Decision Lineage Reconciliation

In Experiment A, **2** lessons were authorized and delivered (`delivery_receipt` for each), while **1** `DECIDED_WITH` receipt was recorded — **this is exact and intentional**. `AgentRuntime` relied on Alpha's `lesson_2fbf6fdb049d47878cb0c3daa98282a9@v1` as `applied_lesson`, so only that lesson received a `DECIDED_WITH` receipt. `ModeService.run_mode_2` now explicitly logs unused delivered lessons as `lesson_unused:<id>@v<v>:delivery=<dlv_id>:not_applied` so delivery, application, and feedback are never conflated.

## Strict Zero-Episode Fresh-DB Run (`http://localhost:18021`)

Status: **Awaiting local Groq key prompt (cannot be executed by the coding assistant without user credentials).**

Run locally in two terminals:

```powershell
# Terminal 1 (enter your Groq key only in the local secure prompt)
$env:MEMORY_DB_PATH = "data/memory/final_cold_mode2_18021.sqlite3"
.\.venv\Scripts\python.exe scripts/launch_groq.py --port 18021

# Terminal 2
.\.venv\Scripts\python.exe scripts/run_final_cold_groq_mode2.py
```

The runner asserts `alpha_episodes == 0`, `beta_episodes == 0`, and `lessons == 0` via the Memory API before Alpha runs, re-verifies `beta_episodes == 0` immediately before Beta's first run, executes Experiments A, B, and C, and saves redacted artifacts to `data/evaluation/final-live-groq-evidence-bounded/`.
