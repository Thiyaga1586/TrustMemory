# Shared Contract Freeze — v1.0.0

Branch: `integration/two-day-full-product` · Git tag: `contract-freeze-v1.0.0` · Commit SHA: recorded by the tag (see `git rev-parse contract-freeze-v1.0.0^{commit}` and `docs/member1/handoff.md`).

Status: **FROZEN FOR REVIEW.** Implemented by Member 1 as the agreed baseline. Members 2 and 3
must review and approve (or request a versioned change) before implementation branches diverge
from this commit.

## What is frozen

| Path | Contents |
| --- | --- |
| `backend/app/contracts/base.py` | `StrictModel` (`extra="forbid"`, `validate_assignment`, `str_strip_whitespace`), UTC timestamp validation, identifier/text types, secret guards, `SCHEMA_VERSION = "1.0.0"`, hard tool-step limit = 3 |
| `backend/app/contracts/enums.py` | Canonical enums: `FaultType`, `WorkloadProfile`, `DatabaseEngine`, `TableSizeBand`, `LessonLifecycleStatus`, `AgentRunStatus`, `AgentRole`, `AgentStage`, `TraceEventType`, `ExecutionMode`, `ClaimType`, `ClaimCriticality`, `ClaimVerdict`, `EvidenceType`, `LifecycleRecommendation`, `ProviderMode`, `ActionName`, etc. |
| `backend/app/contracts/actions.py` | Discriminated `ActionSpec` union (`create_index`, `analyze_table`, `retry_with_backoff`, `cache_read_query`), `ToolExecutionResult` |
| `backend/app/contracts/tasks.py` | `TaskContext` |
| `backend/app/contracts/traces.py` | `TraceEvent` with secret/size guarded JSON payload |
| `backend/app/contracts/agents.py` | `AgentProfile`, `MemoryPolicy`, `AgentRun`, `ModelMetadata`, `MemoryUsageSummary` |
| `backend/app/contracts/experiences.py` | `ExperienceRecord` (always `PRIVATE`), `EnvironmentScope` |
| `backend/app/contracts/lessons.py` | `LessonClaim`, `LessonScope`, `LessonDraft` (untrusted, no status/verdict/confidence/trust fields), `LessonRecord` (memory-owned authority) |
| `backend/app/contracts/provenance.py` | `Provenance` |
| `backend/app/contracts/retrieval.py` | `RetrievalQuery`, `RetrievalResult`, `RetrievalResponse`, `StarterPack`, `OutcomeFeedback`, receipts |
| `backend/app/contracts/verification.py` | `EvidenceRecord`, `ClaimAssessment`, `VerificationReport` (version-bound, fake-labelled), `RunbookReference`, `RunbookClaimComparison`, `RunbookVerificationResult` |
| `backend/app/contracts/modes.py` | `RunRequest`, `RunResponse`, `Mode1Request`, `Mode2Request`, `Mode3Request`, `ModeResult`, `ExternalTraceInput`, `ExternalTracePayload` |
| `backend/app/contracts/providers.py` | `ProviderRequest`, `ProviderResponse`, `ProviderUsage` |
| `backend/app/contracts/errors.py` | `ErrorCode`, `StructuredError`, `ErrorResponse`, `AgentExecutionFailure`, `ProviderError` |
| `backend/app/ports/` | `MemoryPort`, `VerifierPort`, `ActionExecutorPort`, `ProviderPort`, `DependencyDescriptor`, `PortError` hierarchy |
| `backend/app/contracts/fixtures/valid/*.json` | 47 valid example payloads (one or more per model) |
| `backend/app/contracts/fixtures/invalid/*.json` | 12 invalid payloads proving rejection |
| `backend/tests/contracts/test_contracts.py` | Contract validation, round-trip, security and authority tests (82 tests) |
| `scripts/member1/build_contract_fixtures.py` | Regenerates fixtures from typed instances |

## Invariants Members 2 and 3 can rely on

1. **Action allow-list only.** No contract accepts SQL, shell or code. `ActionSpec` is a
   discriminated union; `action_id` must be one of the four `ActionName` values and every
   parameter is bounded. Unknown action IDs and extra parameters are rejected.
2. **No agent status authority.** `LessonDraft` has no lifecycle/verdict/confidence/trust
   fields and rejects unknown extras. Only `MemoryPort.apply_verification_report` (Member 2)
   may change `LessonRecord.lifecycle_status`. `LessonRecord.authority` is
   `MEMBER_2_MEMORY_SERVICE`.
3. **Version-bound verification.** `VerificationReport` carries `lesson_id` +
   `lesson_version` + `policy_version`. Member 2 must reject stale reports.
4. **Simulation is always labelled.**
   - `ToolExecutionResult`, `EvidenceRecord`, `VerificationReport`,
     `RunbookVerificationResult`, `RetrievalResponse`, `StarterPack`, receipts and
     `DependencyDescriptor` carry `FAKE`/`LIVE` and `is_simulated` with a validator
     requiring `FAKE` ⇔ `is_simulated=True`.
   - Member 2's real implementation must return `memory_mode=LIVE, is_simulated=False`.
   - Member 3's real implementation must return `verifier_mode=LIVE, is_simulated=False`.
5. **Private experience only.** `Visibility` only has `PRIVATE`. `ExperienceRecord` is never
   shared directly.
6. **Trace safety.** `TraceEvent.payload` is JSON, size-limited and rejects secret-like keys
   and values (`api_key`, `authorization`, `secret`, `sk-`, `Bearer `, ...).
7. **UTC timestamps only.** Naive datetimes are rejected; aware timestamps are normalised to UTC.
8. **Versioned durable models** inherit `VersionedModel` (`schema_version: Literal["1.0.0"]`).

## What Members 2 and 3 must approve

Members 2 and 3 should confirm, in writing or by approving the freeze PR:

- [ ] Member 2: `MemoryPort` signatures and `LessonRecord` semantics (only memory sets statuses;
      `publish_candidate` is idempotent per `idempotency_key`; `apply_verification_report`
      enforces lesson ID/version + policy binding; `record_experience` persists private records).
- [ ] Member 2: `RetrievalResult` includes `lesson_draft` content in addition to the
      `lesson` reference, and `StarterPack` includes `excluded_lessons` with reasons.
- [ ] Member 2: error signalling via `PortError` subclasses with `ErrorCode` values.
- [ ] Member 3: `VerifierPort` signatures (`verify_lesson(lesson, policy_version)`,
      `execute_action(task, action, run_id, idempotency_key)`, `verify_with_runbook(task, lesson, runbook)`)
      and synchronous execution model.
- [ ] Member 3: `VerificationReport` requirement that SUPPORTED/CONTRADICTED assessments
      carry at least one `evidence_id`, and `recommendation` is only a recommendation.
- [ ] Member 3: `RunbookVerificationResult.report` carries the `VerificationReport` bound to
      the lesson version when a lesson is supplied.
- [ ] Both: `CONTRACT_PACKAGE_VERSION = "1.0.0"` and the fixture set.

## Change control after freeze

- Any breaking change to models, field names, enums, ActionSpec or port signatures bumps
  `CONTRACT_PACKAGE_VERSION` / `SCHEMA_VERSION` (e.g. `1.1.0` / `2.0.0`) and requires approval
  from all three members.
- Additive optional fields with defaults may be proposed as `1.1.0` after review.
- Member 1 never edits Member 2/3-owned code to work around a contract mismatch.

## Verification snapshot (at freeze commit)

```
pytest backend/tests/contracts -q
82 passed
```
