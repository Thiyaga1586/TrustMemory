"""Lesson lifecycle service: the single authority over ``LessonLifecycleStatus``.

``apply_verification_report`` follows Member 1's ``FakeMemoryAdapter`` contract:

=========================================  ===========================  ==============================
Check (in order)                           Error                        ErrorCode
=========================================  ===========================  ==============================
lesson unknown                             ``MemoryNotFoundError``      ``INVALID_REQUEST``
version is not the stored current version  ``MemoryConflictError``      ``VERIFICATION_SCOPE_MISMATCH``
policy_version != memory policy            ``MemoryConflictError``      ``VERIFICATION_FAILED``
claims not assessed exactly once           ``MemoryConflictError``      ``VERIFICATION_SCOPE_MISMATCH``
simulated report while not accepted        ``MemoryConflictError``      ``VERIFICATION_FAILED``
mapped status not reachable from current   ``MemoryConflictError``      ``INVALID_STATE_TRANSITION``
=========================================  ===========================  ==============================

Rejected reports for an existing lesson version are still *recorded* as verification
references (``REJECTED_STALE`` / ``REJECTED_INVALID``) together with a
``VERIFICATION_REJECTED`` audit event; that bookkeeping is committed before the error
is raised. Replaying an identical report (same ``verification_id``) is idempotent.
No verification is performed here: the report is Member 3's output.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Mapping
from datetime import datetime

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import LessonLifecycleStatus
from backend.app.contracts.errors import ErrorCode
from backend.app.contracts.lessons import LessonRecord
from backend.app.contracts.verification import VerificationReport
from backend.app.memory.db import (
    MemoryConflictError,
    MemoryDatabase,
    MemoryNotFoundError,
    MemoryValidationError,
    from_db_timestamp,
    to_db_timestamp,
    to_json,
)
from backend.app.memory.enums import AuditEntityType, AuditEventType, VerificationDisposition
from backend.app.memory.repositories import (
    AuditEvent,
    AuditPage,
    AuditRepository,
    LessonRepository,
    append_audit_event,
)
from backend.app.memory.repositories._base import (
    DEFAULT_ACTOR,
    Clock,
    RepositoryBase,
    require_identifier,
    require_key,
    revalidate,
)
from backend.app.memory.repositories.verification_refs import (
    find_verification_reference,
    insert_verification_reference,
)
from backend.app.ports.base import PortError

from .transitions import TransitionDriver, resolve_verification_status, transition_error

#: Same default as Member 1's ``Settings.verification_policy_version`` and fake adapter.
DEFAULT_POLICY_VERSION = "verification-policy-2026.1"


def policy_version_from_env(environ: Mapping[str, str] | None = None) -> str:
    """Read the active policy from ``VERIFICATION_POLICY_VERSION`` (shared with Member 1)."""
    source = os.environ if environ is None else environ
    value = (source.get("VERIFICATION_POLICY_VERSION") or DEFAULT_POLICY_VERSION).strip()
    if not value or len(value) > 64:
        raise MemoryValidationError("VERIFICATION_POLICY_VERSION must be 1-64 characters.")
    return value


class LifecycleService(RepositoryBase):
    """Applies verification reports and controlled manual transitions."""

    def __init__(
        self,
        db: MemoryDatabase,
        *,
        policy_version: str = DEFAULT_POLICY_VERSION,
        accept_simulated_reports: bool = True,
        clock: Clock = utc_now,
        lessons: LessonRepository | None = None,
    ) -> None:
        super().__init__(db, clock=clock)
        if not isinstance(policy_version, str) or not policy_version.strip() or len(policy_version) > 64:
            raise MemoryValidationError("policy_version must be 1-64 characters.")
        self.policy_version = policy_version
        self.accept_simulated_reports = accept_simulated_reports
        self._lessons = lessons or LessonRepository(db, clock=clock)
        self._audit = AuditRepository(db, clock=clock)

    # ===================================================== verification reports
    def apply_verification_report(
        self,
        report: VerificationReport,
        *,
        actor: str = DEFAULT_ACTOR,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> LessonRecord:
        """Bind ``report`` to its stored lesson version and assign the final status."""
        report = revalidate(report, VerificationReport, what="verification report")
        actor = require_key(actor, name="actor")
        canonical = to_json(report)
        now = self._clock()
        pending: PortError | None = None
        result: LessonRecord | None = None

        with self._write(conn) as c:
            existing = find_verification_reference(c, report.verification_id)
            if existing is not None:
                if existing.report_json != canonical:
                    raise MemoryConflictError(
                        "verification_id was already received with a different report.",
                        code=ErrorCode.VERIFICATION_FAILED,
                    )
                if existing.disposition is VerificationDisposition.APPLIED:
                    # Idempotent replay: no new rows, return the version as it stands now.
                    return self._lessons.get_lesson(existing.lesson_id, existing.lesson_version, conn=c)
                pending = self._replayed_rejection(c, report)
            else:
                lesson_row = c.execute(
                    "SELECT current_version FROM lessons WHERE lesson_id = ?", (report.lesson_id,)
                ).fetchone()
                version_exists = lesson_row is not None and c.execute(
                    "SELECT 1 FROM lesson_versions WHERE lesson_id = ? AND version = ?",
                    (report.lesson_id, report.lesson_version),
                ).fetchone() is not None

                if lesson_row is None:
                    pending = MemoryNotFoundError("Verification report references a lesson unknown to memory.")
                    self._audit_rejection(c, report, pending, actor, now, correlation_id, from_status=None)
                elif not version_exists:
                    pending = MemoryConflictError(
                        f"Verification report is bound to lesson version {report.lesson_version}, which does "
                        f"not exist (current version is {int(lesson_row['current_version'])}).",
                        code=ErrorCode.VERIFICATION_SCOPE_MISMATCH,
                    )
                    self._audit_rejection(c, report, pending, actor, now, correlation_id, from_status=None)
                else:
                    record = self._lessons.get_lesson(report.lesson_id, report.lesson_version, conn=c)
                    pending, disposition = self._validate(report, record, int(lesson_row["current_version"]))
                    target: LessonLifecycleStatus | None = None
                    if pending is None:
                        target = resolve_verification_status(
                            report.recommendation.recommended_status,
                            {item.claim_id: item.verdict for item in report.claim_assessments},
                            record.draft.claims,
                        )
                        reason = transition_error(record.lifecycle_status, target, TransitionDriver.VERIFICATION)
                        if reason is not None:
                            pending = MemoryConflictError(
                                f"Verification report cannot be applied: {reason}.",
                                code=ErrorCode.INVALID_STATE_TRANSITION,
                            )
                            disposition = VerificationDisposition.REJECTED_INVALID
                    if pending is not None:
                        insert_verification_reference(
                            c, report, disposition=disposition, applied_status=None, received_at=now
                        )
                        self._audit_rejection(
                            c, report, pending, actor, now, correlation_id, from_status=record.lifecycle_status
                        )
                    else:
                        assert target is not None
                        result = self._apply(c, report, record, target, actor, now, correlation_id)

        if pending is not None:
            raise pending
        assert result is not None
        return result

    def _validate(
        self, report: VerificationReport, record: LessonRecord, current_version: int
    ) -> tuple[PortError | None, VerificationDisposition]:
        stale, invalid = VerificationDisposition.REJECTED_STALE, VerificationDisposition.REJECTED_INVALID
        if report.lesson_version != current_version:
            return (
                MemoryConflictError(
                    f"Verification report is bound to lesson version {report.lesson_version} but the stored "
                    f"current version is {current_version}.",
                    code=ErrorCode.VERIFICATION_SCOPE_MISMATCH,
                ),
                stale,
            )
        if report.policy_version != self.policy_version:
            return (
                MemoryConflictError(
                    "Verification report policy_version is stale or does not match the memory policy.",
                    code=ErrorCode.VERIFICATION_FAILED,
                ),
                stale,
            )
        claim_ids = [claim.claim_id for claim in record.draft.claims]
        assessed = [item.claim_id for item in report.claim_assessments]
        if len(assessed) != len(set(assessed)) or set(assessed) != set(claim_ids):
            missing = sorted(set(claim_ids) - set(assessed))
            extra = sorted(set(assessed) - set(claim_ids))
            return (
                MemoryConflictError(
                    "Verification report must assess every lesson claim exactly once "
                    f"(missing={missing[:4]}, extra={extra[:4]}).",
                    code=ErrorCode.VERIFICATION_SCOPE_MISMATCH,
                ),
                invalid,
            )
        if report.is_simulated and not self.accept_simulated_reports:
            return (
                MemoryConflictError(
                    "Simulated (FAKE) verification reports are not accepted by this memory store.",
                    code=ErrorCode.VERIFICATION_FAILED,
                ),
                invalid,
            )
        return None, stale

    def _replayed_rejection(self, c: sqlite3.Connection, report: VerificationReport) -> PortError:
        """Re-derive the original rejection for an identical replay of a rejected report."""
        lesson_row = c.execute("SELECT current_version FROM lessons WHERE lesson_id = ?", (report.lesson_id,)).fetchone()
        if lesson_row is not None:
            record = self._lessons.get_lesson(report.lesson_id, report.lesson_version, conn=c)
            error, _ = self._validate(report, record, int(lesson_row["current_version"]))
            if error is not None:
                return error
            target = resolve_verification_status(
                report.recommendation.recommended_status,
                {item.claim_id: item.verdict for item in report.claim_assessments},
                record.draft.claims,
            )
            reason = transition_error(record.lifecycle_status, target, TransitionDriver.VERIFICATION)
            if reason is not None:
                return MemoryConflictError(
                    f"Verification report cannot be applied: {reason}.", code=ErrorCode.INVALID_STATE_TRANSITION
                )
        return MemoryConflictError(
            "This verification report was previously rejected and cannot be applied under the same "
            "verification_id.",
            code=ErrorCode.VERIFICATION_FAILED,
        )

    def _apply(
        self,
        c: sqlite3.Connection,
        report: VerificationReport,
        record: LessonRecord,
        target: LessonLifecycleStatus,
        actor: str,
        now: datetime,
        correlation_id: str | None,
    ) -> LessonRecord:
        updated_at = max(now, record.updated_at)
        insert_verification_reference(
            c, report, disposition=VerificationDisposition.APPLIED, applied_status=target, received_at=now
        )
        self._update_status(
            c,
            record,
            target,
            updated_at,
            verification_id=report.verification_id,
            verification_policy_version=report.policy_version,
        )
        verdicts = [item.verdict.value for item in report.claim_assessments]
        append_audit_event(
            c,
            event_type=AuditEventType.VERIFICATION_APPLIED,
            entity_type=AuditEntityType.VERIFICATION,
            entity_id=report.verification_id,
            lesson_id=record.lesson_id,
            lesson_version=record.version,
            from_status=record.lifecycle_status,
            to_status=target,
            actor=actor,
            occurred_at=updated_at,
            reason=f"recommendation {report.recommendation.recommended_status.value} mapped to {target.value}",
            details={
                "recommended_status": report.recommendation.recommended_status.value,
                "policy_version": report.policy_version,
                "verifier_version": report.verifier_version,
                "verifier_mode": report.verifier_mode.value,
                "is_simulated": report.is_simulated,
                "supported": verdicts.count("SUPPORTED"),
                "contradicted": verdicts.count("CONTRADICTED"),
                "insufficient": verdicts.count("INSUFFICIENT_EVIDENCE"),
            },
            correlation_id=correlation_id,
        )
        self._audit_transition(
            c,
            record,
            target,
            driver=TransitionDriver.VERIFICATION,
            actor=actor,
            occurred_at=updated_at,
            reason=f"verification {report.verification_id} applied",
            correlation_id=correlation_id,
            extra={"verification_id": report.verification_id},
        )
        return self._lessons.get_lesson(record.lesson_id, record.version, conn=c)

    def _audit_rejection(
        self,
        c: sqlite3.Connection,
        report: VerificationReport,
        error: PortError,
        actor: str,
        now: datetime,
        correlation_id: str | None,
        *,
        from_status: LessonLifecycleStatus | None,
    ) -> None:
        append_audit_event(
            c,
            event_type=AuditEventType.VERIFICATION_REJECTED,
            entity_type=AuditEntityType.VERIFICATION,
            entity_id=report.verification_id,
            lesson_id=report.lesson_id,
            lesson_version=report.lesson_version,
            from_status=from_status,
            to_status=None,
            actor=actor,
            occurred_at=now,
            reason=error.message[:2000],
            details={
                "error_code": error.code.value,
                "policy_version": report.policy_version,
                "recommended_status": report.recommendation.recommended_status.value,
                "is_simulated": report.is_simulated,
            },
            correlation_id=correlation_id,
        )

    # ======================================================= manual transitions
    def transition_status(
        self,
        lesson_id: str,
        version: int,
        to_status: LessonLifecycleStatus,
        *,
        reason: str,
        actor: str = DEFAULT_ACTOR,
        expected_status: LessonLifecycleStatus | None = None,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> LessonRecord:
        """Apply a controlled, non-verification status change (never VERIFIED/CONDITIONAL)."""
        lesson_id = require_identifier(lesson_id, name="lesson_id")
        actor = require_key(actor, name="actor")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise MemoryValidationError("version must be an integer >= 1.")
        try:
            target = LessonLifecycleStatus(to_status)
            expected = None if expected_status is None else LessonLifecycleStatus(expected_status)
        except ValueError:
            raise MemoryValidationError("Unknown lifecycle status.") from None
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 2000:
            raise MemoryValidationError("A manual lifecycle transition requires a reason (1-2000 characters).")
        now = self._clock()

        with self._write(conn) as c:
            record = self._lessons.get_lesson(lesson_id, version, conn=c)
            if expected is not None and record.lifecycle_status is not expected:
                raise MemoryConflictError(
                    f"Lesson status changed concurrently: expected {expected.value}, "
                    f"found {record.lifecycle_status.value}.",
                    code=ErrorCode.INVALID_STATE_TRANSITION,
                )
            problem = transition_error(record.lifecycle_status, target, TransitionDriver.MANUAL)
            if problem is None and target in (LessonLifecycleStatus.VERIFYING, LessonLifecycleStatus.CANDIDATE):
                current = int(
                    c.execute("SELECT current_version FROM lessons WHERE lesson_id = ?", (lesson_id,)).fetchone()[0]
                )
                if version != current:
                    problem = "only the current lesson version can enter or leave verification"
            if problem is not None:
                raise MemoryConflictError(
                    f"Lifecycle transition rejected: {problem}.", code=ErrorCode.INVALID_STATE_TRANSITION
                )
            updated_at = max(now, record.updated_at)
            self._update_status(
                c,
                record,
                target,
                updated_at,
                verification_id=record.verification_id,
                verification_policy_version=record.verification_policy_version,
            )
            self._audit_transition(
                c,
                record,
                target,
                driver=TransitionDriver.MANUAL,
                actor=actor,
                occurred_at=updated_at,
                reason=reason.strip(),
                correlation_id=correlation_id,
            )
            return self._lessons.get_lesson(lesson_id, version, conn=c)

    # ================================================================ queries
    def lifecycle_history(self, lesson_id: str, *, conn: sqlite3.Connection | None = None) -> list[AuditEvent]:
        """Every recorded lifecycle transition of ``lesson_id`` (all versions), oldest first."""
        lesson_id = require_identifier(lesson_id, name="lesson_id")
        return [
            event
            for event in self._audit.events_for_lesson(lesson_id, conn=conn)
            if event.event_type is AuditEventType.LIFECYCLE_TRANSITION
        ]

    def lifecycle_history_page(
        self,
        lesson_id: str,
        *,
        limit: int = 200,
        before_seq: int | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> AuditPage:
        """Bounded page of lifecycle transitions (latest first selected, returned oldest first)."""
        lesson_id = require_identifier(lesson_id, name="lesson_id")
        return self._audit.page_for_lesson(
            lesson_id,
            event_type=AuditEventType.LIFECYCLE_TRANSITION,
            limit=limit,
            before_seq=before_seq,
            conn=conn,
        )

    # ============================================================== internals
    @staticmethod
    def _update_status(
        c: sqlite3.Connection,
        record: LessonRecord,
        target: LessonLifecycleStatus,
        updated_at: datetime,
        *,
        verification_id: str | None,
        verification_policy_version: str | None,
    ) -> None:
        cursor = c.execute(
            """
            UPDATE lesson_versions
               SET lifecycle_status = ?, verification_id = ?, verification_policy_version = ?, updated_at = ?
             WHERE lesson_id = ? AND version = ? AND lifecycle_status = ?
            """,
            (
                target.value,
                verification_id,
                verification_policy_version,
                to_db_timestamp(updated_at),
                record.lesson_id,
                record.version,
                record.lifecycle_status.value,
            ),
        )
        if cursor.rowcount != 1:
            raise MemoryConflictError(
                "Lesson status changed concurrently; retry the transition.",
                code=ErrorCode.INVALID_STATE_TRANSITION,
            )
        lesson_updated = c.execute(
            "SELECT updated_at FROM lessons WHERE lesson_id = ?", (record.lesson_id,)
        ).fetchone()["updated_at"]
        c.execute(
            "UPDATE lessons SET updated_at = ? WHERE lesson_id = ?",
            (to_db_timestamp(max(updated_at, from_db_timestamp(lesson_updated))), record.lesson_id),
        )

    @staticmethod
    def _audit_transition(
        c: sqlite3.Connection,
        record: LessonRecord,
        target: LessonLifecycleStatus,
        *,
        driver: TransitionDriver,
        actor: str,
        occurred_at: datetime,
        reason: str,
        correlation_id: str | None,
        extra: Mapping[str, object] | None = None,
    ) -> None:
        append_audit_event(
            c,
            event_type=AuditEventType.LIFECYCLE_TRANSITION,
            entity_type=AuditEntityType.LESSON_VERSION,
            entity_id=record.lesson_id,
            lesson_id=record.lesson_id,
            lesson_version=record.version,
            from_status=record.lifecycle_status,
            to_status=target,
            actor=actor,
            occurred_at=occurred_at,
            reason=reason[:2000],
            details={"driver": driver.value, **dict(extra or {})},
            correlation_id=correlation_id,
        )


__all__ = ["DEFAULT_POLICY_VERSION", "LifecycleService", "policy_version_from_env"]
