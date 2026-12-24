"""Conflict storage, review workflow and audit.

* A conflict is bound to **exact lesson versions**. The pair is stored in canonical
  order (smaller ``(lesson_id, version)`` first), and ``conflict_id`` is derived from
  ``(pair, conflict_type)``. Detecting A-vs-B and B-vs-A therefore yields one row, and
  re-running detection never duplicates a conflict, including closed ones (a
  reviewer's decision is not overridden by re-detection on the same versions).
* A new lesson version gets new conflicts; conflicts on older versions stay as
  history and are reported as not current (``is_current``).
* Status changes are audited in the same transaction. Resolving a conflict records
  the reviewer's decision only: it **never** changes lesson lifecycle status (no
  automatic quarantine/deprecation). Applying a decision is a separate, explicit
  ``LifecycleService`` call.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from backend.app.contracts.base import utc_now
from backend.app.contracts.errors import ErrorCode
from backend.app.memory.db import (
    MemoryConflictError,
    MemoryDatabase,
    MemoryNotFoundError,
    MemoryValidationError,
    from_db_timestamp,
    to_db_timestamp,
    to_json,
)
from backend.app.memory.enums import (
    CLOSED_CONFLICT_STATUSES,
    AuditEntityType,
    AuditEventType,
    ConflictResolution,
    ConflictSeverity,
    ConflictStatus,
    ConflictType,
)
from backend.app.memory.repositories._base import (
    Clock,
    Page,
    RepositoryBase,
    page_of,
    require_identifier,
    require_key,
    require_limit,
    require_offset,
)
from backend.app.memory.repositories.audit import AuditEvent, AuditPage, AuditRepository, append_audit_event

from .detection import ConflictFinding

DEFAULT_DETECTOR = "member2_conflict_detector"
DEFAULT_REVIEWER = "member2_conflict_reviewer"

CS = ConflictStatus
#: Allowed review transitions. Closed conflicts can only be reopened.
CONFLICT_TRANSITIONS: Mapping[ConflictStatus, frozenset[ConflictStatus]] = {
    CS.OPEN: frozenset({CS.UNDER_REVIEW, CS.RESOLVED, CS.DISMISSED}),
    CS.UNDER_REVIEW: frozenset({CS.OPEN, CS.RESOLVED, CS.DISMISSED}),
    CS.RESOLVED: frozenset({CS.OPEN}),
    CS.DISMISSED: frozenset({CS.OPEN}),
}
ACTIVE_STATUSES = frozenset({CS.OPEN, CS.UNDER_REVIEW})


def conflict_id_for(
    conflict_type: ConflictType, lesson: tuple[str, int], other: tuple[str, int] | None
) -> str:
    first, second = canonical_pair(lesson, other)
    raw = f"{conflict_type.value}|{first[0]}|{first[1]}|{second[0] if second else ''}|{second[1] if second else ''}"
    return f"conflict_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]}"


def canonical_pair(
    lesson: tuple[str, int], other: tuple[str, int] | None
) -> tuple[tuple[str, int], tuple[str, int] | None]:
    if other is None or lesson <= other:
        return lesson, other
    return other, lesson


@dataclass(frozen=True)
class ConflictRecord:
    conflict_id: str
    conflict_type: ConflictType
    status: ConflictStatus
    severity: ConflictSeverity
    lesson_id: str
    lesson_version: int
    other_lesson_id: str | None
    other_lesson_version: int | None
    description: str
    evidence: Mapping[str, Any]
    detected_by: str
    detected_at: datetime
    updated_at: datetime
    resolution: ConflictResolution | None
    resolution_notes: str | None
    resolved_by: str | None
    resolved_at: datetime | None
    is_current: bool  # every affected version is still its lesson's current version

    @property
    def affected_versions(self) -> tuple[tuple[str, int], ...]:
        pairs = [(self.lesson_id, self.lesson_version)]
        if self.other_lesson_id is not None and self.other_lesson_version is not None:
            pairs.append((self.other_lesson_id, self.other_lesson_version))
        return tuple(pairs)

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES


@dataclass(frozen=True)
class ConflictWriteResult:
    record: ConflictRecord
    created: bool


#: Largest conflict page the repository will return.
MAX_CONFLICT_PAGE = 1000

#: True when every affected version is still its lesson's current version.
_IS_CURRENT = """(
       (SELECT current_version FROM lessons WHERE lesson_id = c.lesson_id) = c.lesson_version
       AND (c.other_lesson_id IS NULL
            OR (SELECT current_version FROM lessons WHERE lesson_id = c.other_lesson_id) = c.other_lesson_version)
)"""

_SELECT = f"""
SELECT c.*, {_IS_CURRENT} AS is_current
FROM conflicts AS c
"""


class ConflictRepository(RepositoryBase):
    def __init__(self, db: MemoryDatabase, *, clock: Clock = utc_now) -> None:
        super().__init__(db, clock=clock)
        self._audit = AuditRepository(db)

    # ------------------------------------------------------------------ writes
    def record_finding(
        self,
        finding: ConflictFinding,
        *,
        detected_by: str = DEFAULT_DETECTOR,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> ConflictWriteResult:
        """Store a finding once; an existing conflict for the same versions/type is returned as-is."""
        detected_by = require_key(detected_by, name="detected_by")
        if not isinstance(finding, ConflictFinding):
            raise MemoryValidationError("record_finding requires a ConflictFinding.")
        first, second = canonical_pair(finding.lesson, finding.other)
        conflict_id = conflict_id_for(finding.conflict_type, finding.lesson, finding.other)
        description = finding.description.strip()
        if not 5 <= len(description) <= 2000:
            raise MemoryValidationError("Conflict description must be 5-2000 characters.")
        now = self._clock()
        with self._write(conn) as c:
            cursor = c.execute(
                """
                INSERT INTO conflicts(conflict_id, lesson_id, lesson_version, other_lesson_id, other_lesson_version,
                                      conflict_type, status, severity, description, evidence_json, detected_by,
                                      detected_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?, ?, ?, ?)
                ON CONFLICT DO NOTHING
                """,
                (
                    conflict_id,
                    first[0],
                    first[1],
                    second[0] if second else None,
                    second[1] if second else None,
                    finding.conflict_type.value,
                    finding.severity.value,
                    description,
                    to_json(dict(finding.evidence)),
                    detected_by,
                    to_db_timestamp(now),
                    to_db_timestamp(now),
                ),
            )
            created = cursor.rowcount == 1
            if created:
                append_audit_event(
                    c,
                    event_type=AuditEventType.CONFLICT_DETECTED,
                    entity_type=AuditEntityType.CONFLICT,
                    entity_id=conflict_id,
                    actor=detected_by,
                    occurred_at=now,
                    lesson_id=first[0],
                    lesson_version=first[1],
                    reason=description,
                    details={
                        "conflict_type": finding.conflict_type.value,
                        "severity": finding.severity.value,
                        "affected_versions": [list(first)] + ([list(second)] if second else []),
                    },
                    correlation_id=correlation_id,
                )
            record = self._get(c, conflict_id)
        return ConflictWriteResult(record=record, created=created)

    def start_review(
        self,
        conflict_id: str,
        *,
        actor: str = DEFAULT_REVIEWER,
        reason: str | None = None,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> ConflictRecord:
        return self._change_status(
            conflict_id, CS.UNDER_REVIEW, actor=actor, reason=reason, correlation_id=correlation_id, conn=conn
        )

    def resolve(
        self,
        conflict_id: str,
        resolution: ConflictResolution,
        *,
        notes: str,
        actor: str = DEFAULT_REVIEWER,
        expected_status: ConflictStatus | None = None,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> ConflictRecord:
        """Close as RESOLVED with a decision. Records the decision only; lessons are untouched."""
        resolution = _resolution(resolution)
        if resolution is ConflictResolution.FALSE_POSITIVE:
            raise MemoryValidationError("Use dismiss() for FALSE_POSITIVE conflicts.")
        return self._change_status(
            conflict_id, CS.RESOLVED, actor=actor, reason=notes, resolution=resolution,
            expected_status=expected_status, correlation_id=correlation_id, conn=conn,
        )

    def dismiss(
        self,
        conflict_id: str,
        *,
        notes: str,
        actor: str = DEFAULT_REVIEWER,
        expected_status: ConflictStatus | None = None,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> ConflictRecord:
        """Close as DISMISSED (resolution FALSE_POSITIVE)."""
        return self._change_status(
            conflict_id, CS.DISMISSED, actor=actor, reason=notes, resolution=ConflictResolution.FALSE_POSITIVE,
            expected_status=expected_status, correlation_id=correlation_id, conn=conn,
        )

    def reopen(
        self,
        conflict_id: str,
        *,
        reason: str,
        actor: str = DEFAULT_REVIEWER,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> ConflictRecord:
        return self._change_status(
            conflict_id, CS.OPEN, actor=actor, reason=reason, correlation_id=correlation_id, conn=conn
        )

    def _change_status(
        self,
        conflict_id: str,
        target: ConflictStatus,
        *,
        actor: str,
        reason: str | None,
        resolution: ConflictResolution | None = None,
        expected_status: ConflictStatus | None = None,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> ConflictRecord:
        conflict_id = require_identifier(conflict_id, name="conflict_id")
        actor = require_key(actor, name="actor")
        closing = target in CLOSED_CONFLICT_STATUSES
        if reason is not None:
            reason = reason.strip()
        if (closing or target is CS.OPEN) and not reason:
            raise MemoryValidationError("Closing or reopening a conflict requires notes/reason.")
        if reason is not None and len(reason) > 2000:
            raise MemoryValidationError("Conflict notes must be at most 2000 characters.")
        now = self._clock()
        with self._write(conn) as c:
            current = self._get(c, conflict_id)
            if expected_status is not None and current.status is not ConflictStatus(expected_status):
                raise MemoryConflictError(
                    f"Conflict is {current.status.value}, expected {ConflictStatus(expected_status).value}.",
                    code=ErrorCode.INVALID_STATE_TRANSITION,
                )
            if target not in CONFLICT_TRANSITIONS[current.status]:
                raise MemoryConflictError(
                    f"Conflict status cannot change from {current.status.value} to {target.value}.",
                    code=ErrorCode.INVALID_STATE_TRANSITION,
                )
            c.execute(
                """
                UPDATE conflicts
                   SET status = ?, resolution = ?, resolution_notes = ?, resolved_by = ?, resolved_at = ?,
                       updated_at = ?
                 WHERE conflict_id = ? AND status = ?
                """,
                (
                    target.value,
                    resolution.value if closing and resolution else None,
                    reason if closing else None,
                    actor if closing else None,
                    to_db_timestamp(now) if closing else None,
                    to_db_timestamp(now),
                    conflict_id,
                    current.status.value,
                ),
            )
            details = {"from_status": current.status.value, "to_status": target.value}
            if closing:
                details["resolution"] = resolution.value if resolution else None
            append_audit_event(
                c,
                event_type=AuditEventType.CONFLICT_RESOLVED if closing else AuditEventType.CONFLICT_STATUS_CHANGED,
                entity_type=AuditEntityType.CONFLICT,
                entity_id=conflict_id,
                actor=actor,
                occurred_at=now,
                lesson_id=current.lesson_id,
                lesson_version=current.lesson_version,
                reason=reason,
                details=details,
                correlation_id=correlation_id,
            )
            return self._get(c, conflict_id)

    # ------------------------------------------------------------------ reads
    def get_conflict(self, conflict_id: str, *, conn: sqlite3.Connection | None = None) -> ConflictRecord:
        conflict_id = require_identifier(conflict_id, name="conflict_id")
        with self._read(conn) as c:
            return self._get(c, conflict_id)

    def list_conflicts(
        self,
        *,
        status: ConflictStatus | None = None,
        lesson_id: str | None = None,
        conflict_type: ConflictType | None = None,
        severity: ConflictSeverity | None = None,
        current_only: bool = False,
        limit: int = 200,
        offset: int = 0,
        conn: sqlite3.Connection | None = None,
    ) -> list[ConflictRecord]:
        """Newest first. ``lesson_id`` matches either side of the pair.

        All filters, including ``current_only``, are applied in SQL before ``limit``, so a
        page is only short when fewer matching conflicts exist.
        """
        return self.list_conflicts_page(
            status=status,
            lesson_id=lesson_id,
            conflict_type=conflict_type,
            severity=severity,
            current_only=current_only,
            limit=limit,
            offset=offset,
            conn=conn,
        ).items

    def list_conflicts_page(
        self,
        *,
        status: ConflictStatus | None = None,
        lesson_id: str | None = None,
        conflict_type: ConflictType | None = None,
        severity: ConflictSeverity | None = None,
        current_only: bool = False,
        limit: int = 200,
        offset: int = 0,
        conn: sqlite3.Connection | None = None,
    ) -> Page[ConflictRecord]:
        """``list_conflicts`` as a page with an exact ``has_more`` (reads ``limit + 1`` rows)."""
        limit = require_limit(limit, maximum=MAX_CONFLICT_PAGE)
        offset = require_offset(offset)
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            clauses.append("c.status = ?")
            params.append(ConflictStatus(status).value)
        if conflict_type is not None:
            clauses.append("c.conflict_type = ?")
            params.append(ConflictType(conflict_type).value)
        if severity is not None:
            clauses.append("c.severity = ?")
            params.append(ConflictSeverity(severity).value)
        if lesson_id is not None:
            lesson_id = require_identifier(lesson_id, name="lesson_id")
            clauses.append("(c.lesson_id = ? OR c.other_lesson_id = ?)")
            params += [lesson_id, lesson_id]
        if current_only:
            clauses.append(_IS_CURRENT)
        sql = _SELECT + (" WHERE " + " AND ".join(clauses) if clauses else "")
        sql += " ORDER BY c.detected_at DESC, c.conflict_id LIMIT ? OFFSET ?"
        params += [limit + 1, offset]
        with self._read(conn) as c:
            rows = [self._row(row) for row in c.execute(sql, params)]
        return page_of(rows, limit=limit, offset=offset)

    def list_superseded(
        self, *, lesson_id: str | None = None, limit: int | None = None, conn: sqlite3.Connection | None = None
    ) -> list[ConflictRecord]:
        """Active (OPEN/UNDER_REVIEW) conflicts on versions that are no longer current, newest first.

        Unbounded unless ``limit`` is given (the HTTP layer always passes one).
        """
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
            raise MemoryValidationError("limit must be an integer >= 1.")
        clauses = [f"c.status IN ({', '.join('?' for _ in ACTIVE_STATUSES)})", f"NOT {_IS_CURRENT}"]
        params: list[Any] = sorted(status.value for status in ACTIVE_STATUSES)
        if lesson_id is not None:
            lesson_id = require_identifier(lesson_id, name="lesson_id")
            clauses.append("(c.lesson_id = ? OR c.other_lesson_id = ?)")
            params += [lesson_id, lesson_id]
        sql = _SELECT + " WHERE " + " AND ".join(clauses) + " ORDER BY c.detected_at DESC, c.conflict_id"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._read(conn) as c:
            return [self._row(row) for row in c.execute(sql, params)]

    def count_superseded(self, *, lesson_id: str | None = None, conn: sqlite3.Connection | None = None) -> int:
        clauses = [f"c.status IN ({', '.join('?' for _ in ACTIVE_STATUSES)})", f"NOT {_IS_CURRENT}"]
        params: list[Any] = sorted(status.value for status in ACTIVE_STATUSES)
        if lesson_id is not None:
            lesson_id = require_identifier(lesson_id, name="lesson_id")
            clauses.append("(c.lesson_id = ? OR c.other_lesson_id = ?)")
            params += [lesson_id, lesson_id]
        sql = "SELECT COUNT(*) FROM conflicts AS c WHERE " + " AND ".join(clauses)
        with self._read(conn) as c:
            return int(c.execute(sql, params).fetchone()[0])

    def history(self, conflict_id: str) -> list[AuditEvent]:
        conflict_id = require_identifier(conflict_id, name="conflict_id")
        return self._audit.events_for_entity(AuditEntityType.CONFLICT, conflict_id)

    def history_page(self, conflict_id: str, *, limit: int = 200, before_seq: int | None = None) -> AuditPage:
        conflict_id = require_identifier(conflict_id, name="conflict_id")
        return self._audit.page_for_entity(AuditEntityType.CONFLICT, conflict_id, limit=limit, before_seq=before_seq)

    def _get(self, c: sqlite3.Connection, conflict_id: str) -> ConflictRecord:
        row = c.execute(_SELECT + " WHERE c.conflict_id = ?", (conflict_id,)).fetchone()
        if row is None:
            raise MemoryNotFoundError("Conflict was not found in collective memory.")
        return self._row(row)

    @staticmethod
    def _row(row: sqlite3.Row) -> ConflictRecord:
        return ConflictRecord(
            conflict_id=row["conflict_id"],
            conflict_type=ConflictType(row["conflict_type"]),
            status=ConflictStatus(row["status"]),
            severity=ConflictSeverity(row["severity"]),
            lesson_id=row["lesson_id"],
            lesson_version=int(row["lesson_version"]),
            other_lesson_id=row["other_lesson_id"],
            other_lesson_version=None if row["other_lesson_version"] is None else int(row["other_lesson_version"]),
            description=row["description"],
            evidence=json.loads(row["evidence_json"]),
            detected_by=row["detected_by"],
            detected_at=from_db_timestamp(row["detected_at"]),
            updated_at=from_db_timestamp(row["updated_at"]),
            resolution=None if row["resolution"] is None else ConflictResolution(row["resolution"]),
            resolution_notes=row["resolution_notes"],
            resolved_by=row["resolved_by"],
            resolved_at=None if row["resolved_at"] is None else from_db_timestamp(row["resolved_at"]),
            is_current=bool(row["is_current"]),
        )


def _resolution(value: Any) -> ConflictResolution:
    try:
        return ConflictResolution(value)
    except ValueError:
        raise MemoryValidationError("resolution is not a known ConflictResolution.") from None


__all__ = [
    "ACTIVE_STATUSES",
    "CONFLICT_TRANSITIONS",
    "DEFAULT_DETECTOR",
    "DEFAULT_REVIEWER",
    "MAX_CONFLICT_PAGE",
    "ConflictRecord",
    "ConflictRepository",
    "ConflictWriteResult",
    "canonical_pair",
    "conflict_id_for",
]
