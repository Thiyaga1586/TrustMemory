"""Agent profile, run, and memory-usage contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator, model_validator

from .actions import ActionSpec, ToolExecutionResult
from .base import (
    AGENT_TOOL_STEP_HARD_LIMIT,
    Identifier,
    MediumText,
    ShortText,
    StrictModel,
    Timestamp,
    VersionedModel,
    assert_no_secret_values,
    utc_now,
)
from .enums import (
    ActionName,
    AgentReportedOutcome,
    AgentRole,
    AgentRunStatus,
    AgentStage,
    ExecutionMode,
    MemoryUsageStatus,
    ProviderMode,
    StructuredOutputSchema,
)
from .errors import AgentExecutionFailure
from .lessons import LessonReference
from .traces import TraceEvent


class MemoryPolicy(StrictModel):
    """How an agent profile is allowed to use collective memory."""

    use_starter_pack: bool = True
    retrieval_top_k: int = Field(default=3, ge=1, le=10)
    max_retrieved_lessons: int = Field(default=3, ge=1, le=10)
    include_conditional: bool = False
    require_scope_match: bool = True
    record_experience: bool = True
    record_outcome: bool = True

    @model_validator(mode="after")
    def _validate(self) -> "MemoryPolicy":
        if self.max_retrieved_lessons < self.retrieval_top_k:
            raise ValueError("max_retrieved_lessons must be >= retrieval_top_k")
        return self


class AgentProfile(VersionedModel):
    """Specialist agent definition. Behaviour is data-driven through this profile."""

    agent_id: Identifier
    name: ShortText
    role: AgentRole
    description: str = Field(min_length=10, max_length=800)
    permitted_action_ids: list[ActionName] = Field(default_factory=list, max_length=4)
    provider_profile: str = Field(pattern=r"^[a-z][a-z0-9_\-]{1,31}$")
    prompt_version: Identifier
    profile_version: int = Field(default=1, ge=1, le=1000)
    enabled: bool = True
    memory_policy: MemoryPolicy = Field(default_factory=MemoryPolicy)
    maximum_tool_steps: int = Field(default=AGENT_TOOL_STEP_HARD_LIMIT, ge=0, le=AGENT_TOOL_STEP_HARD_LIMIT)
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
    output_schema_version: Literal["1.0.0"] = "1.0.0"
    created_at: Timestamp = Field(default_factory=utc_now)

    @field_validator("permitted_action_ids")
    @classmethod
    def _unique_actions(cls, value: list[ActionName]) -> list[ActionName]:
        if len(set(value)) != len(value):
            raise ValueError("permitted_action_ids must be unique")
        return value

    @model_validator(mode="after")
    def _validate(self) -> "AgentProfile":
        assert_no_secret_values(
            {"name": self.name, "description": self.description, "provider_profile": self.provider_profile},
            where="agent_profile",
        )
        if self.role is AgentRole.RUNBOOK_ADVERSARIAL_REVIEW:
            if self.permitted_action_ids:
                raise ValueError("RUNBOOK_ADVERSARIAL_REVIEW agents must not be permitted any actions")
            if self.maximum_tool_steps != 0:
                raise ValueError("RUNBOOK_ADVERSARIAL_REVIEW agents must have maximum_tool_steps == 0")
        return self


class ModelMetadata(StrictModel):
    """Provider/model provenance attached to every AgentRun."""

    provider: ShortText
    model_id: ShortText
    provider_mode: ProviderMode
    adapter: ShortText
    prompt_version: Identifier
    temperature: float = Field(ge=0.0, le=2.0)
    request_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    total_model_calls: int = Field(default=0, ge=0, le=12)
    repair_attempts: int = Field(default=0, ge=0, le=1)
    latency_ms: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate(self) -> "ModelMetadata":
        if self.provider_mode is ProviderMode.FAKE and self.total_model_calls > 0:
            # Fake calls are allowed, but the mode label stays FAKE so UIs never present them as live.
            return self
        return self


class MemoryUsageSummary(StrictModel):
    """How collective memory influenced an agent run."""

    status: MemoryUsageStatus = MemoryUsageStatus.NOT_REQUESTED
    retrieved_count: int = Field(default=0, ge=0, le=10)
    applied_lesson_id: Identifier | None = None
    applied_lesson_version: int | None = Field(default=None, ge=1)
    starter_pack_id: Identifier | None = None
    memory_mode: ProviderMode = ProviderMode.LIVE
    is_simulated: bool = False

    @model_validator(mode="after")
    def _validate(self) -> "MemoryUsageSummary":
        if self.memory_mode is ProviderMode.FAKE and not self.is_simulated:
            raise ValueError("FAKE memory usage must set is_simulated=True")
        if self.status is MemoryUsageStatus.APPLIED and (
            self.applied_lesson_id is None or self.applied_lesson_version is None
        ):
            raise ValueError("APPLIED memory usage requires applied_lesson_id and applied_lesson_version")
        if self.status is not MemoryUsageStatus.APPLIED and self.applied_lesson_id is not None:
            raise ValueError("applied_lesson_id is only valid when status is APPLIED")
        return self


class AgentRun(VersionedModel):
    """Complete record of one specialist agent execution."""

    run_id: Identifier
    task_id: Identifier
    agent_id: Identifier
    status: AgentRunStatus
    mode: ExecutionMode
    stage: AgentStage = AgentStage.RECEIVED
    prompt_version: Identifier
    idempotency_key: str = Field(min_length=1, max_length=128)
    memory_used: MemoryUsageSummary = Field(default_factory=MemoryUsageSummary)
    retrieved_lesson_refs: list[LessonReference] = Field(default_factory=list, max_length=10)
    action_requests: list[ActionSpec] = Field(default_factory=list, max_length=AGENT_TOOL_STEP_HARD_LIMIT)
    tool_results: list[ToolExecutionResult] = Field(default_factory=list, max_length=AGENT_TOOL_STEP_HARD_LIMIT)
    trace_events: list[TraceEvent] = Field(default_factory=list, max_length=200)
    agent_reported_outcome: AgentReportedOutcome = AgentReportedOutcome.UNKNOWN
    model_metadata: ModelMetadata
    execution_summary: str | None = Field(default=None, max_length=2000)
    failure: AgentExecutionFailure | None = None
    started_at: Timestamp
    completed_at: Timestamp | None = None
    total_duration_ms: float | None = Field(default=None, ge=0.0)

    @model_validator(mode="after")
    def _validate(self) -> "AgentRun":
        if self.completed_at is not None and self.completed_at < self.started_at:
            raise ValueError("completed_at must not be before started_at")
        if self.status is AgentRunStatus.COMPLETED:
            if self.completed_at is None:
                raise ValueError("COMPLETED runs require completed_at")
            if self.failure is not None:
                raise ValueError("COMPLETED runs must not carry a failure")
        if self.status in (AgentRunStatus.FAILED, AgentRunStatus.TIMEOUT, AgentRunStatus.CANCELLED):
            if self.failure is None:
                raise ValueError(f"{self.status.value} runs require a failure record")
        if self.tool_results and len(self.tool_results) > len(self.action_requests):
            raise ValueError("tool_results cannot outnumber action_requests")
        if self.trace_events:
            for index, event in enumerate(self.trace_events, start=1):
                if event.sequence_number != index:
                    raise ValueError("trace_events must be ordered with contiguous sequence numbers starting at 1")
                if event.run_id != self.run_id or event.agent_id != self.agent_id or event.task_id != self.task_id:
                    raise ValueError("every trace event must match the run, agent and task IDs")
        return self
