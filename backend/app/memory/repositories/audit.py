"""Append-only audit log writer/reader.

Audit rows are written inside the same transaction as the change they describe, so an
operation and its audit event commit or roll back together.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from backend.app.contracts.enums import LessonLifecycleStatus
from backend.app.memory.db import MemoryValidationError, from_db_timestamp, to_db_timestamp, to_json
from backend.app.memory.enums import AuditEntityType, AuditEventType

from ._base import RepositoryBase, require_limit

#: Largest audit page the repository will return.
MAX_AUDIT_PAGE = 1000


@dataclass(frozen=True)
class AuditPage:
    """Newest events first selected, returned oldest first (chronological).

    ``has_more`` means older events exist; pass ``next_before_seq`` as ``before_seq`` to
    read them. Keyset pagination on the append-only ``event_seq`` stays stable while new
    events are appended.
    """

    events: list["AuditEvent"]
    limit: int
    has_more: bool
    before_seq: int | None = None

    @property
    def next_before_seq(self) -> int | None:
        return self.events[0].event_seq if self.has_more and self.events else None


@dataclass(frozen=True)
class AuditEvent:
    event_seq: int
    event_id: str
    event_type: AuditEventType
    entity_type: AuditEntityType
    entity_id: str
    lesson_id: str | None
    lesson_version: int | None
    from_status: LessonLifecycleStatus | None
    to_status: LessonLifecycleStatus | None
    actor: str
    reason: str | None
    details: dict[str, Any] = field(default_factory=dict)
    correlation_id: str | None = None
    occurred_at: datetime | None = None


def append_audit_event(
    conn: sqlite3.Connection,
    *,
    event_type: AuditEventType,
    entity_type: AuditEntityType,
    entity_id: str,
    actor: str,
    occurred_at: datetime,
    lesson_id: str | None = None,
    lesson_version: int | None = None,
    from_status: LessonLifecycleStatus | None = None,
    to_status: LessonLifecycleStatus | None = None,
    reason: str | None = None,
    details: Mapping[str, Any] | None = None,
    correlation_id: str | None = None,
) -> str:
    """Insert one audit event using the caller's connection/transaction."""
    event_id = f"evt_{uuid.uuid4().hex}"
    conn.execute(
        """
        INSERT INTO audit_events(
            event_id, event_type, entity_type, entity_id, lesson_id, lesson_version,
            from_status, to_status, actor, reason, details_json, correlation_id, occurred_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            AuditEventType(event_type).value,
            AuditEntityType(entity_type).value,
            entity_id,
            lesson_id,
            lesson_version,
            from_status.value if from_status is not None else None,
            to_status.value if to_status is not None else None,
            actor,
            reason,
            to_json(dict(details or {})),
            correlation_id,
            to_db_timestamp(occurred_at),
        ),
    )
    return event_id


def _row_to_event(row: sqlite3.Row) -> AuditEvent:
    return AuditEvent(
        event_seq=int(row["event_seq"]),
        event_id=row["event_id"],
        event_type=AuditEventType(row["event_type"]),
        entity_type=AuditEntityType(row["entity_type"]),
        entity_id=row["entity_id"],
        lesson_id=row["lesson_id"],
        lesson_version=row["lesson_version"],
        from_status=LessonLifecycleStatus(row["from_status"]) if row["from_status"] else None,
        to_status=LessonLifecycleStatus(row["to_status"]) if row["to_status"] else None,
        actor=row["actor"],
        reason=row["reason"],
        details=json.loads(row["details_json"]),
        correlation_id=row["correlation_id"],
        occurred_at=from_db_timestamp(row["occurred_at"]),
    )


class AuditRepository(RepositoryBase):
    """Read access to the audit trail (writes happen via ``append_audit_event``)."""

    def events_for_entity(
        self, entity_type: AuditEntityType, entity_id: str, *, conn: sqlite3.Connection | None = None
    ) -> list[AuditEvent]:
        with self._read(conn) as c:
            rows = c.execute(
                "SELECT * FROM audit_events WHERE entity_type = ? AND entity_id = ? ORDER BY event_seq",
                (AuditEntityType(entity_type).value, entity_id),
            ).fetchall()
        return [_row_to_event(row) for row in rows]

    def events_for_lesson(self, lesson_id: str, *, conn: sqlite3.Connection | None = None) -> list[AuditEvent]:
        with self._read(conn) as c:
            rows = c.execute(
                "SELECT * FROM audit_events WHERE lesson_id = ? ORDER BY event_seq", (lesson_id,)
            ).fetchall()
        return [_row_to_event(row) for row in rows]

    def page_for_entity(
        self,
        entity_type: AuditEntityType,
        entity_id: str,
        *,
        limit: int = 200,
        before_seq: int | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> AuditPage:
        """The latest ``limit`` events of an entity (before ``before_seq``), via ``idx_audit_entity``."""
        return self._page(
            "entity_type = ? AND entity_id = ?",
            [AuditEntityType(entity_type).value, entity_id],
            limit=limit,
            before_seq=before_seq,
            conn=conn,
        )

    def page_for_lesson(
        self,
        lesson_id: str,
        *,
        event_type: AuditEventType | None = None,
        limit: int = 200,
        before_seq: int | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> AuditPage:
        """The latest ``limit`` events of a lesson (all versions), optionally of one type."""
        where, params = "lesson_id = ?", [lesson_id]
        if event_type is not None:
            where += " AND event_type = ?"
            params.append(AuditEventType(event_type).value)
        return self._page(where, params, limit=limit, before_seq=before_seq, conn=conn)

    def _page(
        self,
        where: str,
        params: list[object],
        *,
        limit: int,
        before_seq: int | None,
        conn: sqlite3.Connection | None,
    ) -> AuditPage:
        limit = require_limit(limit, maximum=MAX_AUDIT_PAGE)
        if before_seq is not None:
            if isinstance(before_seq, bool) or not isinstance(before_seq, int) or before_seq < 1:
                raise MemoryValidationError("before_seq must be an integer >= 1.")
            where += " AND event_seq < ?"
            params = [*params, before_seq]
        sql = f"SELECT * FROM audit_events WHERE {where} ORDER BY event_seq DESC LIMIT ?"
        with self._read(conn) as c:
            rows = c.execute(sql, [*params, limit + 1]).fetchall()
        events = [_row_to_event(row) for row in reversed(rows[:limit])]
        return AuditPage(events=events, limit=limit, has_more=len(rows) > limit, before_seq=before_seq)


__all__ = ["AuditEvent", "AuditPage", "AuditRepository", "MAX_AUDIT_PAGE", "append_audit_event"]
