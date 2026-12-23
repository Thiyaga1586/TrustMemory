# Testing & Verification

All Member 1 tests run completely offline without LLM credentials or external services,
using `FakeProvider`, `FakeMemoryAdapter`, `FakeVerifierClient`, and
`FakeActionExecutor` (plus `httpx.MockTransport` for `OpenAICompatibleProvider` tests).

Tests involving `FakeMemoryAdapter` / `FakeVerifierClient` exercise **simulated**
dependency doubles — they do not substitute for Member 2 SQLite/retrieval tests or
Member 3 sandbox verification tests.

## Test Suite Breakdown

Run with `.\.venv\Scripts\python.exe -m pytest backend/tests` or `.\scripts\member1\run_tests.ps1`.

| Test File | Collected Tests | Coverage |
| --- | --- | --- |
| `backend/tests/contracts/test_contracts.py` | 82 | Valid/invalid JSON fixtures, strict models, UTC timestamps, enums, `ActionSpec` union, `LessonDraft` authority, `TraceEvent` secret guards, round-trips |
| `backend/tests/providers/test_providers.py` | 20 | `FakeProvider` determinism & scenarios, `OpenAICompatibleProvider` via `MockTransport` (200 JSON, malformed JSON, timeout, 429 retry, 5xx retry, 401/403 auth, no secret leakage), factory fail-closed |
| `backend/tests/agents/test_agents.py` | 26 | Registry (register, duplicate, unknown, disable/enable, permissions), Alpha/Beta/Gamma profiles, runtime (no memory, retrieved memory, repair retry, invalid action, timeout, trace preservation), extraction |
| `backend/tests/orchestration/test_orchestration.py` | 37 | State machine transitions, shared pipeline, Mode 1/2/3 end-to-end (with fake M2/M3), cold-start Beta hand-off, incompatible lesson exclusion, Gamma runbook contradiction, prompt injection defence, production fail-closed |
| `backend/tests/api/test_agents_api.py` | 8 | Agent list/get/enable/disable, 404 unknown agent, correlation IDs |
| `backend/tests/api/test_tasks_api.py` | 9 | `POST /api/v1/tasks/run`, `GET /api/v1/tasks/{run_id}`, 404 missing run, 403 disabled agent, Mode 1/3 rejection on `/tasks/run` |
| `backend/tests/api/test_modes_api.py` | 9 | Mode 1/2/3 HTTP endpoints, Gamma 403 on Mode 2, non-curated runbook 422, HTTP 200 domain failures, error envelopes |
| **Total** | **191** | **191 passed (0 failed)** |

## Live Smoke Test (`scripts/member1/smoke_test.ps1`)

Starts a local `uvicorn backend.app.main:app` process on port `8010` with default FAKE
configuration, probes every endpoint (`/health`, `/api/v1/dependencies`, `/api/v1/agents`,
`/api/v1/modes/verify-lesson`, `/api/v1/modes/solve-and-verify`,
`/api/v1/modes/runbook-verify`, `/api/v1/tasks/run`, `/api/v1/tasks/{run_id}`, and
404/405/422 error envelopes), and cleanly terminates the server.

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\member1\smoke_test.ps1
```

## Frontend Build & Type Check

```powershell
npm --prefix frontend run build
```

Runs `tsc -b && vite build` to verify TypeScript strict compilation and Vite production
bundle output.
