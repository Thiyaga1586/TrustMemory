# Evidence-Bounded Collective Intelligence Architecture

Branch: `feat/evidence-bounded-transfer` (extends `integration/backend-final-integration` at `2ab3e33`)

## Architecture Overview

```text
Alpha / Source Lesson ──► RealVerifier (SQLite Sandbox) ──► EvidenceStore
                                    │
                                    ▼
                        build_applicability_contract()
                        (unknown stays "unknown", separates
                         correctness vs performance claims,
                         records contraindications)
                                    │
                                    ▼
                        LineageStore (SQLite WAL sidecar)
                        - applicability_contracts
                        - lineage_edges (DERIVED_FROM / DELIVERED_TO / DECIDED_WITH)
                        - delivery_receipts / decision_receipts
                        - revoked_lessons / revocation_events
                        - probe_records / transfer_decisions
                                    │
                                    ▼
  Cold Beta Task ──► CounterfactualTransferGate.evaluate()
                     ├─ Revoked or ineligible? ───────────► ABSTAIN (zombie blocked)
                     ├─ Missing contract? ────────────────► ABSTAIN (never wildcard)
                     ├─ Contradicted claim / hard mismatch
                     │  (engine, table, query, workload,
                     │   contraindication)? ──────────────► ABSTAIN
                     ├─ Unknown / out-of-envelope
                     │  (e.g. fixture variant, engine ver)► PROBE_REQUIRED
                     │                                      └─► Isolated SQLite Sandbox Probe
                     │                                          ├─ correct & improved ─► DIRECT_TRANSFER
                     │                                          └─ unsafe/inconclusive ► ABSTAIN
                     └─ All preconditions & evidence match ► DIRECT_TRANSFER
```

## Module Layout (`backend/app/transfer/`)

| Module | Responsibility |
| --- | --- |
| `contracts.py` | Strict Pydantic v2 models (`ApplicabilityContract`, `ContractScope`, `ContractEvidenceSummary`, `TransferDecision`, `TransferDecisionTrace`, `CounterfactualProbeResult`, `LineageEdge`, `RecoveryClosureReport`, `IndependenceAssessment`) |
| `applicability.py` | `build_applicability_contract`, `evaluate_applicability`, `task_fingerprint` |
| `gate.py` | `CounterfactualTransferGate` — deterministic 3-way routing + isolated SQLite sandbox probing |
| `lineage.py` | `LineageStore` — WAL-enabled SQLite sidecar (`<memory_db_path>.transfer.sqlite3`) preserving M2's released migrations untouched |
| `independence.py` | `assess_evidence_independence` — lineage-deduplicated corroboration check |

## HTTP API (`backend/app/api/routes/transfer.py`, prefix `/api/v1/transfer`)

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/v1/transfer/evaluate` | Evaluate applicability contract & run optional isolated counterfactual probe |
| `GET` | `/api/v1/transfer/contracts/{lesson_id}` | Fetch stored `ApplicabilityContract` (`?version=`) |
| `GET` | `/api/v1/transfer/lineage/{lesson_id}` | Inspect real provenance edges, revocations, deliveries, and decisions |
| `POST` | `/api/v1/transfer/revoke` | Execute BFS dependency-closure revocation & return `RecoveryClosureReport` |
| `GET` | `/api/v1/transfer/decisions` | List recent persisted `TransferDecisionTrace` records |

## Zero-Migration Backwards Compatibility

Member 2's released SQLite migrations (Migration 1 & Migration 2, checksummed at startup) are **never altered**. All new tables reside in the additive WAL sidecar `<memory_db_path>.transfer.sqlite3` (mirroring Member 3's existing `reverify.py` and `embeddings.py` convention).
