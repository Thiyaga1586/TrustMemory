# Known Limitations & External Blockers

Date: 2026-12-26 · Branch: `integration/backend-final-integration`

## External Blockers (`BLOCKED BY EXTERNAL DEPENDENCY`)

1. **Live Groq API testing (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`):** No `.env` file, `LLM_API_KEY`, or `GROQ_API_KEY` is configured in this environment. The existing `data/live-matrix-final/` results are from the committed Member 3 handover (`e268027`), not re-executed in this run.
2. **Local Ollama `qwen3.5:9b` fallback:** Ollama CLI is installed (`C:\Users\Thiyaga\AppData\Local\Programs\Ollama\ollama.exe`), but the local server at `http://127.0.0.1:11434` was unreachable during audit. No large model download was triggered. Live local 9B inference remains unverified.
3. **Uncommitted `feat/integrated-experience` branch:** Referenced in `docs/handover/TrustMemory_Handover_Review.md`, but absent from fetched GitHub remotes and this local repository. Only committed history up to `e268027` was available.
4. **Optional neural sentence-transformer embeddings:** `SentenceTransformerProvider` (`backend/app/memory/retrieval/embeddings.py`) exists with `local_files_only=True`, but no pretrained checkpoint is installed or validated. Default retrieval uses BM25/FTS5 + the handcrafted `DomainEmbeddingProvider` (`trustmemory-domain-concepts-v1`), **not** a trained neural model.

## Technical Limitations (`IMPLEMENTED WITH DOCUMENTED LIMITATION`)

1. **`analyze_table` on SQLite 3.49.1:** On this Windows host, `ANALYZE` genuinely updates `sqlite_stat1` (`16000 16000` → `16000 16`) and preserves correctness (`correct=1`), but SQLite 3.49.1 still selects `idx_orders_created_at` because of `ORDER BY created_at, id`. Therefore `plan_changed=0`, `improved=0`, and modes honestly return `NEEDS_REVIEW` / `QUARANTINED`. See `docs/integration/analyze_measurement_review.md`.
2. **Host CPU timing sensitivity:** `Sandbox` uses strict IQR separation (`candidate_q[2] < baseline_q[0]`) to avoid false performance approvals. Running multiple pytest suites concurrently can push `create_index` holdout runs into `improved=0`; run SQLite verification suites sequentially.
3. **Write overhead on `fixture_sqlite_orders_v1`:** In the isolated `create_index` diagnostic, `write_overhead_ratio` was `1.976` (target) / `1.619` (holdout) — above the `1.5` safety threshold used only when a lesson explicitly claims `SAFETY`.
4. **Automatic `CONDITIONAL` promotion:** The frozen `VerificationReport` contract has no machine-readable narrowed scope; inconclusive cases conservatively return `NEEDS_REVIEW`.
5. **Controlled SQLite sandbox:** Disposable fixture copies with allow-listed handlers and deadlines; **not** a hardened container for arbitrary hostile code.
6. **Cache invalidation scope:** `ReadCache` invalidation covers the controlled write path (`cache.write(...)`), not arbitrary external database mutations.
7. **Evaluation coordinator timeout:** Increased `.coordinator.sqlite3` lock timeout from `120s` to `600s` in `backend/app/evaluation/service.py` because full 40-case + 432-task reproduction on Windows NTFS exceeds 120s.
8. **Agent enable/disable routes:** `/api/v1/agents/{agent_id}/enable|disable` do not currently invoke `authorize_live_run` (modes, tasks, memory, verification, evaluation, and demo routes do).
9. **No sustained production load / accessibility / multi-browser audit:** Automated tests verify functional behavior and local API correctness; they do not establish production SLOs or long-duration leak-free guarantees.
10. **Runtime evidence directories are git-ignored:** `data/evaluation/` and `data/verification/` are excluded by `.gitignore`. Copy curated evidence summaries under `docs/integration/` or intentionally un-ignore specific reviewed artifacts if sharing via Git.
