"""Shared/reference lesson persistence: candidates, version history and lookups.

Authority rules (from Member 1's frozen contracts)
--------------------------------------------------
* ``publish_candidate`` / ``create_version`` only ever create ``CANDIDATE`` versions.
  Promotion to final statuses is the lifecycle service's job (later work), driven by
  verification reports from Member 3; nothing here evaluates verification.
* ``import_lesson_record`` stores an already-authoritative ``LessonRecord`` (seeding,
  migration from another memory store). A record that names a ``verification_id`` must
  come with the exact ``VerificationReport`` it refers to, which is stored as a reference.

Storage layout
--------------
``lesson_versions.draft_json`` is the canonical ``LessonDraft``. Claims, reference
evidence and provenance are also normalised into their own tables. On read the draft
is rebuilt from the normalised rows and cross-checked against the canonical JSON and
its SHA-256 ``content_hash``; any disagreement raises ``MemoryCorruptionError``.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import LessonLifecycleStatus
from backend.app.contracts.errors import ErrorCode
from backend.app.contracts.lessons import LessonClaim, LessonDraft, LessonRecord, ReferenceEvidence
from backend.app.contracts.verification import VerificationReport
from backend.app.memory.db import (
    MemoryConflictError,
    MemoryDatabase,
    MemoryCorruptionError,
    MemoryNotFoundError,
    MemoryValidationError,
    content_hash,
    from_db_timestamp,
    to_db_timestamp,
    to_json,
)
from backend.app.memory.enums import (
    LESSON_TIERS,
    AuditEntityType,
    AuditEventType,
    MemoryTier,
    VerificationDisposition,
)

from ._base import (
    DEFAULT_ACTOR,
    Clock,
    Page,
    RepositoryBase,
    load_model,
    require_identifier,
    require_key,
    require_limit,
    require_offset,
    revalidate,
)
from .audit import append_audit_event
from .provenance import load_provenance, upsert_provenance
from .verification_refs import find_verification_reference, insert_verification_reference

#: Largest version-history page the repository will return.
MAX_HISTORY_PAGE = 200
#: Statuses the contracts expect to carry a verification reference.
_REQUIRES_VERIFICATION = frozenset({LessonLifecycleStatus.VERIFIED, LessonLifecycleStatus.CONDITIONAL})


def default_lesson_id() -> str:
    return f"lesson_{uuid.uuid4().hex}"


@dataclass(frozen=True)
class LessonWriteResult:
    """Outcome of a lesson write. ``created`` is False for an idempotent replay."""

    record: LessonRecord
    created: bool
    memory_tier: MemoryTier


class LessonRepository(RepositoryBase):
    """Persist and read lessons, their versions, claims, evidence and provenance."""

    def __init__(
        self,
        db: MemoryDatabase,
        *,
        clock: Clock = utc_now,
        id_factory: Callable[[], str] = default_lesson_id,
    ) -> None:
        super().__init__(db, clock=clock)
        self._id_factory = id_factory

    # ================================================================ writes
    def publish_candidate(
        self,
        draft: LessonDraft,
        idempotency_key: str,
        *,
        memory_tier: MemoryTier = MemoryTier.SHARED,
        actor: str = DEFAULT_ACTOR,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> LessonWriteResult:
        """Admit an untrusted draft as version 1 of a new ``CANDIDATE`` lesson.

        Idempotent per ``idempotency_key``: a replay with the same draft returns the
        originally stored record (same lesson ID/version) and never creates a duplicate.
        Reusing a key for different content raises ``MemoryConflictError``.
        """
        key = require_key(idempotency_key, name="idempotency_key")
        actor = require_key(actor, name="actor")
        tier = _lesson_tier(memory_tier)
        draft = revalidate(draft, LessonDraft, what="lesson draft")
        digest = content_hash(draft)
        now = self._clock()

        with self._write(conn) as c:
            replay = self._replay_for_key(c, key, digest=digest, tier=tier, lesson_id=None)
            if replay is not None:
                append_audit_event(
                    c,
                    event_type=AuditEventType.CANDIDATE_PUBLISH_REPLAYED,
                    entity_type=AuditEntityType.LESSON_VERSION,
                    entity_id=replay.lesson_id,
                    lesson_id=replay.lesson_id,
                    lesson_version=replay.version,
                    actor=actor,
                    occurred_at=now,
                    reason="idempotent candidate publication replay",
                    details={"content_hash": digest},
                    correlation_id=correlation_id,
                )
                return LessonWriteResult(record=replay, created=False, memory_tier=tier)

            lesson_id = require_identifier(self._id_factory(), name="generated lesson_id")
            if c.execute("SELECT 1 FROM lessons WHERE lesson_id = ?", (lesson_id,)).fetchone():
                raise MemoryConflictError("Generated lesson_id already exists; retry the publication.")
            self._insert_lesson(c, lesson_id, tier=tier, current_version=1, created_at=now)
            self._insert_version(
                c,
                lesson_id=lesson_id,
                version=1,
                status=LessonLifecycleStatus.CANDIDATE,
                draft=draft,
                digest=digest,
                idempotency_key=key,
                created_at=now,
            )
            append_audit_event(
                c,
                event_type=AuditEventType.CANDIDATE_PUBLISHED,
                entity_type=AuditEntityType.LESSON_VERSION,
                entity_id=lesson_id,
                lesson_id=lesson_id,
                lesson_version=1,
                to_status=LessonLifecycleStatus.CANDIDATE,
                actor=actor,
                occurred_at=now,
                reason="untrusted draft admitted as CANDIDATE",
                details=_draft_audit_details(draft, digest, tier),
                correlation_id=correlation_id,
            )
            record = self._load_version(c, lesson_id, 1)
        return LessonWriteResult(record=record, created=True, memory_tier=tier)

    def create_version(
        self,
        lesson_id: str,
        draft: LessonDraft,
        *,
        idempotency_key: str,
        expected_current_version: int,
        actor: str = DEFAULT_ACTOR,
        reason: str | None = None,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> LessonWriteResult:
        """Append a new ``CANDIDATE`` version that supersedes the current one.

        Optimistic concurrency: ``expected_current_version`` must equal the stored
        current version. Earlier versions (and their lifecycle status) are untouched.
        """
        lesson_id = require_identifier(lesson_id, name="lesson_id")
        key = require_key(idempotency_key, name="idempotency_key")
        actor = require_key(actor, name="actor")
        expected = _require_version(expected_current_version, name="expected_current_version")
        draft = revalidate(draft, LessonDraft, what="lesson draft")
        digest = content_hash(draft)
        now = self._clock()

        with self._write(conn) as c:
            lesson = c.execute("SELECT * FROM lessons WHERE lesson_id = ?", (lesson_id,)).fetchone()
            if lesson is None:
                raise MemoryNotFoundError("Lesson was not found in collective memory.")
            tier = MemoryTier(lesson["memory_tier"])
            replay = self._replay_for_key(c, key, digest=digest, tier=tier, lesson_id=lesson_id)
            if replay is not None:
                return LessonWriteResult(record=replay, created=False, memory_tier=tier)

            current_version = int(lesson["current_version"])
            if expected != current_version:
                raise MemoryConflictError(
                    f"Lesson version conflict: expected current version {expected}, "
                    f"but the stored current version is {current_version}."
                )
            current = c.execute(
                "SELECT content_hash, fault_type FROM lesson_versions WHERE lesson_id = ? AND version = ?",
                (lesson_id, current_version),
            ).fetchone()
            if current["content_hash"] == digest:
                raise MemoryConflictError("New lesson version is identical to the current version.")
            if current["fault_type"] != draft.fault_type.value:
                raise MemoryValidationError("A new lesson version must keep the lesson's fault_type.")

            new_version = current_version + 1
            created_at = max(now, from_db_timestamp(lesson["created_at"]))
            self._insert_version(
                c,
                lesson_id=lesson_id,
                version=new_version,
                status=LessonLifecycleStatus.CANDIDATE,
                draft=draft,
                digest=digest,
                idempotency_key=key,
                supersedes_version=current_version,
                created_at=created_at,
            )
            c.execute(
                "UPDATE lessons SET current_version = ?, updated_at = ? WHERE lesson_id = ? AND current_version = ?",
                (new_version, to_db_timestamp(created_at), lesson_id, current_version),
            )
            append_audit_event(
                c,
                event_type=AuditEventType.LESSON_VERSION_CREATED,
                entity_type=AuditEntityType.LESSON_VERSION,
                entity_id=lesson_id,
                lesson_id=lesson_id,
                lesson_version=new_version,
                to_status=LessonLifecycleStatus.CANDIDATE,
                actor=actor,
                occurred_at=created_at,
                reason=(reason or "new candidate version")[:2000],
                details={**_draft_audit_details(draft, digest, tier), "supersedes_version": current_version},
                correlation_id=correlation_id,
            )
            record = self._load_version(c, lesson_id, new_version)
        return LessonWriteResult(record=record, created=True, memory_tier=tier)

    def import_lesson_record(
        self,
        record: LessonRecord,
        *,
        memory_tier: MemoryTier = MemoryTier.SHARED,
        verification_report: VerificationReport | None = None,
        actor: str = DEFAULT_ACTOR,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> LessonWriteResult:
        """Store an existing authoritative ``LessonRecord`` exactly as given.

        The record must be version 1 of a new lesson or the next version of an existing
        one. If it names a ``verification_id`` the matching report must be supplied and
        bound to the same lesson ID, version, verification ID and policy version, with
        every claim assessed exactly once. Identical re-imports are idempotent.
        """
        record = revalidate(record, LessonRecord, what="lesson record")
        tier = _lesson_tier(memory_tier)
        actor = require_key(actor, name="actor")
        report = _bound_report(record, verification_report)
        digest = content_hash(record.draft)
        now = self._clock()

        with self._write(conn) as c:
            existing = c.execute(
                "SELECT 1 FROM lesson_versions WHERE lesson_id = ? AND version = ?",
                (record.lesson_id, record.version),
            ).fetchone()
            if existing is not None:
                stored = self._load_version(c, record.lesson_id, record.version)
                stored_tier = self._tier(c, record.lesson_id)
                if stored == record and stored_tier is tier:
                    return LessonWriteResult(record=stored, created=False, memory_tier=tier)
                raise MemoryConflictError("A different lesson version is already stored under this ID/version.")
            if record.idempotency_key is not None and c.execute(
                "SELECT 1 FROM lesson_versions WHERE idempotency_key = ?", (record.idempotency_key,)
            ).fetchone():
                raise MemoryConflictError("The record's idempotency_key is already used by another lesson version.")

            lesson = c.execute("SELECT * FROM lessons WHERE lesson_id = ?", (record.lesson_id,)).fetchone()
            supersedes: int | None = None
            if lesson is None:
                if record.version != 1:
                    raise MemoryValidationError("A new lesson must be imported starting at version 1.")
                self._insert_lesson(
                    c, record.lesson_id, tier=tier, current_version=1, created_at=record.created_at,
                    updated_at=record.updated_at,
                )
            else:
                if MemoryTier(lesson["memory_tier"]) is not tier:
                    raise MemoryConflictError("Imported version's memory tier differs from the stored lesson.")
                if record.version != int(lesson["current_version"]) + 1:
                    raise MemoryConflictError(
                        "Imported version must be exactly one greater than the stored current version."
                    )
                supersedes = record.version - 1
                c.execute(
                    "UPDATE lessons SET current_version = ?, updated_at = ? WHERE lesson_id = ?",
                    (
                        record.version,
                        to_db_timestamp(max(record.updated_at, from_db_timestamp(lesson["updated_at"]))),
                        record.lesson_id,
                    ),
                )
            self._insert_version(
                c,
                lesson_id=record.lesson_id,
                version=record.version,
                status=record.lifecycle_status,
                draft=record.draft,
                digest=digest,
                idempotency_key=record.idempotency_key,
                verification_id=record.verification_id,
                verification_policy_version=record.verification_policy_version,
                supersedes_version=supersedes,
                created_at=record.created_at,
                updated_at=record.updated_at,
            )
            if report is not None:
                _insert_verification_reference(c, report, applied_status=record.lifecycle_status, received_at=now)
            append_audit_event(
                c,
                event_type=AuditEventType.LESSON_VERSION_CREATED,
                entity_type=AuditEntityType.LESSON_VERSION,
                entity_id=record.lesson_id,
                lesson_id=record.lesson_id,
                lesson_version=record.version,
                to_status=record.lifecycle_status,
                actor=actor,
                occurred_at=now,
                reason="authoritative lesson record imported",
                details={
                    **_draft_audit_details(record.draft, digest, tier),
                    "verification_id": record.verification_id or "",
                    "imported": True,
                },
                correlation_id=correlation_id,
            )
            stored = self._load_version(c, record.lesson_id, record.version)
        return LessonWriteResult(record=stored, created=True, memory_tier=tier)

    # ================================================================= reads
    def get_lesson(
        self, lesson_id: str, version: int | None = None, *, conn: sqlite3.Connection | None = None
    ) -> LessonRecord:
        """Return a lesson version (the current version when ``version`` is None)."""
        lesson_id = require_identifier(lesson_id, name="lesson_id")
        wanted = None if version is None else _require_version(version, name="version")
        with self._read(conn) as c:
            if wanted is None:
                row = c.execute("SELECT current_version FROM lessons WHERE lesson_id = ?", (lesson_id,)).fetchone()
                if row is None:
                    raise MemoryNotFoundError("Lesson was not found in collective memory.")
                wanted = int(row["current_version"])
            return self._load_version(c, lesson_id, wanted)

    def get_lesson_history(self, lesson_id: str, *, conn: sqlite3.Connection | None = None) -> list[LessonRecord]:
        """All stored versions of a lesson, oldest first."""
        lesson_id = require_identifier(lesson_id, name="lesson_id")
        with self._read(conn) as c:
            versions = [
                int(row["version"])
                for row in c.execute(
                    "SELECT version FROM lesson_versions WHERE lesson_id = ? ORDER BY version", (lesson_id,)
                )
            ]
            if not versions:
                raise MemoryNotFoundError("Lesson was not found in collective memory.")
            return [self._load_version(c, lesson_id, v) for v in versions]

    def get_lesson_history_page(
        self, lesson_id: str, *, limit: int = 50, offset: int = 0, conn: sqlite3.Connection | None = None
    ) -> tuple[Page[LessonRecord], int]:
        """One page of ``get_lesson_history`` (oldest first) plus the total number of versions."""
        lesson_id = require_identifier(lesson_id, name="lesson_id")
        limit = require_limit(limit, maximum=MAX_HISTORY_PAGE)
        offset = require_offset(offset)
        with self._read(conn) as c:
            total = int(
                c.execute("SELECT COUNT(*) FROM lesson_versions WHERE lesson_id = ?", (lesson_id,)).fetchone()[0]
            )
            if total == 0:
                raise MemoryNotFoundError("Lesson was not found in collective memory.")
            versions = [
                int(row["version"])
                for row in c.execute(
                    "SELECT version FROM lesson_versions WHERE lesson_id = ? ORDER BY version LIMIT ? OFFSET ?",
                    (lesson_id, limit + 1, offset),
                )
            ]
            records = [self._load_version(c, lesson_id, v) for v in versions[:limit]]
        return Page(items=records, limit=limit, offset=offset, has_more=len(versions) > limit), total

    def find_by_idempotency_key(
        self, idempotency_key: str, *, conn: sqlite3.Connection | None = None
    ) -> LessonRecord | None:
        key = require_key(idempotency_key, name="idempotency_key")
        with self._read(conn) as c:
            row = c.execute(
                "SELECT lesson_id, version FROM lesson_versions WHERE idempotency_key = ?", (key,)
            ).fetchone()
            return None if row is None else self._load_version(c, row["lesson_id"], int(row["version"]))

    def get_memory_tier(self, lesson_id: str, *, conn: sqlite3.Connection | None = None) -> MemoryTier:
        lesson_id = require_identifier(lesson_id, name="lesson_id")
        with self._read(conn) as c:
            return self._tier(c, lesson_id)

    def list_lessons(
        self,
        *,
        lifecycle_status: LessonLifecycleStatus | None = None,
        memory_tier: MemoryTier | None = None,
        limit: int = 50,
        offset: int = 0,
        conn: sqlite3.Connection | None = None,
    ) -> list[tuple[LessonRecord, MemoryTier]]:
        """Current version of each lesson, most recently updated first (for browsing)."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise MemoryValidationError("limit must be an integer between 1 and 200.")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise MemoryValidationError("offset must be an integer >= 0.")
        sql = (
            "SELECT l.lesson_id, l.current_version, l.memory_tier FROM lessons AS l "
            "JOIN lesson_versions AS v ON v.lesson_id = l.lesson_id AND v.version = l.current_version"
        )
        clauses: list[str] = []
        params: list[object] = []
        if lifecycle_status is not None:
            clauses.append("v.lifecycle_status = ?")
            params.append(LessonLifecycleStatus(lifecycle_status).value)
        if memory_tier is not None:
            clauses.append("l.memory_tier = ?")
            params.append(_lesson_tier(memory_tier).value)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY l.updated_at DESC, l.lesson_id LIMIT ? OFFSET ?"
        params += [limit, offset]
        with self._read(conn) as c:
            rows = c.execute(sql, params).fetchall()
            return [
                (self._load_version(c, row["lesson_id"], int(row["current_version"])), MemoryTier(row["memory_tier"]))
                for row in rows
            ]

    # ============================================================== internals
    @staticmethod
    def _tier(c: sqlite3.Connection, lesson_id: str) -> MemoryTier:
        row = c.execute("SELECT memory_tier FROM lessons WHERE lesson_id = ?", (lesson_id,)).fetchone()
        if row is None:
            raise MemoryNotFoundError("Lesson was not found in collective memory.")
        return MemoryTier(row["memory_tier"])

    def _replay_for_key(
        self,
        c: sqlite3.Connection,
        key: str,
        *,
        digest: str,
        tier: MemoryTier,
        lesson_id: str | None,
    ) -> LessonRecord | None:
        row = c.execute(
            "SELECT v.lesson_id, v.version, v.content_hash, l.memory_tier "
            "FROM lesson_versions v JOIN lessons l ON l.lesson_id = v.lesson_id WHERE v.idempotency_key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return None
        if row["content_hash"] != digest or (lesson_id is not None and row["lesson_id"] != lesson_id):
            raise MemoryConflictError(
                "idempotency_key was already used for a different lesson draft.",
                code=ErrorCode.CANDIDATE_PUBLICATION_FAILED,
            )
        if MemoryTier(row["memory_tier"]) is not tier:
            raise MemoryConflictError(
                "idempotency_key was already used with a different memory tier.",
                code=ErrorCode.CANDIDATE_PUBLICATION_FAILED,
            )
        return self._load_version(c, row["lesson_id"], int(row["version"]))

    @staticmethod
    def _insert_lesson(
        c: sqlite3.Connection,
        lesson_id: str,
        *,
        tier: MemoryTier,
        current_version: int,
        created_at: datetime,
        updated_at: datetime | None = None,
    ) -> None:
        c.execute(
            "INSERT INTO lessons(lesson_id, memory_tier, current_version, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (
                lesson_id,
                tier.value,
                current_version,
                to_db_timestamp(created_at),
                to_db_timestamp(updated_at or created_at),
            ),
        )

    @staticmethod
    def _insert_version(
        c: sqlite3.Connection,
        *,
        lesson_id: str,
        version: int,
        status: LessonLifecycleStatus,
        draft: LessonDraft,
        digest: str,
        idempotency_key: str | None,
        created_at: datetime,
        updated_at: datetime | None = None,
        verification_id: str | None = None,
        verification_policy_version: str | None = None,
        supersedes_version: int | None = None,
    ) -> None:
        scope = draft.scope
        provenance_id = upsert_provenance(c, draft.provenance, recorded_at=created_at)
        c.execute(
            """
            INSERT INTO lesson_versions(
                lesson_id, version, lifecycle_status, title, description, fault_type, database_engine,
                minimum_database_version, maximum_database_version, workload_profile, query_pattern,
                table_size_band, action_id, action_fixture_id, action_database_engine, draft_json,
                content_hash, provenance_id, idempotency_key, verification_id, verification_policy_version,
                supersedes_version, schema_version, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                lesson_id,
                version,
                status.value,
                draft.title,
                draft.description,
                draft.fault_type.value,
                scope.database_engine.value,
                scope.minimum_database_version,
                scope.maximum_database_version,
                scope.workload_profile.value,
                scope.query_pattern,
                scope.table_size_band.value,
                draft.action.action_id.value,
                draft.action.fixture_id,
                draft.action.database_engine.value,
                to_json(draft),
                digest,
                provenance_id,
                idempotency_key,
                verification_id,
                verification_policy_version,
                supersedes_version,
                draft.schema_version,
                to_db_timestamp(created_at),
                to_db_timestamp(updated_at or created_at),
            ),
        )
        c.executemany(
            """
            INSERT INTO lesson_claims(
                lesson_id, version, claim_id, ordinal, statement, claim_type, criticality,
                expected_observation, required_fixture_conditions_json, required_evidence_types_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    lesson_id,
                    version,
                    claim.claim_id,
                    ordinal,
                    claim.statement,
                    claim.claim_type.value,
                    claim.criticality.value,
                    claim.expected_observation,
                    to_json(claim.required_fixture_conditions),
                    to_json([item.value for item in claim.required_evidence_types]),
                )
                for ordinal, claim in enumerate(draft.claims)
            ],
        )
        c.executemany(
            """
            INSERT INTO lesson_reference_evidence(lesson_id, version, evidence_id, evidence_type, reference, description)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (lesson_id, version, item.evidence_id, item.evidence_type.value, item.reference, item.description)
                for item in draft.reference_evidence
            ],
        )

    def _load_version(self, c: sqlite3.Connection, lesson_id: str, version: int) -> LessonRecord:
        row = c.execute(
            "SELECT * FROM lesson_versions WHERE lesson_id = ? AND version = ?", (lesson_id, version)
        ).fetchone()
        if row is None:
            raise MemoryNotFoundError("Lesson version was not found in collective memory.")
        draft = _reconstruct_draft(c, row)
        try:
            return LessonRecord(
                lesson_id=row["lesson_id"],
                version=int(row["version"]),
                lifecycle_status=LessonLifecycleStatus(row["lifecycle_status"]),
                draft=draft,
                created_at=from_db_timestamp(row["created_at"]),
                updated_at=from_db_timestamp(row["updated_at"]),
                verification_id=row["verification_id"],
                verification_policy_version=row["verification_policy_version"],
                idempotency_key=row["idempotency_key"],
            )
        except (ValidationError, ValueError):
            raise MemoryCorruptionError("Stored lesson version no longer satisfies the shared contract.") from None


# ============================================================ module helpers
def _lesson_tier(value: object) -> MemoryTier:
    try:
        tier = MemoryTier(value)
    except ValueError:
        raise MemoryValidationError("memory_tier is not a known memory tier.") from None
    if tier not in LESSON_TIERS:
        raise MemoryValidationError("Lessons may only be stored in the SHARED or REFERENCE tier.")
    return tier


def _require_version(value: object, *, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise MemoryValidationError(f"{name} must be an integer >= 1.")
    return value


def _draft_audit_details(draft: LessonDraft, digest: str, tier: MemoryTier) -> dict[str, Any]:
    return {
        "content_hash": digest,
        "memory_tier": tier.value,
        "fault_type": draft.fault_type.value,
        "action_id": draft.action.action_id.value,
        "claim_count": len(draft.claims),
        "source_agent_id": draft.provenance.source_agent_id,
        "source_run_id": draft.provenance.source_run_id,
    }


def _bound_report(record: LessonRecord, report: VerificationReport | None) -> VerificationReport | None:
    """Ensure an imported record's verification reference is backed by its exact report."""
    if record.lifecycle_status in _REQUIRES_VERIFICATION and record.verification_id is None:
        raise MemoryValidationError(
            f"A {record.lifecycle_status.value} lesson record must carry a verification_id."
        )
    if record.verification_id is None:
        if report is not None:
            raise MemoryValidationError("verification_report supplied for a record without verification_id.")
        return None
    if report is None:
        raise MemoryValidationError("A record with a verification_id must be imported with its VerificationReport.")
    report = revalidate(report, VerificationReport, what="verification report")
    if (
        report.verification_id != record.verification_id
        or report.lesson_id != record.lesson_id
        or report.lesson_version != record.version
        or report.policy_version != record.verification_policy_version
    ):
        raise MemoryValidationError(
            "verification_report is not bound to this record's lesson_id, version, verification_id and policy."
        )
    claim_ids = [claim.claim_id for claim in record.draft.claims]
    assessed = [item.claim_id for item in report.claim_assessments]
    if sorted(assessed) != sorted(claim_ids):
        raise MemoryValidationError("verification_report must assess every lesson claim exactly once.")
    return report


def _insert_verification_reference(
    c: sqlite3.Connection,
    report: VerificationReport,
    *,
    applied_status: LessonLifecycleStatus,
    received_at: datetime,
) -> None:
    if find_verification_reference(c, report.verification_id) is not None:
        raise MemoryConflictError("verification_id is already recorded for another lesson version.")
    insert_verification_reference(
        c,
        report,
        disposition=VerificationDisposition.APPLIED,
        applied_status=applied_status,
        received_at=received_at,
    )


def _reconstruct_draft(c: sqlite3.Connection, row: sqlite3.Row) -> LessonDraft:
    """Rebuild the draft from normalised rows and verify it against the canonical JSON."""
    canonical = load_model(row["draft_json"], LessonDraft, what="lesson draft")
    if content_hash(canonical) != row["content_hash"]:
        raise MemoryCorruptionError("Stored lesson draft does not match its content hash.")

    lesson_id, version = row["lesson_id"], int(row["version"])
    claim_rows = c.execute(
        "SELECT * FROM lesson_claims WHERE lesson_id = ? AND version = ? ORDER BY ordinal", (lesson_id, version)
    ).fetchall()
    evidence_rows = c.execute(
        "SELECT * FROM lesson_reference_evidence WHERE lesson_id = ? AND version = ? ORDER BY rowid",
        (lesson_id, version),
    ).fetchall()
    try:
        claims = [
            LessonClaim(
                claim_id=r["claim_id"],
                statement=r["statement"],
                claim_type=r["claim_type"],
                criticality=r["criticality"],
                expected_observation=r["expected_observation"],
                required_fixture_conditions=json.loads(r["required_fixture_conditions_json"]),
                required_evidence_types=json.loads(r["required_evidence_types_json"]),
            )
            for r in claim_rows
        ]
        evidence = [
            ReferenceEvidence(
                evidence_id=r["evidence_id"],
                evidence_type=r["evidence_type"],
                reference=r["reference"],
                description=r["description"],
            )
            for r in evidence_rows
        ]
        payload = canonical.model_dump(mode="python")
        payload.update(
            {
                "title": row["title"],
                "description": row["description"],
                "fault_type": row["fault_type"],
                "claims": claims,
                "reference_evidence": evidence,
                "provenance": load_provenance(c, row["provenance_id"]),
            }
        )
        payload["scope"].update(
            {
                "database_engine": row["database_engine"],
                "minimum_database_version": row["minimum_database_version"],
                "maximum_database_version": row["maximum_database_version"],
                "workload_profile": row["workload_profile"],
                "query_pattern": row["query_pattern"],
                "table_size_band": row["table_size_band"],
            }
        )
        rebuilt = LessonDraft.model_validate(payload)
    except (ValidationError, ValueError):
        raise MemoryCorruptionError("Stored lesson parts no longer satisfy the shared contract.") from None
    if rebuilt != canonical or rebuilt.action.action_id.value != row["action_id"] or (
        rebuilt.action.fixture_id != row["action_fixture_id"]
    ):
        raise MemoryCorruptionError("Stored lesson parts disagree with the canonical lesson draft.")
    return rebuilt


__all__ = ["LessonRepository", "LessonWriteResult", "default_lesson_id"]
