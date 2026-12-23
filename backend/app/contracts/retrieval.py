"""Retrieval, StarterPack and outcome-feedback contracts exchanged with Member 2."""

from __future__ import annotations

import hashlib

from pydantic import Field, model_validator

from .base import (
    Identifier,
    MediumText,
    ShortText,
    StrictModel,
    Timestamp,
    VersionedModel,
    utc_now,
)
from .enums import OutcomeType, ProviderMode, ScopeMatchLevel, Visibility
from .lessons import LessonDraft, LessonReference, LessonScope
from .tasks import TaskContext


def _assert_mode(mode: ProviderMode, is_simulated: bool, *, what: str) -> None:
    if mode is ProviderMode.FAKE and not is_simulated:
        raise ValueError(f"{what}: FAKE memory mode must set is_simulated=True")
    if is_simulated and mode is not ProviderMode.FAKE:
        raise ValueError(f"{what}: is_simulated=True requires memory_mode=FAKE")


def task_context_hash(task: TaskContext) -> str:
    """Deterministic SHA-256 of the canonical task context."""
    payload = task.model_dump_json(exclude_none=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class RelevanceComponents(StrictModel):
    """Component scores computed by Member 2's retrieval/scoring engine (0..1 each)."""

    semantic_similarity: float = Field(ge=0.0, le=1.0)
    scope_compatibility: float = Field(ge=0.0, le=1.0)
    lifecycle_factor: float = Field(ge=0.0, le=1.0)
    combined: float = Field(ge=0.0, le=1.0)


class RetrievalQuery(VersionedModel):
    """Scope-aware retrieval request sent to MemoryPort."""

    request_id: Identifier
    agent_id: Identifier
    task_context: TaskContext
    query_text: MediumText
    top_k: int = Field(default=3, ge=1, le=10)
    include_conditional: bool = False


class RetrievalResult(StrictModel):
    """One scope-checked lesson returned to an agent, with explanation and limitations."""

    lesson: LessonReference
    lesson_draft: LessonDraft
    rank: int = Field(ge=1, le=10)
    relevance_components: RelevanceComponents
    scope_match_explanation: str = Field(min_length=5, max_length=1000)
    limitations: list[ShortText] = Field(default_factory=list, max_length=10)
    verification_reference: Identifier | None = None

    @model_validator(mode="after")
    def _validate(self) -> "RetrievalResult":
        if self.lesson.title != self.lesson_draft.title:
            raise ValueError("lesson.title must match lesson_draft.title")
        if self.lesson.lifecycle_status.value == "VERIFIED" and not self.verification_reference:
            raise ValueError("VERIFIED lessons must carry a verification_reference")
        return self


class ExcludedLesson(StrictModel):
    """Why a lesson was deliberately not included in a StarterPack."""

    lesson_id: Identifier
    version: int = Field(ge=1)
    reason: MediumText


class RetrievalResponse(VersionedModel):
    request_id: Identifier
    results: list[RetrievalResult] = Field(default_factory=list, max_length=10)
    total_considered: int = Field(ge=0)
    excluded_count: int = Field(ge=0)
    excluded_reasons: list[ShortText] = Field(default_factory=list, max_length=10)
    memory_snapshot_version: ShortText
    memory_mode: ProviderMode = ProviderMode.LIVE
    is_simulated: bool = False
    retrieved_at: Timestamp = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _validate(self) -> "RetrievalResponse":
        _assert_mode(self.memory_mode, self.is_simulated, what="RetrievalResponse")
        ranks = [item.rank for item in self.results]
        if len(set(ranks)) != len(ranks):
            raise ValueError("result ranks must be unique")
        return self


class StarterPack(VersionedModel):
    """Cold-start knowledge package built for an agent with no private memory."""

    pack_id: Identifier
    pack_version: int = Field(default=1, ge=1)
    agent_id: Identifier
    task_context_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    lessons: list[RetrievalResult] = Field(default_factory=list, max_length=10)
    excluded_lessons: list[ExcludedLesson] = Field(default_factory=list, max_length=20)
    onboarding_notes: list[ShortText] = Field(default_factory=list, max_length=10)
    generated_at: Timestamp = Field(default_factory=utc_now)
    memory_snapshot_version: ShortText
    memory_mode: ProviderMode = ProviderMode.LIVE
    is_simulated: bool = False

    @model_validator(mode="after")
    def _validate(self) -> "StarterPack":
        _assert_mode(self.memory_mode, self.is_simulated, what="StarterPack")
        return self


class OutcomeFeedback(VersionedModel):
    """Measured downstream outcome for a lesson used by an agent."""

    feedback_id: Identifier
    agent_id: Identifier
    run_id: Identifier
    lesson_id: Identifier
    lesson_version: int = Field(ge=1)
    scope: LessonScope
    outcome: OutcomeType
    metrics: dict[str, float] = Field(default_factory=dict, max_length=12)
    reason: str = Field(min_length=3, max_length=1000)
    created_at: Timestamp = Field(default_factory=utc_now)


class ExperienceReceipt(VersionedModel):
    """Acknowledgement from MemoryPort.record_experience. Experience stays PRIVATE."""

    receipt_id: Identifier
    experience_id: Identifier
    recorded: bool
    visibility: Visibility = Visibility.PRIVATE
    recorded_at: Timestamp = Field(default_factory=utc_now)
    memory_mode: ProviderMode = ProviderMode.LIVE
    is_simulated: bool = False

    @model_validator(mode="after")
    def _validate(self) -> "ExperienceReceipt":
        _assert_mode(self.memory_mode, self.is_simulated, what="ExperienceReceipt")
        return self


class OutcomeReceipt(VersionedModel):
    """Acknowledgement from MemoryPort.record_outcome."""

    receipt_id: Identifier
    feedback_id: Identifier
    recorded: bool
    recorded_at: Timestamp = Field(default_factory=utc_now)
    memory_mode: ProviderMode = ProviderMode.LIVE
    is_simulated: bool = False

    @model_validator(mode="after")
    def _validate(self) -> "OutcomeReceipt":
        _assert_mode(self.memory_mode, self.is_simulated, what="OutcomeReceipt")
        return self
