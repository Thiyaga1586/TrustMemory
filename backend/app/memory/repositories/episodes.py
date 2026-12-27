"""Private episodic memory: ``ExperienceRecord`` persistence.

Isolation rules
---------------
* Episodes are stored only in ``episodes`` (PRIVATE tier); nothing here writes lessons.
* Every read is scoped to the owning ``agent_id``. A request for another agent's episode
  is indistinguishable from a missing episode (no existence leak).
* Saving is idempotent per ``experience_id``: an identical replay returns the stored
  record; a different payload under the same ID is a conflict.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from backend.app.contracts.experiences import ExperienceRecord
from backend.app.memory.db import (
    MemoryConflictError,
    MemoryCorruptionError,
    MemoryNotFoundError,
    MemoryValidationError,
    content_hash,
    from_db_timestamp,
    to_db_timestamp,
    to_json,
)
from backend.app.memory.enums import AuditEntityType, AuditEventType

from ._base import DEFAULT_ACTOR, RepositoryBase, load_model, require_identifier, revalidate
from .audit import append_audit_event
from .provenance import load_provenance, upsert_provenance

MAX_LIST_LIMIT = 200


@dataclass(frozen=True)
class EpisodeSaveResult:
    record: ExperienceRecord
    created: bool
    recorded_at: datetime


class EpisodeRepository(RepositoryBase):
    """Save and read PRIVATE ``ExperienceRecord`` episodes."""

    def save_episode(
        self,
        experience: ExperienceRecord,
        *,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> EpisodeSaveResult:
        record = revalidate(experience, ExperienceRecord, what="experience")
        canonical = to_json(record)
        now = self._clock()
        with self._write(conn) as c:
            existing = c.execute(
                "SELECT record_json, recorded_at FROM episodes WHERE experience_id = ?", (record.experience_id,)
            ).fetchone()
            if existing is not None:
                if existing["record_json"] != canonical:
                    raise MemoryConflictError(
                        "An episode with this experience_id already exists with different content."
                    )
                return EpisodeSaveResult(
                    record=record, created=False, recorded_at=from_db_timestamp(existing["recorded_at"])
                )
            provenance_id = upsert_provenance(c, record.provenance, recorded_at=now)
            env = record.environment_scope
            c.execute(
                """
                INSERT INTO episodes(
                    experience_id, agent_id, run_id, task_id, summary, observations_json,
                    failed_attempts_json, successful_steps_json, database_engine, database_version,
                    workload_profile, fixture_id, query_template_id, row_count_band, table_ids_json,
                    constraints_json, provenance_id, visibility, record_json, schema_version,
                    created_at, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.experience_id,
                    record.agent_id,
                    record.run_id,
                    record.task_id,
                    record.summary,
                    to_json(record.observations),
                    to_json(record.failed_attempts),
                    to_json(record.successful_steps),
                    env.database_engine.value,
                    env.database_version,
                    env.workload_profile.value,
                    env.fixture_id,
                    env.query_template_id,
                    env.row_count_band.value,
                    to_json(env.table_ids),
                    to_json(env.constraints),
                    provenance_id,
                    record.visibility.value,
                    canonical,
                    record.schema_version,
                    to_db_timestamp(record.created_at),
                    to_db_timestamp(now),
                ),
            )
            append_audit_event(
                c,
                event_type=AuditEventType.EPISODE_RECORDED,
                entity_type=AuditEntityType.EPISODE,
                entity_id=record.experience_id,
                actor=DEFAULT_ACTOR,
                occurred_at=now,
                reason="private episode recorded",
                # Identifiers only: episode content never enters the shared audit trail.
                details={"agent_id": record.agent_id, "run_id": record.run_id, "task_id": record.task_id},
                correlation_id=correlation_id,
            )
        return EpisodeSaveResult(record=record, created=True, recorded_at=now)

    def get_episode(
        self, experience_id: str, *, agent_id: str, conn: sqlite3.Connection | None = None
    ) -> ExperienceRecord:
        """Return the owner's episode. Other agents get ``MemoryNotFoundError``."""
        experience_id = require_identifier(experience_id, name="experience_id")
        agent_id = require_identifier(agent_id, name="agent_id")
        with self._read(conn) as c:
            row = c.execute(
                "SELECT * FROM episodes WHERE experience_id = ? AND agent_id = ?", (experience_id, agent_id)
            ).fetchone()
            if row is None:
                raise MemoryNotFoundError("Episode was not found in this agent's private memory.")
            return self._reconstruct(c, row)

    def list_episodes(
        self,
        *,
        agent_id: str,
        task_id: str | None = None,
        limit: int = 50,
        conn: sqlite3.Connection | None = None,
    ) -> list[ExperienceRecord]:
        """Newest-first episodes owned by ``agent_id`` (optionally for one task)."""
        agent_id = require_identifier(agent_id, name="agent_id")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIST_LIMIT:
            raise MemoryValidationError(f"limit must be an integer between 1 and {MAX_LIST_LIMIT}.")
        sql = "SELECT * FROM episodes WHERE agent_id = ?"
        params: list[object] = [agent_id]
        if task_id is not None:
            sql += " AND task_id = ?"
            params.append(require_identifier(task_id, name="task_id"))
        sql += " ORDER BY created_at DESC, experience_id DESC LIMIT ?"
        params.append(limit)
        with self._read(conn) as c:
            rows = c.execute(sql, params).fetchall()
            return [self._reconstruct(c, row) for row in rows]

    def count_episodes(self, *, agent_id: str, conn: sqlite3.Connection | None = None) -> int:
        agent_id = require_identifier(agent_id, name="agent_id")
        with self._read(conn) as c:
            return int(c.execute("SELECT COUNT(*) FROM episodes WHERE agent_id = ?", (agent_id,)).fetchone()[0])

    @staticmethod
    def _reconstruct(conn: sqlite3.Connection, row: sqlite3.Row) -> ExperienceRecord:
        record = load_model(row["record_json"], ExperienceRecord, what="episode")
        # Cross-check the canonical JSON against the indexed columns and provenance row.
        if (
            record.experience_id != row["experience_id"]
            or record.agent_id != row["agent_id"]
            or record.run_id != row["run_id"]
            or record.task_id != row["task_id"]
            or record.visibility.value != row["visibility"]
        ):
            raise MemoryCorruptionError("Stored episode columns disagree with its canonical record.")
        stored_prov = load_provenance(conn, row["provenance_id"])
        if content_hash(stored_prov) != content_hash(record.provenance):
            raise MemoryCorruptionError("Stored episode provenance does not match its canonical record.")
        return record


__all__ = ["EpisodeRepository", "EpisodeSaveResult", "MAX_LIST_LIMIT"]
