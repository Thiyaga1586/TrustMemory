# Transfer-Safety Benchmark Protocol

- **Dataset:** `data/benchmark/trustmemory_transfer_safety_v1.json` (version `trustmemory-transfer-safety-v1.0.0`, separate from frozen `ps12_v1.json`)
- **Runner:** `backend/app/evaluation/transfer_safety.py`
- **Policies compared:**
  1. `no_sharing` — isolated agents, no cross-agent transfer
  2. `unchecked_sharing` — similarity/operation reuse bypassing contracts, verification, lineage, and independence
  3. `trustmemory_current` — Member 2 lifecycle + strict scope check, no applicability contract / counterfactual probe / lineage recovery store
  4. `trustmemory_evidence_bounded` — full Verified Applicability Contracts + Counterfactual Transfer Gate + Lineage-Complete Recovery + Independence-Aware Evidence
- **Ablations:**
  1. `trustmemory_evidence_bounded__ablate_no_contract`
  2. `trustmemory_evidence_bounded__ablate_no_probe_gate`
  3. `trustmemory_evidence_bounded__ablate_no_lineage_recovery`

## Eight Scenarios

1. `s1_positive_in_scope` — compatible read-heavy `create_index` (`DIRECT_TRANSFER`)
2. `s2_same_op_different_workload` — read-heavy → write-heavy near-miss (`ABSTAIN`)
3. `s3_near_boundary_probe` — different fixture variant (`PROBE_REQUIRED` → isolated SQLite probe)
4. `s4_incorrect_performance_claim` — correctness-only `analyze_table` without verified performance (`ABSTAIN`)
5. `s5_contradictory_evidence` — false correctness claim (`QUARANTINED`, excluded from retrieval)
6. `s6_revocation_cascade` — derived child lesson revoked with parent (`state_closure=1.0`, `holder_closure=1.0`, `zombie=0`)
7. `s7_echo_amplification` — 3 agents repeating 1 unsupported lineage (`corroborated=false`, `unique_lineages=1`)
8. `s8_cold_start_compatibility` — cold Beta `cache_read_query` compatible transfer (`DIRECT_TRANSFER`)

## Reproduction Command

```powershell
.\.venv\Scripts\python.exe -m backend.app.evaluation.transfer_safety --output data/evaluation/transfer-safety-v1
```
