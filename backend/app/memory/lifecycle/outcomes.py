"""Measured downstream outcomes (``OutcomeFeedback`` -> ``OutcomeReceipt``).

Outcomes are stored as data for later trust scoring; they never change lifecycle status
here. Member 1 builds them from agent-reported results, so they are feedback, not
independent verification.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import LessonLifecycleStatus, OutcomeType, ProviderMode
from backend.app.contracts.retrieval import OutcomeFeedback, OutcomeReceipt
from backend.app.memory.db import (
    MemoryConflictError,
    MemoryCorruptionError,
    MemoryDatabase,
    MemoryNotFoundError,
    MemoryValidationError,
    from_db_timestamp,
    to_db_timestamp,
    to_json,
)
from backend.app.memory.enums import AuditEntityType, AuditEventType
from backend.app.memory.repositories import append_audit_event
from backend.app.memory.repositories._base import (
    DEFAULT_ACTOR,
    Clock,
    Page,
    RepositoryBase,
    load_model,
    page_of,
    require_identifier,
    require_limit,
    require_offset,
    revalidate,
)

#: Largest outcome page the repository will return.
MAX_OUTCOME_PAGE = 500


def _receipt(feedback_id: str, recorded_at: datetime) -> OutcomeReceipt:
    return OutcomeReceipt(
        receipt_id=f"outcome_receipt_{feedback_id}"[:128],
        feedback_id=feedback_id,
        recorded=True,
        recorded_at=recorded_at,
        memory_mode=ProviderMode.LIVE,
        is_simulated=False,
    )


class OutcomeRepository(RepositoryBase):
    """Persist and read ``OutcomeFeedback`` for specific lesson versions."""

    def __init__(self, db: MemoryDatabase, *, clock: Clock = utc_now, review_on_failure: bool = False):
        super().__init__(db, clock=clock)
        self._review_on_failure = review_on_failure

    def record_outcome(
        self,
        feedback: OutcomeFeedback,
        *,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> OutcomeReceipt:
        """Store feedback for an existing lesson version. Idempotent per ``feedback_id``."""
        feedback = revalidate(feedback, OutcomeFeedback, what="outcome feedback")
        canonical = to_json(feedback)
        now = self._clock()
        with self._write(conn) as c:
            existing = c.execute(
                "SELECT record_json, recorded_at FROM outcomes WHERE feedback_id = ?", (feedback.feedback_id,)
            ).fetchone()
            if existing is not None:
                if existing["record_json"] != canonical:
                    raise MemoryConflictError("feedback_id was already recorded with different content.")
                return _receipt(feedback.feedback_id, from_db_timestamp(existing["recorded_at"]))
            if (
                c.execute(
                    "SELECT 1 FROM lesson_versions WHERE lesson_id = ? AND version = ?",
                    (feedback.lesson_id, feedback.lesson_version),
                ).fetchone()
                is None
            ):
                raise MemoryNotFoundError("Outcome feedback references a lesson version unknown to memory.")
            c.execute(
                """
                INSERT INTO outcomes(
                    feedback_id, agent_id, run_id, lesson_id, lesson_version, outcome, metrics_json, reason,
                    scope_json, record_json, schema_version, created_at, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    feedback.feedback_id,
                    feedback.agent_id,
                    feedback.run_id,
                    feedback.lesson_id,
                    feedback.lesson_version,
                    feedback.outcome.value,
                    to_json(feedback.metrics),
                    feedback.reason,
                    to_json(feedback.scope),
                    canonical,
                    feedback.schema_version,
                    to_db_timestamp(feedback.created_at),
                    to_db_timestamp(now),
                ),
            )
            append_audit_event(
                c,
                event_type=AuditEventType.OUTCOME_RECORDED,
                entity_type=AuditEntityType.OUTCOME,
                entity_id=feedback.feedback_id,
                lesson_id=feedback.lesson_id,
                lesson_version=feedback.lesson_version,
                actor=DEFAULT_ACTOR,
                occurred_at=now,
                reason="downstream outcome feedback recorded (agent-reported, not verification)",
                details={
                    "outcome": feedback.outcome.value,
                    "agent_id": feedback.agent_id,
                    "run_id": feedback.run_id,
                },
                correlation_id=correlation_id,
            )
            if self._review_on_failure and feedback.outcome is OutcomeType.FAILURE:
                from backend.app.memory.lifecycle.service import LifecycleService
                from backend.app.memory.repositories.lessons import LessonRepository

                lessons = LessonRepository(self._db, clock=self._clock)
                lesson = lessons.get_lesson(feedback.lesson_id, conn=c)
                if (
                    lesson.version == feedback.lesson_version
                    and lesson.draft.scope == feedback.scope
                    and lesson.lifecycle_status
                    in (LessonLifecycleStatus.VERIFIED, LessonLifecycleStatus.CONDITIONAL)
                ):
                    LifecycleService(self._db, clock=self._clock, lessons=lessons).transition_status(
                        lesson.lesson_id,
                        lesson.version,
                        LessonLifecycleStatus.NEEDS_REVIEW,
                        reason="Measured downstream failure triggered independent re-verification requirement",
                        expected_status=lesson.lifecycle_status,
                        correlation_id=correlation_id,
                        conn=c,
                    )
        return _receipt(feedback.feedback_id, now)

    def get_outcome(self, feedback_id: str, *, conn: sqlite3.Connection | None = None) -> OutcomeFeedback:
        feedback_id = require_identifier(feedback_id, name="feedback_id")
        with self._read(conn) as c:
            row = c.execute("SELECT * FROM outcomes WHERE feedback_id = ?", (feedback_id,)).fetchone()
        if row is None:
            raise MemoryNotFoundError("Outcome feedback was not found.")
        return self._reconstruct(row)

    def list_outcomes(
        self, lesson_id: str, *, version: int | None = None, conn: sqlite3.Connection | None = None
    ) -> list[OutcomeFeedback]:
        """Outcomes for a lesson (optionally one version), oldest first."""
        lesson_id = require_identifier(lesson_id, name="lesson_id")
        sql = "SELECT * FROM outcomes WHERE lesson_id = ?"
        params: list[object] = [lesson_id]
        if version is not None:
            if isinstance(version, bool) or not isinstance(version, int) or version < 1:
                raise MemoryValidationError("version must be an integer >= 1.")
            sql += " AND lesson_version = ?"
            params.append(version)
        sql += " ORDER BY created_at, feedback_id"
        with self._read(conn) as c:
            rows = c.execute(sql, params).fetchall()
        return [self._reconstruct(row) for row in rows]

    def list_outcomes_page(
        self,
        lesson_id: str,
        *,
        version: int | None = None,
        limit: int = 100,
        offset: int = 0,
        conn: sqlite3.Connection | None = None,
    ) -> Page[OutcomeFeedback]:
        """One page of ``list_outcomes`` (same order), reading at most ``limit + 1`` rows."""
        lesson_id = require_identifier(lesson_id, name="lesson_id")
        limit = require_limit(limit, maximum=MAX_OUTCOME_PAGE)
        offset = require_offset(offset)
        sql = "SELECT * FROM outcomes WHERE lesson_id = ?"
        params: list[object] = [lesson_id]
        if version is not None:
            if isinstance(version, bool) or not isinstance(version, int) or version < 1:
                raise MemoryValidationError("version must be an integer >= 1.")
            sql += " AND lesson_version = ?"
            params.append(version)
        sql += " ORDER BY created_at, feedback_id LIMIT ? OFFSET ?"
        params += [limit + 1, offset]
        with self._read(conn) as c:
            rows = c.execute(sql, params).fetchall()
        return page_of([self._reconstruct(row) for row in rows], limit=limit, offset=offset)

    @staticmethod
    def _reconstruct(row: sqlite3.Row) -> OutcomeFeedback:
        feedback = load_model(row["record_json"], OutcomeFeedback, what="outcome feedback")
        if (
            feedback.feedback_id != row["feedback_id"]
            or feedback.lesson_id != row["lesson_id"]
            or feedback.lesson_version != row["lesson_version"]
            or feedback.outcome.value != row["outcome"]
        ):
            raise MemoryCorruptionError("Stored outcome columns disagree with its canonical record.")
        return feedback


__all__ = ["MAX_OUTCOME_PAGE", "OutcomeRepository"]
