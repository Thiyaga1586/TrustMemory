# Experience & Lesson Extraction

Implemented in `backend/app/agents/extractor.py` (`ExperienceExtractor`).

Extraction converts completed agent runs, structured extraction model responses, or
external trace payloads into:

1. **`ExperienceRecord`** — always `visibility = Visibility.PRIVATE`. Never promoted
   directly to shared memory.
2. **`LessonDraft`** (optional) — untrusted candidate input containing atomic, testable
   `LessonClaim` entries, `LessonScope`, typed `ActionSpec`, preconditions,
   avoid conditions, and full `Provenance`.

## Authority & Honesty Rules

- A `LessonDraft` cannot contain lifecycle status, verifier verdict, confidence score,
  or trust score (`StrictModel` with `extra="forbid"` rejects them).
- Raw SQL, shell commands, or code are never converted into executable actions.
- If an agent reports `SUCCESS` without a completed executor result, extraction refuses
  to convert that unsupported claim into a lesson.
- All scopes are conditional on the verified `TaskContext` metadata (`database_engine`,
  `fault_type`, `workload_profile`, `query_template_id`, `row_count_band`,
  `fixture_id`) — broad claims like *"indexes improve database performance"* are never
  emitted.
- If the source lacks sufficient evidence, extraction abstains (`lesson_draft=None`).

## Public Methods

- `extract_from_run(*, profile, task, run, applied_lesson=None) -> ExtractionOutcome`
  - Captures task context, observations, failed attempts, successful tool steps,
    executed remediation, environment scope, trace reference, and model provenance.
  - Emits atomic claims typed by `ClaimType` (`PERFORMANCE`, `CORRECTNESS`, `SAFETY`,
    `SCOPE`) and `ClaimCriticality` (`CRITICAL`, `IMPORTANT`, `INFORMATIONAL`).
- `draft_from_extraction_response(response, *, task, provenance) -> LessonDraft`
  - Validates an `ExtractionResponse` returned by `AgentRuntime.extract_text` when
    processing raw untrusted prose (`lesson_text` or `external_trace`).
  - Raises `ExtractionError` (HTTP 422) if the model abstained or returned incomplete
    fields.
- `draft_from_external_trace_payload(payload, *, task, provenance) -> LessonDraft`
  - Converts a strictly validated JSON `ExternalTracePayload` into a `LessonDraft`
    without needing a model call.

## Provenance Fields (`make_provenance`)

Every extracted record preserves:
- `source_agent_id`
- `source_run_id`
- `source_task_id`
- `source_type`
- `source_reference`
- `created_at` (UTC)
- `prompt_version`
- `provider`
- `model_id`
- `execution_trace_reference`
