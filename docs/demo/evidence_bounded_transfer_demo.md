# Judge Demonstration Guide — Evidence-Bounded Collective Intelligence

## 2–3 Minute Demo Sequence

Run the self-contained 4-part demonstration against real SQLite memory, verifier, sandbox, and lineage recovery:

```powershell
.\.venv\Scripts\python.exe scripts/evidence_bounded_demo.py
```

1. **Part A — Learn (Alpha):** Solves `create_index` on read-heavy `fixture_sqlite_orders_v1`. Real SQLite verifier produces evidence; Memory admits `VERIFIED` and issues a machine-readable `ApplicabilityContract` recording `correctness_verified=true`, `performance_improved=true`, and explicit contraindication `workload_is_write_heavy`.
2. **Part B — Transfer & Probe (Cold Beta):**
   - On the exact compatible task (`fixture_sqlite_orders_v1`), the Counterfactual Transfer Gate returns **`DIRECT_TRANSFER`**.
   - On a near-boundary holdout variant (`fixture_sqlite_orders_holdout_v1`), it refuses to guess: returns **`PROBE_REQUIRED`**, executes an isolated disposable-SQLite counterfactual probe, records `probe_id` and speedup, and decides deterministically.
3. **Part C — Reject Tempting Near-Miss (Write-Heavy):** Same operation (`create_index`), same table (`orders`), same query template — **but** `WRITE_HEAVY` workload. Similarity-based memory would transfer it; TrustMemory flags `workload_type:read_heavy!=write_heavy` and `contraindication:workload_is_write_heavy` and returns **`ABSTAIN`**.
4. **Part D — Lineage-Complete Recovery:** Invalidates Alpha's source lesson. BFS traverses the real `DERIVED_FROM` edge, quarantines **both** parent and derived child in Member 2 memory, invalidates agent-held StarterPack deliveries, computes `state_closure`, `holder_closure`, and `decision_closure`, and confirms the derived zombie lesson now returns **`ABSTAIN` (`lesson_revoked`)**.

## Key Differentiator to Highlight

> TrustMemory knows not only what another agent learned — it knows **under what exact evidence boundary** it transfers, **how to probe safely** when uncertain, **when to abstain**, and **how to recover the entire dependent collective state** when source evidence breaks.
