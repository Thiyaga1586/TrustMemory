# Final Judge Demonstration Script (2–3 Minutes)

**Core thesis:** *A lesson being `VERIFIED` does not mean it is universally applicable. It means its claims are supported within a specific evidence boundary.*

## Video Recording Guide (2:30 – 2:55)

| Time | Segment | What to Show on Screen | Spoken Script (concise) |
| --- | --- | --- | --- |
| `0:00–0:25` | **Problem** | README / architecture diagram | "In multi-agent systems, agents rediscover fixes—or worse, copy verified fixes into contexts where they break. In TrustMemory, agents may propose knowledge, but only independent SQLite evidence makes it `VERIFIED`—and even then, `VERIFIED` isn't universal." |
| `0:25–0:55` | **1. Learn & Contract (Alpha)** | Run `scripts/evidence_bounded_demo.py` (Part A output) | "Agent Alpha fixes a slow read-heavy lookup with `create_index`. Our real SQLite verifier proves correctness and speedup, Member 2 admits it as `VERIFIED`, and TrustMemory saves a machine-readable `ApplicabilityContract` recording explicit contraindications—like write-heavy overhead." |
| `0:55–1:30` | **2. Transfer Gate & Probe (Beta)** | Part B & Part C output (or live Mode 2 JSON) | "Now cold Beta arrives. On the exact matching task, Mode 2's Evidence-Bounded Transfer Gate returns `DIRECT_TRANSFER`, records a delivery receipt, and feeds Beta the exact lesson version. On a near-boundary holdout, it refuses to guess: it runs an isolated disposable-SQLite counterfactual probe and binds the result to that exact task fingerprint. On a write-heavy near-miss with the same table and query, it returns `ABSTAIN`—zero unsafe lesson content enters Beta's prompt." |
| `1:30–2:00` | **3. Lineage-Complete Recovery** | Part D output (`withdrawn_count=2`, closure ratios) | "When Alpha's source evidence breaks, TrustMemory traverses real `DERIVED_FROM` edges, quarantines parent and derived child in Member 2 memory, invalidates agent-held starter-pack deliveries, reports `state_closure`, `holder_closure`, and `decision_closure`, and blocks the derived zombie from retrieval—even under partial sidecar sync failure." |
| `2:00–2:35` | **4. Honest Evaluation** | Two tables side by side: 8-scenario + 576-task PS12 | "We separate two benchmarks honestly. On our 8-scenario mechanism suite, Evidence-Bounded scores `8/8` with zero harmful transfers and zero zombies, and ablations show what breaks when contracts, probes, or lineage recovery are removed. On the frozen 576-task PS12 population benchmark, TrustMemory cuts harmful retrieval from `69.5%` unchecked to `0–1.5%` with `0/12` false accepts. We don't claim unverified task-success leaps—strict retrieval already filtered near-misses there." |
| `2:35–2:55` | **Close** | Git repo + live transfer evidence summary | "TrustMemory turns isolated agents into an evidence-bounded collective that knows when to transfer, when to probe safely, when to abstain, and how to recover. Thank you." |

## Quick Live Commands Before Recording

```powershell
# 1. Self-contained 4-part deterministic demo (real SQLite memory + verifier + lineage)
.\.venv\Scripts\python.exe scripts/evidence_bounded_demo.py

# 2. Fresh zero-episode live Groq Mode 2 run (enter key ONLY in local secure prompt)
$env:MEMORY_DB_PATH = "data/memory/final_cold_mode2_18021.sqlite3"
.\.venv\Scripts\python.exe scripts/launch_groq.py --port 18021
# (in a second terminal)
.\.venv\Scripts\python.exe scripts/run_final_cold_groq_mode2.py
```

## Anticipated Judge Q&A

- **Is `create_index` blocked on write-heavy tasks because the LLM can't invent it?** No—the gate guarantees zero rejected *shared lesson* content enters Beta's prompt (`retrieved_count=0`). Independent LLM proposals are still validated by the typed action allowlist and verifier.
- **Why not quote `13.54x`/`9.06x` as population speedups?** Those are single live-Groq fixture observations, not population-wide averages.
- **What is the research contribution?** Not graphs, provenance, or rollback individually—the integrated executable combination of applicability contracts, isolated counterfactual probing, lineage-complete recovery, and echo-resistant corroboration inside live Mode 2 orchestration.
