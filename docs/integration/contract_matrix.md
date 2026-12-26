# Shared Contract & Interface Matrix

Verified on `integration/backend-final-integration` against actual source code.

| Interface / Model | Owner | Consumer | Producer | Verified Signature / Key Fields | Compatibility |
| --- | --- | --- | --- | --- | --- |
| `ProviderPort` | M1 | `AgentRuntime` | `FakeProvider`, `OpenAICompatibleProvider`, `LiveFallbackProvider` | `generate_structured(request: ProviderRequest) -> ProviderResponse`, `describe() -> DependencyDescriptor` | Compatible |
| `MemoryPort` | M2 | `ModeService`, `SharedVerificationPipeline` | `LiveMemoryAdapter` (real), `FakeMemoryAdapter` (fake) | `retrieve_lessons(query)`, `build_starter_pack(agent_id, task)`, `record_experience(experience)`, `publish_candidate(draft, idempotency_key)`, `get_lesson(lesson_id, version=None)`, `apply_verification_report(report)`, `record_outcome(feedback)`, `describe()` | Compatible |
| `VerifierPort` | M3 | `SharedVerificationPipeline`, `ModeService`, `/api/v1/verification/*` | `RealVerifier` (real), `FakeVerifierClient` (fake) | `verify_lesson(lesson, policy_version) -> VerificationReport`, `verify_with_runbook(task, lesson, runbook) -> RunbookVerificationResult`, inherits `ActionExecutorPort` | Compatible |
| `ActionExecutorPort` | M3 | `AgentRuntime` | `Sandbox` (real), `FakeActionExecutor` (fake) | `execute_action(task, action, run_id, idempotency_key) -> ToolExecutionResult`, `describe()` | Compatible |
| `ActionSpec` (4 actions) | Shared | Runtime, Memory, Verifier | Agent extraction / API input | Discriminated union: `create_index`, `analyze_table`, `retry_with_backoff`, `cache_read_query` | Compatible |
| `Provenance.model_id` | Shared | All layers | Provider / Extractor | Pattern `^[A-Za-z0-9][A-Za-z0-9._:/\-]{0,127}$` — supports `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen3.5:9b` | Compatible |
| `LessonDraft` | Shared | Memory, Verifier | `ExperienceExtractor`, Mode 1/3 | Untrusted; no lifecycle status, verdict, confidence, or trust fields (`extra="forbid"`) | Compatible |
| `LessonRecord` | M2 | Runtime, Retrieval, Verifier | `MemoryServices` / `LiveMemoryAdapter` | `authority="MEMBER_2_MEMORY_SERVICE"`, versioned, immutable lifecycle transitions | Compatible |
| `VerificationReport` | M3 | Memory lifecycle | `RealVerifier` / `FakeVerifierClient` | Version-bound (`lesson_id`, `lesson_version`, `policy_version`), full claim coverage, `is_simulated` flag | Compatible |
| `check_lesson_scope` | Domain | `policies.py`, `RetrievalService`, `RealVerifier`, `FakeMemoryAdapter` | `backend/app/domain/scope.py` | `(draft: LessonDraft, task: TaskContext) -> tuple[bool, str]`; SQLite grammar enforced via `registered_conditions_match` | Compatible |
| `CORS allow_headers` | Shared | Cross-origin frontend | `backend/app/main.py` | Updated to include `Authorization` and `X-API-Key` alongside `Content-Type` and `X-Correlation-ID` | Fixed in this integration |

## Lifecycle Authority Invariant

1. **Agent (M1):** Produces untrusted `LessonDraft` candidates only.
2. **Verifier (M3):** Executes baseline/candidate SQLite experiments and emits `VerificationReport` with advisory `VerdictRecommendation`.
3. **Memory (M2):** Sole authority executing `apply_verification_report` to transition `LessonRecord.lifecycle_status`.
4. **Retrieval (M2):** Filters by eligibility (status, version, policy, fixture, expiry, scope) **before** ranking.

## OpenAPI Surface Summary

54 paths, 56 operations exposed by `backend/app/main.py`:
- Diagnostics: `/health`, `/api/v1/health`, `/api/v1/dependencies`
- Agents & Tasks (M1): `/api/v1/agents*`, `/api/v1/tasks/*`
- Modes (M1): `/api/v1/modes/verify-lesson`, `/solve-and-verify`, `/runbook-verify`
- Memory (M2): `/api/v1/memory/*` (28 operations: episodes, lessons, candidates, versions, transitions, outcomes, retrieve, starter-packs, conflicts, audit, trust, explorer, status, whoami)
- Verification (M3): `/api/v1/verification/*` (fixtures, runbooks, run, reverify, report, evidence)
- Evaluation & Demo (M3): `/api/v1/evaluation/*`, `/api/v1/demo/run`
