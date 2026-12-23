# Member 1 architecture

## Position in TrustMemory

```
                        ┌──────────────────────────────────────────────┐
   HTTP (React UI) ───▶ │  FastAPI app  (backend/app/main.py)           │
                        │  correlation ID • CORS • error envelope       │
                        └───────────────┬──────────────────────────────┘
                                        │
             ┌──────────────────────────┼───────────────────────────┐
             ▼                          ▼                           ▼
      /api/v1/agents            /api/v1/tasks/*              /api/v1/modes/*
      AgentRegistry             Mode 2 + RunManager          Mode 1 / 2 / 3
                                        │
                                        ▼
                        ┌──────────────────────────────────┐
                        │  Orchestration (ModeService,      │
                        │  SharedVerificationPipeline,      │
                        │  policies, state machine,         │
                        │  AgentHandoffService)             │
                        └───┬───────────┬───────────┬───────┘
                            │           │           │
                    ┌───────▼──┐  ┌─────▼─────┐ ┌───▼──────────────┐
                    │ AgentRuntime │ Experience  │ MemoryPort        │ VerifierPort
                    │ (Alpha/Beta/ │ Extractor   │ (Member 2)        │ (Member 3,
                    │  Gamma)      │             │                   │  also ActionExecutor)
                    └───────┬──┘  └───────────┘ └───▲──────────────┘ └───▲──────────┘
                            │                         │                    │
                    ProviderPort                FakeMemoryAdapter   FakeVerifierClient
                    (FakeProvider |             (FAKE double)       (FAKE double)
                     OpenAICompatibleProvider)                      FakeActionExecutor
```

Everything outside the Member 1 boxes is **not implemented in this branch**:

- Member 2 owns collective memory (SQLite, retrieval, lifecycle persistence, trust,
  freshness, Knowledge Explorer) behind `MemoryPort`.
- Member 3 owns the independent verifier, sandbox, fixture execution and benchmark
  behind `VerifierPort` / `ActionExecutorPort`.

Member 1 calls only the port methods in `backend/app/ports/` and exchanges only
the frozen contracts in `backend/app/contracts/`.

## Module map

| Path | Responsibility |
| --- | --- |
| `backend/app/contracts/` | Shared Pydantic v2 contracts (frozen v1.0.0), enums, error codes, fixtures |
| `backend/app/ports/` | Protocol definitions and `PortError` hierarchy |
| `backend/app/core/` | `Settings`, error hierarchy → HTTP/error envelope, JSON logging |
| `backend/app/providers/` | Provider port implementations, factory, prompts, JSON extraction |
| `backend/app/agents/` | Profiles, registry, prompts, response parser, safety, traces, runtime, extractor |
| `backend/app/adapters/memory/` | `FakeMemoryAdapter` (deterministic fake Member 2) |
| `backend/app/adapters/verification/` | `FakeVerifierClient` + `FakeActionExecutor` (deterministic fake Member 3) |
| `backend/app/orchestration/` | State machine, policies, pipeline, modes, handoff, run manager, container |
| `backend/app/api/` | Dependencies and routers for agents, tasks, modes |
| `backend/app/main.py` | App factory, middleware, exception handlers, diagnostics |
| `frontend/` | React 18 + TypeScript + Vite operator console |

## Request flow (example: Mode 2)

1. `POST /api/v1/modes/solve-and-verify` (or `/api/v1/tasks/run`) enters the
   correlation-ID middleware: a valid `X-Correlation-ID` is reused, otherwise
   `corr_<hex>` is generated; the ID is set on the response and in the log context.
2. Pydantic validates the request strictly (`extra="forbid"`, timestamps must be
   UTC-aware). Invalid requests produce HTTP 422 `VALIDATION_ERROR` without echoing
   raw input values.
3. `ModeService.solve_and_verify` asks the registry for the profile and checks it is
   enabled and not review-only. Unknown → 404 `AGENT_NOT_FOUND`, disabled → 403
   `AGENT_DISABLED`, Gamma → 403 `ACTION_NOT_PERMITTED`.
4. The state machine transitions to `CONTEXT_VALIDATED`, then `STARTER_PACK_LOADED`
   (retrieval via `MemoryPort.build_starter_pack`), then `AGENT_REASONING`.
5. `AgentRuntime.run` calls the provider through `ProviderPort.generate_structured`,
   parses into strict reasoning models (one repair retry on invalid output), validates
   the proposed action against profile permissions and the task's fixture/engine, and
   executes it through `ActionExecutorPort.execute_action`.
6. The runtime interprets the actual tool results with a second model call and
   produces an `AgentRun` with trace events, model metadata and memory usage.
7. `ExperienceExtractor` turns the run into a PRIVATE `ExperienceRecord` and a
   `LessonDraft` (with provenance). The draft is never a lesson yet.
8. If `publish_candidate` is true, the shared pipeline publishes the draft as a
   `CANDIDATE` (idempotent per key) and, if `request_verification` is true, asks
   `VerifierPort.verify_lesson` for a version-bound `VerificationReport`.
9. The pipeline validates the report binding/coverage/policy, applies the
   production fail-closed policy, hands the report to
   `MemoryPort.apply_verification_report`, and maps the returned lifecycle status to
   `COMPLETED` / `NEEDS_REVIEW`.
10. The response is a `ModeResult` (HTTP 200). Domain failures (provider errors,
    rejected actions, verification failures, dependency outages) appear inside
    `ModeResult.status` + `failure`, with `state_history` showing the terminal state.

`POST /api/v1/tasks/run` additionally stores the assembled `RunResponse` in the
in-memory `RunManager` (bounded FIFO, size `RUN_STORE_MAX_ENTRIES`) so that
`GET /api/v1/tasks/{run_id}` can return it.

## Authority boundaries (what agents cannot do)

| Concern | Owner | Enforced by |
| --- | --- | --- |
| Final lifecycle status (`VERIFIED`, `CONDITIONAL`, `NEEDS_REVIEW`, …) | Member 2 `MemoryPort.apply_verification_report` | Pipeline only reads the returned `LessonRecord`; agent output cannot set it (`LessonDraft` has no lifecycle field; strict models reject extra fields) |
| Verification verdict / evidence | Member 3 `VerifierPort` | Agent output is parsed into reasoning/interpretation models only; reports are validated for lesson/version/policy binding and full claim coverage |
| Action execution | Member 3 `ActionExecutorPort` | Only typed `ActionSpec` values (no SQL/code/shell fields) that pass permission + fixture/engine checks reach the executor |
| Private experiences | Member 2 memory | `ExperienceRecord.visibility` is fixed `PRIVATE`; never published as a lesson |
| Runbook content | Member 3 | `RunbookReference` requires `CURATED_RUNBOOK_REGISTRY` source + 64-hex content hash; content is evidence only, never executable |

Gamma (review-only) has `permitted_action_ids=[]`, `maximum_tool_steps=0`, and is
rejected from reasoning and hand-off paths. Its `GammaReview` is advisory and never
becomes lifecycle status.

## Fail-closed and honesty rules

1. **Production + fake provider**: `Settings.from_env` rejects
   `APP_ENV=production` + `DEPENDENCY_MODE=fake` unless
   `ALLOW_SIMULATED_DEPENDENCIES=true`; `build_provider` raises
   `ProviderNotConfiguredError` for a fake provider in production unless that flag
   is set. There is no silent fallback from `openai_compatible` to `fake`.
2. **Production + FAKE verification report**: `policies.enforce_report_mode` raises
   `VerificationDependencyUnavailableError` for any `VerificationReport` with
   `verifier_mode=FAKE` or `is_simulated=True` in production. The pipeline converts
   this into `ModeResult.status=DEPENDENCY_UNAVAILABLE`, leaves the candidate at
   `CANDIDATE`, never calls `apply_verification_report`, and records the reason in
   `limitations`. This applies even when simulated dependencies were explicitly
   allowed for a demo deployment.
3. **`DEPENDENCY_MODE=live`**: `build_container` requires injected `MemoryPort` and
   `VerifierPort`; otherwise it raises `ConfigError` at startup. Real Member 2/3
   adapters do not exist in this branch.
4. **Provider failure**: raises typed `ProviderCallError` subclasses; the runtime
   records a sanitised `AgentExecutionFailure`; timeout → `AgentRunStatus.TIMEOUT`,
   other failures → `FAILED`. No raw upstream body or secret is exposed.
5. **Labels**: every fake adapter/response carries `FAKE` mode and/or
   `is_simulated=True`; `ModeResult.simulated` and `simulation_notes` explain which
   simulated dependencies contributed. `/api/v1/dependencies` lists each wired
   adapter with `dependency, implementation, mode, is_simulated, notes`.
6. **No secrets**: API keys and base URLs are read from the environment only,
   excluded from `repr`, never logged, and only exposed as boolean `*_configured`
   flags in diagnostics.

## Configuration

`backend/app/core/config.py` validates all settings at startup
(`Settings.from_env`). Invalid values raise `ConfigError` (startup fails).
See [provider_setup.md](provider_setup.md) for the full variable list.

## Frontend

`frontend/` is a Vite + React 18 + TypeScript single-page console:

- `src/api/` — typed fetch client (`client.ts`, `types.ts`) that surface the
  backend `ErrorResponse` as `ApiError` with `code`, `status`, `correlationId`.
- `src/components/shared/` — `Badge`/`StatusBadge`/`ModeBadge`,
  `SimulationNotice`, `ResultView` (ModeResult presentation), `Timeline`,
  `ErrorBanner`, `JsonBlock`, `DependenciesPanel`.
- `src/features/agents/AgentsWorkspace.tsx` — profile cards, permissions,
  enable/disable, default run per agent, FAKE/LIVE provider strip.
- `src/features/modes/ModeWorkbench.tsx` + `defaults.ts` — editable JSON request
  forms seeded from the contract fixtures, fake-scenario selector, per-submit fresh
  idempotency key option, result rendering.
- `src/App.tsx` — tab shell, health banner, dependency diagnostics.

Vite proxies `/api` and `/health` to `http://localhost:8000`
(`VITE_API_TARGET` overrides).

## Threading and state

- The FastAPI app uses synchronous route handlers (served in Starlette's thread
  pool). `AgentRegistry`, `FakeMemoryAdapter`, `FakeVerifierClient`,
  `FakeActionExecutor` and `RunManager` use locks for shared mutable state.
- The run store and fake memory are **in-process, in-memory only** and reset when
  the process restarts. Production member services are expected to own durable
  storage.
