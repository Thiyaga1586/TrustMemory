# Specialist Agents, Runtime, Safety & Traces

Member 1 implements three specialist agents on top of **one shared execution runtime**
(`backend/app/agents/runtime.py`). Agent-specific behaviour comes solely from
`AgentProfile`, trusted system prompts, permitted action allow-lists, memory policies,
and step/timeout bounds — never from separate chatbot loops.

## Built-in Specialist Profiles (`backend/app/agents/profiles.py`)

| Agent ID | Name | Role | Permitted Actions | Max Tool Steps | Starter Pack | Prompt Version |
| --- | --- | --- | --- | --- | --- | --- |
| `agent_alpha` | Alpha | `DATABASE_DIAGNOSTICS` | `create_index`, `analyze_table`, `retry_with_backoff`, `cache_read_query` | `3` | enabled (`top_k=3`, `include_conditional=False`) | `alpha-v1.0.0` |
| `agent_beta` | Beta | `DATABASE_OPTIMIZATION` | `analyze_table`, `create_index`, `cache_read_query`, `retry_with_backoff` | `3` | enabled (`top_k=3`, `include_conditional=False`) | `beta-v1.0.0` |
| `agent_gamma` | Gamma | `RUNBOOK_ADVERSARIAL_REVIEW` | *(none — review only)* | `0` | disabled | `gamma-v1.0.0` |

All built-in profiles use a deterministic creation timestamp (`PROFILE_CREATED_AT = 2026-12-24T10:00:00Z`),
`profile_version=1`, `timeout_seconds=30.0`, and `provider_profile="shared_default"`.

### Alpha — Database Diagnostics Specialist
- Diagnoses the incoming fault, proposes at most one typed, allow-listed action per step,
  inspects the actual executor result, and extracts a PRIVATE `ExperienceRecord` and an
  untrusted `LessonDraft`.
- Must distinguish hypothesis, proposed action, executed action, observed result,
  agent-reported interpretation, and independent verification status.
- Cannot declare a lesson `VERIFIED`.

### Beta — Database Optimization Specialist
- Starts cold with empty private episodic memory.
- Receives only scope-compatible, lifecycle-eligible lessons returned by
  `MemoryPort.build_starter_pack`.
- If no compatible lesson exists, records `NO_MEMORY_AVAILABLE` and reasons independently
  from `TaskContext`.
- Records `OutcomeFeedback` through `MemoryPort.record_outcome` when a retrieved lesson
  was applied.

### Gamma — Runbook and Adversarial Review Specialist
- Review-only specialist (`permitted_action_ids=[]`, `maximum_tool_steps=0`).
- Challenges overgeneralised lessons, missing preconditions, engine/workload/version
  mismatches, unsupported claims, and contradictions against curated runbooks.
- Rejected from Mode 2 (`POST /api/v1/modes/solve-and-verify`) and agent hand-offs with
  HTTP 403 (`ACTION_NOT_PERMITTED`).
- Gamma's `GammaReview` is advisory only and never sets final lifecycle status.

## Agent Registry (`backend/app/agents/registry.py`)

Thread-safe (`threading.RLock`) single source of truth for agent registration and
permission enforcement:

- `register(profile: AgentProfile) -> AgentProfile` — rejects duplicates with `DuplicateAgentError` (409).
- `get(agent_id: str) -> AgentProfile` — raises `AgentNotFoundError` (404) if missing.
- `get_for_execution(agent_id: str) -> AgentProfile` — additionally rejects disabled profiles with `AgentDisabledError` (403).
- `list_agents() -> list[AgentProfile]` — sorted by `agent_id`.
- `set_enabled(agent_id: str, enabled: bool) -> AgentProfile` — returns a re-validated immutable profile copy.
- `validate_agent_permissions(agent_id: str, action_id: ActionName | str) -> None` — enforces enabled status, allow-listed `ActionName`, and profile membership (`ActionNotPermittedError`, 403).

## Shared Runtime (`backend/app/agents/runtime.py`)

Public entry points:

- `run(profile, task, *, mode, run_id, correlation_id, idempotency_key, starter_pack=None, max_tool_steps=None, timeout_seconds=None) -> RuntimeOutcome`
- `extract_text(profile, task, *, source_text, source_kind, run_id, correlation_id, idempotency_key, fake_scenario=None) -> tuple[StrictModel | None, ModelCallState, AgentExecutionFailure | None]`
- `run_runbook_review(profile, task, *, runbook, lesson, mode, run_id, correlation_id, idempotency_key, timeout_seconds=None) -> tuple[AgentRun, GammaReview | None]`

Runtime guarantees:

1. Runtime-authored trusted system prompts (`backend/app/agents/prompts.py`). Task text,
   retrieved lessons, runbooks, tool outputs, and errors are placed strictly in
   `ProviderRequest.user_payload` as untrusted data.
2. Structured outputs are validated via `parse_structured_output` (`response_parser.py`).
   At most one controlled repair attempt is performed before rejecting invalid output.
3. Only typed `ActionSpec` instances (`create_index`, `analyze_table`,
   `retry_with_backoff`, `cache_read_query`) reach `ActionExecutorPort`.
4. `validate_action_targets_task` (`safety.py`) enforces fixture ID, `database_engine`,
   `table_id` membership (for `create_index`/`analyze_table`), and `query_template_id`
   (for `cache_read_query`).
5. Tool steps are hard-bounded to `AGENT_TOOL_STEP_HARD_LIMIT = 3` (and profile/settings
   limits). Duplicate actions within a run are prevented with deterministic idempotency keys.
6. Provider timeouts map to `AgentRunStatus.TIMEOUT`; other provider/validation failures
   map to `AgentRunStatus.FAILED` while preserving all earlier trace events.

## Execution Trace (`backend/app/agents/trace_builder.py`)

`ExecutionTraceBuilder` produces ordered `TraceEvent` objects with contiguous
`sequence_number` starting at `1` (capped at `200` events per run), each bound to
`run_id`, `agent_id`, `task_id`, `correlation_id`, UTC `timestamp`, `stage`,
`event_type`, and secret-guarded JSON `payload`.

Canonical `TraceEventType` values:

`RUN_RECEIVED`, `CONTEXT_VALIDATED`, `STARTER_PACK_LOADED`, `MEMORY_REQUESTED`,
`MEMORY_RETRIEVED`, `NO_MEMORY_AVAILABLE`, `AGENT_PROMPT_BUILT`, `MODEL_REQUESTED`,
`MODEL_RESPONSE_RECEIVED`, `MODEL_RESPONSE_REJECTED`, `ACTION_PROPOSED`,
`ACTION_VALIDATED`, `ACTION_REJECTED`, `ACTION_EXECUTION_REQUESTED`,
`ACTION_EXECUTION_COMPLETED`, `ACTION_EXECUTION_FAILED`, `TRACE_RECORDED`,
`EXPERIENCE_EXTRACTED`, `LESSON_DRAFT_CREATED`, `CANDIDATE_PUBLISHED`,
`VERIFICATION_REQUESTED`, `VERIFICATION_RECEIVED`, `VERIFICATION_APPLIED`,
`OUTCOME_RECORDED`, `RUN_COMPLETED`, `RUN_FAILED`, `RUN_CANCELLED`.
