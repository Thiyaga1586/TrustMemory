# Member 1 Handoff — Integration Guide for Members 2 & 3

## Git State

| Field | Value |
| --- | --- |
| Branch | `feat/agent-orchestration` |
| Initial scaffold (`main`) | `e0be67ca748873c2f903a384aecbf7effc71c9b9` |
| Contract freeze (`integration/two-day-full-product`, tag `contract-freeze-v1.0.0`) | `e5f237a53ee8ea376d35b1e9c5b59fc1d992fe6f` |
| Push performed automatically? | **No** (push manually when ready) |

## Status Summary

| Area | Status | Notes |
| --- | --- | --- |
| Canonical contracts v1.0.0 (`backend/app/contracts/`) | **COMPLETE** | Frozen at `e5f237a`, 82 contract tests passing |
| Service ports (`backend/app/ports/`) | **COMPLETE** | `MemoryPort`, `VerifierPort`, `ActionExecutorPort`, `ProviderPort` |
| Agents (Alpha, Beta, Gamma) + Registry + Shared Runtime | **COMPLETE** | 26 agent/runtime/extraction tests passing |
| Provider abstraction (`FakeProvider` + `OpenAICompatibleProvider`) | **COMPLETE** | 20 provider tests passing (live API not called; no credentials configured) |
| Fake Member 2 & Member 3 adapters | **COMPLETE** | Clearly labelled `FAKE` / `is_simulated=True` |
| Orchestration state machine, pipeline, Modes 1–3, cold-start hand-off | **COMPLETE** | 37 orchestration tests passing |
| FastAPI endpoints (`/api/v1/agents`, `/tasks`, `/modes`, diagnostics) | **COMPLETE** | 26 API tests + live smoke test passing |
| React + TypeScript frontend (`frontend/`) | **COMPLETE** | `tsc -b && vite build` clean; includes M2/M3 extension point labels |
| Windows PowerShell scripts (`scripts/member1/*.ps1`) | **COMPLETE** | Verified PS 5.1 syntax (`run_backend.ps1` `??` fixed) |
| Member 1 documentation (`docs/member1/`) | **COMPLETE** | All 14 docs present and aligned with code |
| Production Member 2 collective memory service | **MISSING (Member 2)** | Outside Member 1 ownership |
| Production Member 3 verifier / SQLite sandbox / benchmark | **MISSING (Member 3)** | Outside Member 1 ownership |
| Live LLM endpoint test | **BLOCKED (No credentials)** | No `LLM_API_KEY`/`LLM_BASE_URL`/`LLM_MODEL` configured in environment |

## Exact Integration Steps

1. **Member 2** implements `MemoryPort` (`backend/app/ports/memory_port.py`):
   - `retrieve_lessons(query: RetrievalQuery) -> RetrievalResponse`
   - `build_starter_pack(agent_id: str, task: TaskContext) -> StarterPack`
   - `record_experience(experience: ExperienceRecord) -> ExperienceReceipt`
   - `publish_candidate(draft: LessonDraft, idempotency_key: str) -> LessonRecord`
   - `get_lesson(lesson_id: str, version: int | None = None) -> LessonRecord`
   - `apply_verification_report(report: VerificationReport) -> LessonRecord`
   - `record_outcome(feedback: OutcomeFeedback) -> OutcomeReceipt`
   - `describe() -> DependencyDescriptor` (must report `mode=ProviderMode.LIVE, is_simulated=False`)

2. **Member 3** implements `VerifierPort` + `ActionExecutorPort` (`backend/app/ports/verifier_port.py`, `action_executor_port.py`):
   - `execute_action(task: TaskContext, action: ActionSpec, run_id: str, idempotency_key: str) -> ToolExecutionResult`
   - `verify_lesson(lesson: LessonRecord, policy_version: str) -> VerificationReport`
   - `verify_with_runbook(task: TaskContext, lesson: LessonDraft | LessonRecord | None, runbook: RunbookReference) -> RunbookVerificationResult`
   - `describe() -> DependencyDescriptor` (must report `mode=ProviderMode.LIVE, is_simulated=False`)

3. **Wiring in `integration/two-day-full-product`**:
   Inject both adapters into `build_container(settings, memory=real_memory, verifier=real_verifier)` with `DEPENDENCY_MODE=live`.
   Member 1 never falls back silently to fake adapters when `DEPENDENCY_MODE=live`, and `APP_ENV=production` always fails closed on any simulated verification report.

4. **Frontend extension points**:
   Add Member 2 (`Collective Memory Explorer`, `Conflict Review`) and Member 3 (`Verification Lab`, `Evaluation Center`) views alongside Member 1's tabs in `frontend/src/App.tsx`.

## Known Notes / Minor Items

- `backend/app/orchestration/policies.py` imports the pure helper `check_lesson_scope` from `backend/app/adapters/memory/fake_memory_client.py`. Moving that helper into `policies.py` during integration removes the import from the fake module.
- `pytest` emits one `StarletteDeprecationWarning` from `fastapi/testclient.py` (warning filtered in `pyproject.toml` only for `DeprecationWarning`).

## Local Windows Commands

```powershell
cd D:\Workspace\TrustMemory
.\scripts\member1\setup.ps1
.\scripts\member1\run_tests.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\member1\smoke_test.ps1
.\scripts\member1\run_backend.ps1 -Reload
.\scripts\member1\run_frontend.ps1
```
