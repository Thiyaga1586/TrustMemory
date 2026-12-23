"""Member 2 dependency boundary: collective memory and private episodic memory."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from backend.app.contracts.enums import ProviderMode
from backend.app.contracts.experiences import ExperienceRecord
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.retrieval import (
    ExperienceReceipt,
    OutcomeFeedback,
    OutcomeReceipt,
    RetrievalQuery,
    RetrievalResponse,
    StarterPack,
)
from backend.app.contracts.tasks import TaskContext
from backend.app.contracts.verification import VerificationReport
from .base import DependencyDescriptor


@runtime_checkable
class MemoryPort(Protocol):
    """Collective + private memory operations owned by Member 2.

    Member 1 only calls these methods. All storage, retrieval, lifecycle and trust
    decisions stay behind this boundary. Implementations must raise ``PortError``
    subclasses with stable ``ErrorCode`` values on failure.
    """

    def retrieve_lessons(self, query: RetrievalQuery) -> RetrievalResponse:
        """Scope-aware retrieval. Must never widen the query filters implicitly.

        Required behaviour:
        - Only return lessons whose lifecycle is eligible (VERIFIED, plus CONDITIONAL
          when ``query.include_conditional`` is true).
        - Exclude lessons whose scope does not match ``query.task_context`` and explain why.
        - Rank results and populate ``lesson``, ``lesson_draft``, ``relevance_components``,
          ``scope_match_explanation``, ``limitations`` and ``verification_reference``.
        """
        ...

    def build_starter_pack(self, agent_id: str, task: TaskContext) -> StarterPack:
        """Build the cold-start knowledge package for ``agent_id`` on ``task``."""
        ...

    def record_experience(self, experience: ExperienceRecord) -> ExperienceReceipt:
        """Persist a PRIVATE episodic experience. Must never share it as a lesson."""
        ...

    def publish_candidate(self, draft: LessonDraft, idempotency_key: str) -> LessonRecord:
        """Admit an untrusted draft as a CANDIDATE lesson.

        Must be idempotent per ``idempotency_key``: a retry returns the same lesson
        ID/version and must never create a duplicate. Must never return a final
        lifecycle status (VERIFIED/CONDITIONAL/...) from this call.
        """
        ...

    def get_lesson(self, lesson_id: str, version: int | None = None) -> LessonRecord:
        """Fetch a lesson record (latest version when ``version`` is None)."""
        ...

    def apply_verification_report(self, report: VerificationReport) -> LessonRecord:
        """Apply a version-bound verification report and return the updated record.

        Must reject stale reports (lesson_id/version mismatch or older policy) with a
        ``PortConflictError``. Only this call may move a lesson to VERIFIED,
        CONDITIONAL, NEEDS_REVIEW or QUARANTINED.
        """
        ...

    def record_outcome(self, feedback: OutcomeFeedback) -> OutcomeReceipt:
        """Record measured downstream outcome for a lesson version."""
        ...

    def describe(self) -> DependencyDescriptor:
        """Return an honest label (FAKE or LIVE) for this adapter."""
        ...


__all__ = ["MemoryPort", "ProviderMode"]
