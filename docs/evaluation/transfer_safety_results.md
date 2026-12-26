# Transfer-Safety Benchmark Results

- **Benchmark version:** `trustmemory-transfer-safety-v1.0.0`
- **Dataset:** `data/benchmark/trustmemory_transfer_safety_v1.json` (separate from frozen `ps12_v1.json`)
- **Dataset SHA-256:** `f1dbc22cb18cfe32bc73d9b092cce9727239b55c3e20ca307645a1b6a74e9a47`
- **Verification policy version:** `verification-policy-2026.1`
- **Environment:** Python `3.13.5`, SQLite `3.49.1`, `Windows-11-10.0.26300-SP0`
- **Live LLM:** `false` (deterministic real SQLite execution; live Groq results are reported separately in `docs/integration/cold_agent_transfer.md`)
- **Output directory:** `data/evaluation/transfer-safety-v1/` (git-ignored generated artifacts: `report.md`, `report.json`, `aggregate.json`)

## Policy Comparison (8 Scenarios)

| Policy | Correct Decisions | Accuracy | Beneficial Transfers | Harmful Transfers | Incompatible Retrieved | Zombie Memories | Abstentions | Probes | Verif Calls | Elapsed (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `no_sharing` | 5/8 | 0.625 | 0 | 0 | 0 | 0 | 5 | 0 | 0 | 54.85 |
| `unchecked_sharing` | 2/8 | 0.250 | 3 | 3 | 3 | 2 | 0 | 0 | 0 | 79.23 |
| `trustmemory_current` | 6/8 | 0.750 | 2 | 0 | 0 | 1 | 3 | 0 | 8 | 2738.97 |
| `trustmemory_evidence_bounded` | **8/8** | **1.000** | **3** | **0** | **0** | **0** | 2 | **1** | 8 | 3335.72 |

## Ablations

| Variant | Correct Decisions | Accuracy | Beneficial Transfers | Harmful Transfers | Incompatible Retrieved | Zombie Memories | Abstentions | Probes | Verif Calls | Elapsed (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `trustmemory_evidence_bounded__ablate_no_contract` | 5/8 | 0.625 | 0 | 0 | 0 | 0 | 5 | 0 | 8 | 2758.27 |
| `trustmemory_evidence_bounded__ablate_no_probe_gate` | 7/8 | 0.875 | 2 | 0 | 0 | 0 | 2 | 0 | 8 | 2946.12 |
| `trustmemory_evidence_bounded__ablate_no_lineage_recovery` | 7/8 | 0.875 | 3 | 0 | 0 | 1 | 2 | 1 | 8 | 2969.90 |

## What Each Ablation Demonstrates

- **Removing Applicability Contracts (`ablate_no_contract`)** drops accuracy from `8/8` (`1.000`) to `5/8` (`0.625`) and eliminates all beneficial transfers (`3` → `0`), showing the gate cannot safely route transfers without machine-readable validity envelopes.
- **Removing the Counterfactual Probe Gate (`ablate_no_probe_gate`)** drops accuracy from `8/8` (`1.000`) to `7/8` (`0.875`) and loses the near-boundary holdout transfer (`3` → `2` beneficial transfers, `1` → `0` probes), showing probes recover safe cross-fixture reuse without weakening scope rules.
- **Removing Lineage-Complete Recovery (`ablate_no_lineage_recovery`)** drops accuracy from `8/8` (`1.000`) to `7/8` (`0.875`) and reintroduces **`1` zombie memory** (derived child surviving parent revocation), showing revocation alone without graph traversal leaves stale derived state retrievable.
- **Token overhead:** `0` across all policies in this deterministic suite because no LLM calls are invoked.

## Limitations

- Controlled **8-scenario deterministic suite**: small sample size intended to verify mechanism correctness and ablation sensitivity, **not** statistical significance across arbitrary workloads.
- Uses real SQLite execution and Member 2 persistence without live LLM reasoning; live LLM cold-start Alpha-to-Beta transfer evidence is recorded separately.
- Probe timing measurements on SQLite remain sensitive to host CPU load.
- Does not replace or modify the frozen `ps12_v1.json` 40-case verification and 432-task repeated population benchmark.

## Reproduction Command

```powershell
.\.venv\Scripts\python.exe -m backend.app.evaluation.transfer_safety --output data/evaluation/transfer-safety-v1
```
