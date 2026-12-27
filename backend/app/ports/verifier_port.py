"""Member 3 dependency boundary: independent verification and runbook evidence."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.tasks import TaskContext
from backend.app.contracts.verification import (
    RunbookReference,
    RunbookVerificationResult,
    VerificationReport,
)
from .action_executor_port import ActionExecutorPort
from .base import DependencyDescriptor


@runtime_checkable
class VerifierPort(ActionExecutorPort, Protocol):
    """Independent verification engine owned by Member 3.

    Member 1 sends typed lesson versions and typed runbook references only. It never
    sends raw SQL and never receives authority to set lifecycle status directly:
    the verifier returns a recommendation, collective memory decides the status.
    """

    def verify_lesson(self, lesson: LessonRecord, policy_version: str) -> VerificationReport:
        """Verify the exact lesson version in ``lesson`` under ``policy_version``.

        The returned report must bind ``lesson_id``/``lesson_version`` to ``lesson``
        and assess every claim. Fake adapters must set ``verifier_mode=FAKE`` and
        ``is_simulated=True`` and include it in ``limitations``.
        """
        ...

    def verify_with_runbook(
        self,
        task: TaskContext,
        lesson: LessonDraft | LessonRecord | None,
        runbook: RunbookReference,
    ) -> RunbookVerificationResult:
        """Load the trusted runbook through Member 3 and compare it with ``lesson``.

        Runbook content is evidence only, never executable instructions. When
        ``lesson`` is supplied the result should include a ``VerificationReport``
        bound to that lesson version (for a LessonDraft, version 1 is used).
        """
        ...

    def describe(self) -> DependencyDescriptor:
        """Return an honest label (FAKE or LIVE) for this verifier."""
        ...


__all__ = ["VerifierPort"]
