# Three-Member Implementation Inventory

Verified directly against `integration/backend-final-integration` (base `e268027`).

| Area | Owner | Primary Implementation | Boundary / Consumer | Real vs Simulated | Tests | Integration State |
| --- | --- | --- | --- | --- | --- | --- |
| Agent profiles | M1 | `backend/app/agents/profiles.py`, `registry.py` | `AgentRuntime`, `/api/v1/agents` | Real | `backend/tests/agents/test_agents.py` | IMPLEMENTED AND VERIFIED |
| Agent runtime | M1 | `backend/app/agents/runtime.py`, `safety.py`, `trace_builder.py` | `ModeService` | Real runtime (provider selectable `FAKE`/`LIVE`) | `backend/tests/agents/test_agents.py` | IMPLEMENTED AND VERIFIED |
| Provider abstraction | M1 + M3 | `backend/app/providers/{factory,llm_provider,fallback,fake_provider}.py` | `AgentRuntime` via `ProviderPort` | `FakeProvider` (simulated) / `OpenAICompatibleProvider` + `LiveFallbackProvider` (live) | `test_providers.py`, `test_live_fallback.py`, `test_groq_launcher.py` | IMPLEMENTED WITH DOCUMENTED LIMITATION (no live credentials in this env; Ollama 9B not running) |
| Lesson extraction | M1 | `backend/app/agents/extractor.py` | `ModeService` | Real | `backend/tests/agents/test_agents.py` | IMPLEMENTED AND VERIFIED |
| Agent orchestration | M1 | `backend/app/orchestration/{modes,pipeline,state_machine,agent_handoff,dependency_container}.py` | `/api/v1/modes/*`, `/api/v1/tasks/*` | Real orchestration | `backend/tests/orchestration/*` | IMPLEMENTED AND VERIFIED |
| Persistent memory | M2 | `backend/app/memory/db/`, `backend/app/adapters/memory/live_memory_client.py` | `ModeService` & `/api/v1/memory/*` via `MemoryPort` | Real SQLite (WAL, FK, FTS5) | `backend/tests/memory/*` (488 passed) | IMPLEMENTED AND VERIFIED |
| Private episodes | M2 | `backend/app/memory/repositories/episodes.py` | `LiveMemoryAdapter.record_experience`, `/api/v1/memory/episodes` | Real SQLite, owner-scoped | `test_memory_episode_repository.py` | IMPLEMENTED AND VERIFIED |
| Shared lesson storage | M2 | `backend/app/memory/repositories/lessons.py` | `LiveMemoryAdapter`, `/api/v1/memory/lessons` | Real SQLite, versioned | `test_memory_lesson_repository.py` | IMPLEMENTED AND VERIFIED |
| Retrieval and ranking | M2 + M3 | `backend/app/memory/retrieval/{service,index,embeddings,explorer}.py` | `MemoryPort.retrieve_lessons`, `build_starter_pack` | Real SQLite FTS5/BM25 + handcrafted domain-concept encoder (default) | `test_memory_retrieval.py`, `test_memory_explorer.py` | IMPLEMENTED WITH DOCUMENTED LIMITATION (optional sentence-transformer not installed/validated) |
| Lifecycle policy | M2 | `backend/app/memory/lifecycle/{service,transitions,outcomes,reverify}.py` | `LiveMemoryAdapter.apply_verification_report`, `/api/v1/verification/reverify` | Real SQLite, authoritative | `test_memory_lifecycle.py`, `test_memory_outcomes.py` | IMPLEMENTED AND VERIFIED |
| Conflict handling | M2 | `backend/app/memory/conflicts/{detection,repository,service}.py` | `/api/v1/memory/conflicts/*` | Real SQLite | `test_memory_conflicts.py`, `test_memory_conflict_review_api.py` | IMPLEMENTED AND VERIFIED |
| SQLite fixtures | M3 | `backend/app/verification/fixtures.py` | `Sandbox`, `RealVerifier`, `/api/v1/verification/fixtures` | Real seeded SQLite DDL/data, checksummed | `test_sqlite_sandbox.py` | IMPLEMENTED AND VERIFIED |
| Action executor | M3 | `backend/app/verification/sandbox.py`, `cache.py` | `AgentRuntime` via `ActionExecutorPort` | Real disposable SQLite copies (4 allow-listed actions) | `test_sqlite_sandbox.py` | IMPLEMENTED AND VERIFIED |
| Verification engine | M3 | `backend/app/verification/{service,claims,policy,runbooks}.py` | `ModeService` via `VerifierPort`, `/api/v1/verification/*` | Real SQLite baseline vs candidate | `test_real_verifier.py` | IMPLEMENTED WITH DOCUMENTED LIMITATION (SQLite 3.49.1 ANALYZE planner does not switch plan on current fixture) |
| Evidence persistence | M3 | `backend/app/verification/evidence.py` | `RealVerifier.store`, `/api/v1/verification/{id}/evidence` | Real SQLite (WAL, atomic tx, FK) | `test_real_verifier.py`, `test_integration_hardening.py` | IMPLEMENTED AND VERIFIED |
| Evaluation benchmark | M3 | `backend/app/evaluation/{dataset,runner,longitudinal,report,service,__main__}.py` | `/api/v1/evaluation/*`, CLI | Real SQLite + deterministic planner | `test_evaluation.py` | IMPLEMENTED (reproduction result recorded in `validation_results.md`) |
| Integrated FastAPI app | Shared | `backend/app/main.py` (54 paths, 56 operations) | React frontend & HTTP clients | Real (`DEPENDENCY_MODE=live`) or Fake (`DEPENDENCY_MODE=fake`) | `backend/tests/api/*`, `test_live_modes.py`, `test_guided_demo.py` | IMPLEMENTED AND VERIFIED |
| Six-area React frontend | Shared | `frontend/src/*` (`index.html`, `knowledge.html`, `conflicts.html`) | Backend `/api/v1/*` | Real API client | 19 node unit tests + `tsc -b && vite build` | IMPLEMENTED AND VERIFIED (browser smoke requires Playwright + running server) |

## Duplicate / Test-Double Files (Intentional, Clearly Labelled)

- `backend/app/providers/fake_provider.py` — deterministic offline provider (`ProviderMode.FAKE`, `is_simulated=True`).
- `backend/app/adapters/memory/fake_memory_client.py` — offline test double for `DEPENDENCY_MODE=fake` (`is_simulated=True`).
- `backend/app/adapters/verification/fake_verifier_client.py` & `fake_action_executor.py` — offline test doubles for `DEPENDENCY_MODE=fake` (`is_simulated=True`).
- None of these fakes are used when `DEPENDENCY_MODE=live`.
