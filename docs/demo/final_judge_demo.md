# Final Judge Demonstration Script (2 minutes 50 seconds)

**Core thesis:** *A lesson being `VERIFIED` does not mean it is universally applicable. It means its claims are supported within a specific evidence boundary.*

> **Label prominently on screen if using Recorded Replay:**
> `RECORDED LIVE GROQ EXPERIMENT` — Run ID `20261226T112934Z`, original backend source SHA `73a1c9811a24e89a32a5d485f08876eded6a37e2` (not executed on the later UI merge commit `fd8b055`).

## Timestamped Recording Script (`2:50`)

| Time | Segment | What to Show on Screen | Spoken Script (concise) |
| --- | --- | --- | --- |
| `0:00–0:20` | **The Problem** | Home / `/?page=transfer` overview | "Blindly sharing an agent's successful fix is dangerous—an index that speeds up read-heavy queries can hurt write-heavy workloads, and revoking a parent leaves derived memories retrievable. TrustMemory makes collective knowledge evidence-bounded." |
| `0:20–0:50` | **Alpha Learns** | Recorded replay — Stage 1 (Alpha) & Knowledge Explorer | "This is a **recorded live Groq experiment** starting from zero episodes and zero lessons. Agent Alpha (`openai/gpt-oss-120b`) runs `create_index` on a read-heavy SQLite fixture. Our independent SQLite verifier tests the claims, Member 2 admits it as `VERIFIED`, and TrustMemory saves a machine-readable `ApplicabilityContract`." |
| `0:50–1:20` | **Cold Beta Learns** | Recorded replay — Stage `Beta applies` | "Now a genuinely cold Agent Beta (`0` private episodes, `openai/gpt-oss-20b` fallback) asks for help through Mode 2. The Evidence-Bounded Transfer Gate returns `DIRECT_TRANSFER`, issues a delivery receipt for exact lesson `lesson_88ec502eaa9843b68be24c0b8f99031e` v1, Beta applies `create_index`, and records `IMPROVED` feedback—`9.88×` measured query speedup on this fixture." |
| `1:20–1:50` | **Unsafe Transfer Blocked** | Recorded replay — Stage `Wrong workload` | "Same operation, same table, same query—but a `WRITE_HEAVY` workload. The gate detects the explicit contraindication, returns `ABSTAIN`, delivers **zero** shared lesson content to Beta's prompt, and attributes **zero** tool actions to that lesson." |
| `1:50–2:15` | **Counterfactual Probe & Recovery** | Holdout probe decision + `scripts/evidence_bounded_demo.py` Part D (or Curator recovery panel) | "On a near-boundary holdout, the gate refuses to guess: it runs an isolated SQLite probe (`3.12×` write overhead > `1.50×` budget) and returns `ABSTAIN`, leaving the global contract unchanged. When source evidence is invalidated, BFS traverses real `DERIVED_FROM` edges, quarantines parent and derived child, invalidates deliveries, reports closure ratios, and blocks zombie retrieval." |
| `2:15–2:40` | **Research & Honest Limits** | Evaluation Center → Population & transfer-safety research | "We report two studies separately. On our 8-scenario mechanism suite, Evidence-Bounded scores `8/8` (`0` harmful, `0` zombies), and ablations show what breaks without contracts (`5/8`), probes (`7/8`), or lineage recovery (`7/8`, `1` zombie). On the frozen 576-task PS12 population benchmark, TrustMemory cuts harmful retrieval dramatically with `0/12` false accepts—while we honestly note no statistically significant task-success advantage over strict current retrieval because strict filters pre-filtered near-misses." |
| `2:40–2:50` | **Closing** | Public GitHub repository (`main`) + TrustMemory title | "TrustMemory — PS12: Evidence-bounded applicability, counterfactual probing, lineage-complete recovery, and echo-resistant corroboration inside live multi-agent orchestration. Thank you." |

## Pre-Recording Checklist

- [ ] **PR #1 merged into `main`** and checkout is on latest `main` (not an older branch).
- [ ] **Repository switched to Public** on GitHub and verified in an incognito browser window.
- [ ] **Backend started cleanly:** `/health` returns HTTP `200`, `/api/v1/dependencies` shows live/configured dependencies, `/api/v1/transfer/decisions` loads.
- [ ] **Frontend started cleanly:** all six areas load with zero console errors; Evaluation Center shows both separate studies.
- [ ] **Replay pair loaded (tracked in Git!):** `Workspace → Inspect knowledge transfer → Recorded replay → Experiment artifacts` with **both** `demo_evidence/live-groq-20261226T112934Z/raw_redacted.json` and `summary.json` (`run_id=20261226T112934Z`, source SHA `73a1c98`).
- [ ] **Replay verified before hitting record:** Alpha (`gpt-oss-120b`), Beta (`gpt-oss-20b`), `lesson_88ec502eaa9843b68be24c0b8f99031e@v1`, `DIRECT TRANSFER`, `9.88×`, `Wrong workload` withheld, `RECORDED` badge visible.
- [ ] **Zero secrets visible:** no `.env`, no API keys, no hidden terminal prompts in frame.
- [ ] **Final video:** `2:00–3:00` duration, uploaded publicly (unlisted/public, accessible without login), and URL added to `README.md`.
