# Member 1 HTTP API Reference

Base prefix: `/api/v1` (plus `/health` and `/` at root).
OpenAPI UI: `http://127.0.0.1:8000/docs`.

All non-2xx responses use the shared `ErrorResponse` envelope and echo
`X-Correlation-ID` (generated as `corr_<hex>` if omitted or invalid). Secrets and
stack traces are never returned.

## Endpoints

| Method | Path | Response Model | Purpose |
| --- | --- | --- | --- |
| `GET` | `/` | JSON dict | Service metadata and links |
| `GET` | `/health` | `HealthResponse` | Liveness, `app_env`, `provider_mode`, `simulated_dependencies`, `verification_policy_version` |
| `GET` | `/api/v1/health` | `HealthResponse` | Same as `/health` under `/api/v1` |
| `GET` | `/api/v1/dependencies` | `DependenciesResponse` | Wired adapter descriptors (`FAKE`/`LIVE`), `simulated`, non-secret settings diagnostics |
| `GET` | `/api/v1/agents` | `AgentListResponse` | List registered specialist profiles (`agents`, `count`) |
| `GET` | `/api/v1/agents/{agent_id}` | `AgentProfile` | Inspect one agent profile (`404 AGENT_NOT_FOUND` if unknown) |
| `POST` | `/api/v1/agents/{agent_id}/enable` | `AgentStateResponse` | Enable an agent for execution |
| `POST` | `/api/v1/agents/{agent_id}/disable` | `AgentStateResponse` | Disable an agent (`403 AGENT_DISABLED` on subsequent runs) |
| `POST` | `/api/v1/tasks/run` | `RunResponse` | Run one task through Mode 2 and store it in the bounded in-memory `RunManager` |
| `GET` | `/api/v1/tasks/{run_id}` | `RunResponse` | Fetch a stored run (`404 RUN_NOT_FOUND` if absent) |
| `POST` | `/api/v1/modes/verify-lesson` | `ModeResult` | Mode 1: verify a supplied `lesson_draft`, `lesson_text`, or `external_trace` |
| `POST` | `/api/v1/modes/solve-and-verify` | `ModeResult` | Mode 2: run Alpha/Beta and verify candidate lesson through shared pipeline |
| `POST` | `/api/v1/modes/runbook-verify` | `ModeResult` | Mode 3: Gamma adversarial runbook review + runbook-backed verification |

## Error Envelope (`ErrorResponse`)

```json
{
  "error": {
    "code": "AGENT_NOT_FOUND",
    "message": "Agent 'agent_missing' is not registered.",
    "retryable": false,
    "stage": null,
    "correlation_id": "corr_0123456789abcdef0123",
    "details": { "agent_id": "agent_missing" }
  },
  "correlation_id": "corr_0123456789abcdef0123"
}
```

## HTTP 200 vs Non-2xx Semantics

- **Non-2xx (`ErrorResponse`):** malformed request / extra fields / non-UTC timestamps / non-curated runbook source (`422 VALIDATION_ERROR`), unknown agent (`404 AGENT_NOT_FOUND`), unknown run (`404 RUN_NOT_FOUND`), disabled agent (`403 AGENT_DISABLED`), Gamma in Mode 2 (`403 ACTION_NOT_PERMITTED`), unknown route (`404 INVALID_REQUEST`), wrong method (`405 INVALID_REQUEST`).
- **HTTP 200 (`ModeResult`):** pipeline domain outcomes — including `status=FAILED`, `NEEDS_REVIEW`, or `DEPENDENCY_UNAVAILABLE` with populated `failure` and `state_history`.
- `POST /api/v1/tasks/run` accepts only `mode = "MODE_2_SOLVE_AND_VERIFY"`; Mode 1 and Mode 3 return `422 VALIDATION_ERROR` with guidance to call `/api/v1/modes/verify-lesson` or `/api/v1/modes/runbook-verify`.

## Error Code Mapping (`backend/app/core/errors.py`)

| Exception | `ErrorCode` | HTTP | Retryable |
| --- | --- | --- | --- |
| `ValidationProblem` | `VALIDATION_ERROR` | 422 | `false` |
| `AgentNotFoundError` | `AGENT_NOT_FOUND` | 404 | `false` |
| `DuplicateAgentError` | `DUPLICATE_AGENT` | 409 | `false` |
| `AgentDisabledError` | `AGENT_DISABLED` | 403 | `false` |
| `ActionNotPermittedError` / `AgentRoleNotAllowedError` | `ACTION_NOT_PERMITTED` | 403 | `false` |
| `ActionRejectedError` | `ACTION_REJECTED` | 422 | `false` |
| `ExtractionError` | `EXTRACTION_ERROR` | 422 | `false` |
| `RunNotFoundError` | `RUN_NOT_FOUND` | 404 | `false` |
| `RunConflictError` | `RUN_CONFLICT` | 409 | `false` |
| `RunCancelledError` | `RUN_CANCELLED` | 409 | `false` |
| `RunTimeoutError` | `RUN_TIMEOUT` | 504 | `true` |
| `ProviderRateLimitedError` | `PROVIDER_RATE_LIMITED` | 429 | `true` |
| `ProviderTimeoutError` | `PROVIDER_TIMEOUT` | 504 | `true` |
| `ProviderUnavailableError` | `PROVIDER_UNAVAILABLE` | 503 | `true` |
| `ProviderAuthFailedError` | `PROVIDER_AUTH_FAILED` | 502 | `false` |
| `InvalidModelOutputError` | `INVALID_MODEL_OUTPUT` | 502 | `false` |
| `MemoryDependencyUnavailableError` | `MEMORY_DEPENDENCY_UNAVAILABLE` | 503 | `true` |
| `VerificationDependencyUnavailableError` | `VERIFICATION_DEPENDENCY_UNAVAILABLE` | 503 | `true` |
| `CandidatePublicationFailedError` | `CANDIDATE_PUBLICATION_FAILED` | 502 | `false` |
| `VerificationFailedError` | `VERIFICATION_FAILED` | 502 | `false` |
| `InvalidStateTransitionError` | `INVALID_STATE_TRANSITION` | 500 | `false` |
| `ConfigError` / `TrustMemoryError` | `INTERNAL_ERROR` | 500 | `false` |
