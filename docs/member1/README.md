# TrustMemory — Member 1 documentation (Agent Orchestration)

Member 1 owns everything between an incoming task/lesson and the two external
authority boundaries: **collective memory (Member 2)** and **independent
verification / sandbox execution (Member 3)**. This branch delivers the complete
Member 1 subsystem, wired end-to-end against deterministic fake adapters that are
always labelled `FAKE` / `is_simulated=True`.

## Documentation index

| Document | What it covers |
| --- | --- |
| [repository_audit.md](repository_audit.md) | Baseline repository state, ownership boundaries, tooling versions |
| [contract_freeze.md](contract_freeze.md) | Frozen v1.0.0 shared contract package, fixtures, SHA |
| [architecture.md](architecture.md) | Component map, dependency flow, fail-closed rules, module layout |
| [agents.md](agents.md) | Alpha / Beta / Gamma profiles, registry, runtime, safety, traces |
| [orchestration.md](orchestration.md) | Shared pipeline and Mode 1 / Mode 2 / Mode 3 behaviour |
| [state_machine.md](state_machine.md) | Orchestration states, allowed transitions, terminal states |
| [extraction.md](extraction.md) | Experience extraction, provenance, text / JSON / external-trace inputs |
| [API.md](API.md) | Every HTTP endpoint, request/response shapes, error envelope, status codes |
| [provider_setup.md](provider_setup.md) | Environment variables, fake and live provider, retries, scenarios |
| [integration_dependencies.md](integration_dependencies.md) | Ports Member 2 / Member 3 must implement, fake vs real behaviour |
| [testing.md](testing.md) | Test layout, counts, how to run, what is covered |
| [handoff.md](handoff.md) | Branch/commit state, merge order, remaining work for Members 2/3 |

## What is implemented

- **Shared contracts v1.0.0** (`backend/app/contracts/`) — strict Pydantic v2 models,
  frozen at `contract-freeze-v1.0.0`, with valid/invalid JSON fixtures.
- **Ports** (`backend/app/ports/`) — `ProviderPort`, `MemoryPort`, `VerifierPort`
  (extends `ActionExecutorPort`), `DependencyDescriptor`.
- **Provider abstraction** (`backend/app/providers/`) — deterministic `FakeProvider`
  and exactly one live adapter, `OpenAICompatibleProvider`. No silent fallback.
- **Specialist agents** (`backend/app/agents/`) — profiles, registry, prompts,
  response parser, safety checks, trace builder, bounded runtime, experience
  extractor.
- **Fake Member 2 / Member 3 adapters** (`backend/app/adapters/`) —
  `FakeMemoryAdapter`, `FakeVerifierClient`, `FakeActionExecutor`.
- **Orchestration** (`backend/app/orchestration/`) — state machine, policies,
  shared verification pipeline, three modes, cold-start handoff, run manager,
  dependency container.
- **HTTP API** (`backend/app/api/`, `backend/app/main.py`) — agent registry, task
  run + fetch, three mode endpoints, health and diagnostics, correlation IDs,
  standard error envelope, CORS.
- **React/TypeScript frontend** (`frontend/`) — Agent workspace, Mode 1/2/3
  workbenches, dependency panel, shared result/timeline/simulation components.
- **Tests** (`backend/tests/`) — 191 tests, all passing without provider
  credentials.
- **Scripts** (`scripts/member1/`) — setup, run backend, run frontend, run tests,
  live smoke test.

## Quick verification

```powershell
# from the repository root
.\.venv\Scripts\python.exe -m pytest backend/tests          # 191 passed
.\scripts\member1\smoke_test.ps1                             # live uvicorn smoke test
cd frontend; npm run build                                   # tsc -b && vite build
```

## Run locally

```powershell
.\scripts\member1\run_backend.ps1      # uvicorn on http://127.0.0.1:8000 (FAKE default)
.\scripts\member1\run_frontend.ps1     # Vite on http://localhost:5173 (proxies /api + /health)
```

See [handoff.md](handoff.md) for the branch layout and what Members 2 and 3 still
need to provide.
