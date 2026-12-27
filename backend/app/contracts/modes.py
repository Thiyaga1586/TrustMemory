"""API-facing request/response contracts and the common ModeResult envelope."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .actions import ActionSpec
from .agents import AgentRun, MemoryUsageSummary
from .base import (
    Identifier,
    LongText,
    MediumText,
    ShortText,
    StrictModel,
    Timestamp,
    VersionedModel,
    utc_now,
)
from .enums import (
    AgentReportedOutcome,
    AgentRunStatus,
    ClaimCriticality,
    ClaimType,
    ClaimVerdict,
    ExecutionMode,
    LessonLifecycleStatus,
    ModeResultStatus,
)
from .errors import AgentExecutionFailure
from .experiences import ExperienceRecord
from .lessons import LessonDraft, LessonReference, LessonRecord
from .retrieval import OutcomeFeedback
from .tasks import TaskContext
from .traces import TraceEvent
from .verification import (
    GammaReview,
    RunbookClaimComparison,
    RunbookReference,
    VerificationReport,
)

# ---------------------------------------------------------------------------
# Task execution API
# ---------------------------------------------------------------------------


class ExecutionPolicy(StrictModel):
    """Per-request execution bounds. Configuration and hard limits still apply."""

    max_tool_steps: int | None = Field(default=None, ge=1, le=3)
    timeout_seconds: float | None = Field(default=None, ge=1.0, le=120.0)
    publish_candidate: bool = True
    request_verification: bool = True


class RunRequest(StrictModel):
    """POST /api/v1/tasks/run request."""

    request_id: Identifier | None = None
    task: TaskContext
    agent_id: Identifier
    mode: ExecutionMode = ExecutionMode.MODE_2_SOLVE_AND_VERIFY
    execution_policy: ExecutionPolicy | None = None
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)


class RunResponse(VersionedModel):
    """POST /api/v1/tasks/run and GET /api/v1/tasks/{run_id} response."""

    request_id: Identifier
    correlation_id: Identifier
    run_id: Identifier
    task_id: Identifier
    agent_id: Identifier
    mode: ExecutionMode
    status: AgentRunStatus
    agent_reported_outcome: AgentReportedOutcome
    verification_status: LessonLifecycleStatus | None = None
    run: AgentRun
    mode_result: "ModeResult | None" = None
    created_at: Timestamp = Field(default_factory=utc_now)


# ---------------------------------------------------------------------------
# Mode inputs
# ---------------------------------------------------------------------------


class ExternalTraceInput(StrictModel):
    """Raw external conversation or execution trace. Always treated as UNTRUSTED data."""

    trace_id: Identifier
    source_kind: Literal["CONVERSATION", "EXECUTION_LOG", "AGENT_TRACE"]
    content: LongText
    source_agent_id: Identifier | None = None
    declared_outcome: AgentReportedOutcome = AgentReportedOutcome.UNKNOWN


class ExternalTracePayload(StrictModel):
    """Structured JSON form accepted inside ExternalTraceInput.content.

    A typed ActionSpec (or none) is required: free-text SQL is never converted into
    an executable action.
    """

    diagnosis: str = Field(min_length=5, max_length=1000)
    proposed_action: ActionSpec | None = None
    observed_result: str = Field(min_length=3, max_length=1000)
    successful_steps: list[ShortText] = Field(default_factory=list, max_length=8)
    failed_attempts: list[ShortText] = Field(default_factory=list, max_length=8)
    agent_reported_outcome: AgentReportedOutcome = AgentReportedOutcome.UNKNOWN
    environment_notes: list[ShortText] = Field(default_factory=list, max_length=8)


class Mode1Request(StrictModel):
    """POST /api/v1/modes/verify-lesson request.

    Exactly one of ``lesson_draft``, ``lesson_text`` or ``external_trace`` is required.
    """

    provider_route: Literal["auto", "local", "groq"] = "auto"
    request_id: Identifier | None = None
    task_context: TaskContext
    lesson_draft: LessonDraft | None = None
    lesson_text: str | None = Field(default=None, min_length=1, max_length=20000)
    external_trace: ExternalTraceInput | None = None
    source_agent_id: Identifier | None = None
    runbook: RunbookReference | None = None
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)

    @model_validator(mode="after")
    def _exactly_one_input(self) -> "Mode1Request":
        provided = [
            name
            for name, value in (
                ("lesson_draft", self.lesson_draft),
                ("lesson_text", self.lesson_text),
                ("external_trace", self.external_trace),
            )
            if value is not None
        ]
        if len(provided) != 1:
            raise ValueError("exactly one of lesson_draft, lesson_text or external_trace must be provided")
        return self


class Mode2Request(StrictModel):
    """POST /api/v1/modes/solve-and-verify request."""

    provider_route: Literal["auto", "local", "groq"] = "auto"
    request_id: Identifier | None = None
    task: TaskContext
    agent_id: Identifier
    execution_policy: ExecutionPolicy | None = None
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)


class Mode3Request(StrictModel):
    """POST /api/v1/modes/runbook-verify request."""

    provider_route: Literal["auto", "local", "groq"] = "auto"
    request_id: Identifier | None = None
    task: TaskContext
    runbook: RunbookReference
    lesson_draft: LessonDraft | None = None
    lesson_record: LessonRecord | None = None
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)

    @model_validator(mode="after")
    def _at_most_one_lesson(self) -> "Mode3Request":
        if self.lesson_draft is not None and self.lesson_record is not None:
            raise ValueError("provide at most one of lesson_draft or lesson_record")
        return self


# ---------------------------------------------------------------------------
# Common ModeResult
# ---------------------------------------------------------------------------


class ClaimOutcomeView(StrictModel):
    """A claim from the lesson paired with its verifier outcome (if any)."""

    claim_id: Identifier
    statement: str = Field(min_length=10, max_length=500)
    claim_type: ClaimType
    criticality: ClaimCriticality
    verdict: ClaimVerdict | None = None
    rationale: str | None = Field(default=None, max_length=1500)
    evidence_ids: list[Identifier] = Field(default_factory=list, max_length=12)
    limitations: list[ShortText] = Field(default_factory=list, max_length=8)


class StateTransitionRecord(StrictModel):
    """Audit record of one orchestration state machine transition."""

    from_state: str = Field(min_length=1, max_length=48)
    to_state: str = Field(min_length=1, max_length=48)
    at: Timestamp = Field(default_factory=utc_now)
    reason: str | None = Field(default=None, max_length=240)


class ModeResult(VersionedModel):
    """Single response envelope shared by Mode 1, Mode 2 and Mode 3."""

    mode: ExecutionMode
    request_id: Identifier
    correlation_id: Identifier
    task_id: Identifier
    agent_id: Identifier
    run_id: Identifier | None = None
    idempotency_key: str = Field(min_length=1, max_length=128)
    status: ModeResultStatus

    input_format: Literal["LESSON_DRAFT", "LESSON_TEXT", "EXTERNAL_TRACE", "AGENT_RUN", "RUNBOOK_REVIEW"] | None = None
    input_excerpt: str | None = Field(default=None, max_length=500)

    extracted_lesson: LessonDraft | None = None
    experience: ExperienceRecord | None = None
    candidate: LessonRecord | None = None
    verification_report: VerificationReport | None = None
    verification_requested: bool = False
    verification_applied: bool = False
    lifecycle_status: LessonLifecycleStatus | None = None
    claims: list[ClaimOutcomeView] = Field(default_factory=list, max_length=20)
    limitations: list[str] = Field(default_factory=list, max_length=20)

    runbook: RunbookReference | None = None
    runbook_comparisons: list[RunbookClaimComparison] = Field(default_factory=list, max_length=20)
    gamma_review: GammaReview | None = None

    agent_run: AgentRun | None = None
    agent_reported_outcome: AgentReportedOutcome | None = None
    memory_usage: MemoryUsageSummary | None = None
    applied_lesson: LessonReference | None = None
    outcome_feedback: OutcomeFeedback | None = None

    trace_events: list[TraceEvent] = Field(default_factory=list, max_length=300)
    state_history: list[StateTransitionRecord] = Field(default_factory=list, max_length=80)

    simulated: bool = False
    simulation_notes: list[ShortText] = Field(default_factory=list, max_length=10)
    failure: AgentExecutionFailure | None = None
    created_at: Timestamp = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _validate(self) -> "ModeResult":
        if self.verification_applied:
            if self.verification_report is None or self.lifecycle_status is None or self.candidate is None:
                raise ValueError(
                    "verification_applied requires verification_report, lifecycle_status and candidate"
                )
        if self.lifecycle_status is not None and self.candidate is not None:
            if self.lifecycle_status is not self.candidate.lifecycle_status:
                raise ValueError("lifecycle_status must equal the status returned by memory in candidate")
        for event in self.trace_events:
            if event.task_id != self.task_id:
                raise ValueError("every trace event must belong to the result task")
        return self


# Resolve the forward reference to ModeResult declared above.
RunResponse.model_rebuild()
