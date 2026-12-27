# Orchestration, Three Modes & Cold-Start Hand-off

All three execution modes live in `backend/app/orchestration/modes.py` (`ModeService`)
and share **one** candidate-publication and verification pipeline
(`backend/app/orchestration/pipeline.py`, `SharedVerificationPipeline`).

There are no separate lifecycle pipelines per mode and no path by which an agent or
Gamma review can set a lesson's final lifecycle status.

## Shared Pipeline (`SharedVerificationPipeline`)

1. `publish_candidate(state, draft, idempotency_key) -> LessonRecord`
   - Calls `MemoryPort.publish_candidate(draft, idempotency_key)`.
   - Rejects any response that is not a `LessonRecord` or whose `lifecycle_status` is not
     `CANDIDATE`.
   - Maps `PortUnavailableError` to `DEPENDENCY_UNAVAILABLE` and other `PortError`s to
     `FAILED` (`CANDIDATE_PUBLICATION_FAILED`).
   - Transitions state machine to `CANDIDATE_PUBLISHED`.
2. `verify_and_apply(state, task, candidate, *, use_runbook=False, runbook=None) -> VerificationOutcome`
   - Transitions to `VERIFICATION_REQUESTED`.
   - Calls `VerifierPort.verify_lesson(candidate, policy_version)` (or
     `VerifierPort.verify_with_runbook(task, candidate, runbook)` for Mode 3).
   - Validates report binding (`lesson_id`, `lesson_version`, `policy_version`), unique
     and complete claim coverage via `policies.validate_verification_report`.
   - Applies `policies.enforce_report_mode(report, settings)`: in `APP_ENV=production`,
     any report with `verifier_mode=FAKE` or `is_simulated=True` fails closed with
     `DEPENDENCY_UNAVAILABLE`, leaving the candidate at `CANDIDATE` and never calling
     `apply_verification_report`.
   - Calls `MemoryPort.apply_verification_report(report)` and reads back the
     memory-owned `LessonRecord` lifecycle status.

## Mode 1 — Verify an Agent's Lesson (`POST /api/v1/modes/verify-lesson`)

Inputs (mutually exclusive — exactly one required):
- `lesson_draft`: structured `LessonDraft` (validated directly against `TaskContext`).
- `lesson_text`: untrusted prose or JSON string (JSON `LessonDraft` / trace payloads are
  parsed strictly; prose runs through `AgentRuntime.extract_text`).
- `external_trace`: untrusted `ExternalTraceInput` (conversation/log/trace content).

Flow:
1. Validate `TaskContext` and ensure exactly one input was provided.
2. Validate or extract `LessonDraft`, provenance, scope, and `ActionSpec` (rejecting
   fixture/engine/table mismatches with `ACTION_REJECTED`).
3. Record PRIVATE `ExperienceRecord` via `MemoryPort.record_experience`.
4. Run `SharedVerificationPipeline.publish_candidate` and (if enabled by
   `execution_policy`) `SharedVerificationPipeline.verify_and_apply`.
5. Return `ModeResult` containing extracted experience, draft, claims, candidate record,
   verification report, applied lifecycle status, limitations, simulation flags, and
   `state_history`.

## Mode 2 — Solve and Verify (`POST /api/v1/modes/solve-and-verify`)

Inputs: `TaskContext`, `agent_id` (`agent_alpha` or `agent_beta`), `execution_policy`,
optional `idempotency_key`.

- Gamma (`RUNBOOK_ADVERSARIAL_REVIEW`) is rejected with HTTP 403 `ACTION_NOT_PERMITTED`.
- Disabled agents are rejected with HTTP 403 `AGENT_DISABLED`; unknown agents with 404.

Flow:
1. Validate task and resolve enabled non-review agent profile.
2. Request `StarterPack` from `MemoryPort.build_starter_pack(agent_id, task)`.
3. Run `AgentRuntime.run(...)` with bounded tool steps (`<= 3`), untrusted context
   separation, typed action validation, and `ActionExecutorPort.execute_action`.
4. Extract PRIVATE `ExperienceRecord` and untrusted `LessonDraft` via
   `ExperienceExtractor.extract_from_run`.
5. Record private experience via `MemoryPort.record_experience`.
6. Publish candidate and verify/apply through `SharedVerificationPipeline` (per policy).
7. Record `OutcomeFeedback` via `MemoryPort.record_outcome` when a retrieved lesson was
   used.
8. Return complete `ModeResult` (and for `POST /api/v1/tasks/run`, persist `RunResponse`
   in the bounded in-memory `RunManager`).

## Mode 3 — Verify with Runbook (`POST /api/v1/modes/runbook-verify`)

Inputs: `TaskContext`, `runbook: RunbookReference` (must have
`source="CURATED_RUNBOOK_REGISTRY"` and 64-hex `content_hash`), optional `lesson_draft`,
optional `execution_policy`.

Flow:
1. Validate task and curated runbook reference (non-curated sources fail with HTTP 422).
2. Run Gamma via `AgentRuntime.run_runbook_review(...)` with zero tool actions. Runbook
   and lesson text are treated as untrusted evidence only.
3. Produce advisory `GammaReview` (missing preconditions, dangerous generalisations,
   contradictions, further checks).
4. If a candidate lesson is supplied, publish and verify it through
   `SharedVerificationPipeline.verify_and_apply(..., use_runbook=True, runbook=runbook)`.
5. If no lesson is supplied, call `VerifierPort.verify_with_runbook(task, None, runbook)`
   and return runbook evidence comparisons without inventing a lesson.
6. Return `ModeResult` with `gamma_review`, `runbook_comparisons`, report, limitations,
   and applied lifecycle status (if a candidate existed).

## Cold-Start Hand-off (`backend/app/orchestration/agent_handoff.py`)

`AgentHandoffService.handoff_to_agent(agent_id, task, *, from_agent_id=None, execution_policy=None, idempotency_key=None, request_id=None) -> tuple[HandoffRecord, ModeResult]`

- Transfers **only** the shared `TaskContext` (never private episodic experience).
- Rejects Gamma with `AgentRoleNotAllowedError` (403).
- Runs the receiving specialist (e.g., Beta) as an independent Mode 2 execution with a
  fresh `run_id`, requesting its own `StarterPack` from `MemoryPort`.
- Returns a `HandoffRecord` asserting `private_memory_carried=False` alongside the
  resulting `ModeResult`.
