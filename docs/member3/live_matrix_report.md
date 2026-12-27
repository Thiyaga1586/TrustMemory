# Live model validation

The final 12-case run used the running live Groq backend, real SQLite fixtures and independent verification. Alpha was limited to one action per solve. Existing development memory was retained.

| Action | Mode | Status | Memory status |
|---|---|---|---|
| create_index | mode1 | COMPLETED | VERIFIED |
| create_index | mode2 | COMPLETED | VERIFIED |
| create_index | mode3 | COMPLETED | VERIFIED |
| analyze_table | mode1 | NEEDS_REVIEW | NEEDS_REVIEW |
| analyze_table | mode2 | NEEDS_REVIEW | QUARANTINED |
| analyze_table | mode3 | NEEDS_REVIEW | NEEDS_REVIEW |
| retry_with_backoff | mode1 | COMPLETED | VERIFIED |
| retry_with_backoff | mode2 | COMPLETED | VERIFIED |
| retry_with_backoff | mode3 | COMPLETED | VERIFIED |
| cache_read_query | mode1 | COMPLETED | VERIFIED |
| cache_read_query | mode2 | COMPLETED | VERIFIED |
| cache_read_query | mode3 | COMPLETED | VERIFIED |

All 12 requests returned HTTP 200 with no failure envelope. Nine recommendations were VERIFIED. ANALYZE returned two NEEDS_REVIEW outcomes and one QUARANTINED outcome. These are evidence-policy decisions, not successful performance claims.

The 40-case and 432-task repeated population benchmark is recorded under data/evaluation/benchmark_15c4c6a100fc424681371959da1a3aba. It uses a deterministic planner and actual SQLite execution. It is separate from the live-model matrix.

Controlled benchmark results include 40/40 admission decisions, zero false acceptance out of 26 negative cases, 119/144 repeated population successes in each policy, 47/144 TrustMemory cross-agent transfers, 5/9 cold transfers and zero harmful retrievals out of 95.

Regression suite completed with 772 passed and three warnings.

Live matrix files are under data/live-matrix-final. Test-created lessons remain in the development memory. This is a small integration sample, not an exhaustive model accuracy study.
