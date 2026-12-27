"""Versioned SQLite schema for Member 2's collective memory.

Design notes
------------
* Enumerated columns use CHECK constraints generated from the frozen shared contract
  enums (``backend.app.contracts.enums``) so the database cannot drift from them.
* All tables are ``STRICT``; timestamps are canonical UTC text (see ``codec``).
* Private episodic memory (``episodes``) is physically separate from shared/reference
  lessons, and ``visibility`` is pinned to ``PRIVATE``.
* Lifecycle status lives on ``lesson_versions`` because verification is version-bound
  (``VerificationReport.lesson_id`` + ``lesson_version``). ``lessons.current_version``
  points at the active version through a deferred foreign key.
* ``audit_events`` is append-only (UPDATE/DELETE are rejected by triggers) and has no
  foreign keys, so rejected operations on unknown lessons can still be audited.
* Migration 2 adds the ``lesson_search`` FTS5 index; triggers on ``lesson_versions``
  keep it synchronised on insert/update/delete, whatever code path writes the row.

Migrations are append-only. Never edit a released migration; add a new one. Applied
migrations are checksummed and verified on every start.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from backend.app.contracts.base import SCHEMA_VERSION
from backend.app.contracts.enums import (
    ActionName,
    ClaimCriticality,
    ClaimType,
    DatabaseEngine,
    EvidenceType,
    FaultType,
    LessonLifecycleStatus,
    LifecycleRecommendation,
    OutcomeType,
    ProviderMode,
    SourceType,
    TableSizeBand,
    Visibility,
    WorkloadProfile,
)
from backend.app.memory.enums import (
    LESSON_TIERS,
    AuditEntityType,
    ConflictResolution,
    ConflictSeverity,
    ConflictStatus,
    ConflictType,
    VerificationDisposition,
)

from .codec import to_db_timestamp
from .errors import MemorySchemaError
from .transactions import transaction

_SAFE_LITERAL = re.compile(r"^[A-Za-z0-9_.\-]+$")


def _in(values: Iterable[Enum | str]) -> str:
    """Render a SQL ``IN (...)`` list from trusted enum values."""
    rendered: list[str] = []
    for item in values:
        text = item.value if isinstance(item, Enum) else str(item)
        if not _SAFE_LITERAL.match(text):  # pragma: no cover - guards future enum edits
            raise ValueError(f"unsafe literal in schema enum: {text!r}")
        rendered.append(f"'{text}'")
    return "(" + ", ".join(sorted(rendered)) + ")"


def _ts(column: str, *, nullable: bool = False) -> str:
    pattern = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]Z"
    check = f"{column} GLOB '{pattern}'"
    return f"CHECK ({column} IS NULL OR {check})" if nullable else f"CHECK ({check})"


def _json(column: str, kind: str) -> str:
    return f"CHECK (json_valid({column}) AND json_type({column}) = '{kind}')"


_LIFECYCLE = _in(LessonLifecycleStatus)
_ENGINE = _in(DatabaseEngine)
_WORKLOAD = _in(WorkloadProfile)
_BAND = _in(TableSizeBand)
_FAULT = _in(FaultType)
_IDENT_CHECK = "GLOB '[A-Za-z0-9]*' AND length({col}) BETWEEN 1 AND 128 AND {col} NOT GLOB '*[^A-Za-z0-9._:-]*'"


def _ident(column: str) -> str:
    """CHECK mirroring the contracts' ``Identifier`` pattern."""
    return f"CHECK ({column} " + _IDENT_CHECK.format(col=column) + ")"


# ---------------------------------------------------------------------------
# Migration 1: initial collective-memory schema
# ---------------------------------------------------------------------------

_M1_STATEMENTS: tuple[str, ...] = (
    # ------------------------------------------------------------ provenance
    f"""
    CREATE TABLE provenance (
        provenance_id              TEXT PRIMARY KEY {_ident('provenance_id')},
        source_agent_id            TEXT NOT NULL,
        source_run_id              TEXT NOT NULL,
        source_task_id             TEXT NOT NULL,
        source_type                TEXT NOT NULL CHECK (source_type IN {_in(SourceType)}),
        source_reference           TEXT NOT NULL CHECK (length(source_reference) BETWEEN 1 AND 2000),
        prompt_version             TEXT NOT NULL,
        provider                   TEXT NOT NULL,
        model_id                   TEXT NOT NULL,
        execution_trace_reference  TEXT NOT NULL,
        source_created_at          TEXT NOT NULL {_ts('source_created_at')},
        content_hash               TEXT NOT NULL UNIQUE CHECK (length(content_hash) = 64),
        schema_version             TEXT NOT NULL,
        recorded_at                TEXT NOT NULL {_ts('recorded_at')}
    ) STRICT
    """,
    "CREATE INDEX idx_provenance_source_run ON provenance(source_run_id)",
    "CREATE INDEX idx_provenance_source_agent ON provenance(source_agent_id)",
    # --------------------------------------------- episodes (PRIVATE memory)
    f"""
    CREATE TABLE episodes (
        experience_id          TEXT PRIMARY KEY {_ident('experience_id')},
        agent_id               TEXT NOT NULL,
        run_id                 TEXT NOT NULL,
        task_id                TEXT NOT NULL,
        summary                TEXT NOT NULL CHECK (length(summary) BETWEEN 10 AND 1500),
        observations_json      TEXT NOT NULL {_json('observations_json', 'array')},
        failed_attempts_json   TEXT NOT NULL DEFAULT '[]' {_json('failed_attempts_json', 'array')},
        successful_steps_json  TEXT NOT NULL DEFAULT '[]' {_json('successful_steps_json', 'array')},
        database_engine        TEXT NOT NULL CHECK (database_engine IN {_ENGINE}),
        database_version       TEXT NOT NULL,
        workload_profile       TEXT NOT NULL CHECK (workload_profile IN {_WORKLOAD}),
        fixture_id             TEXT NOT NULL,
        query_template_id      TEXT NOT NULL,
        row_count_band         TEXT NOT NULL CHECK (row_count_band IN {_BAND}),
        table_ids_json         TEXT NOT NULL {_json('table_ids_json', 'array')},
        constraints_json       TEXT NOT NULL DEFAULT '[]' {_json('constraints_json', 'array')},
        provenance_id          TEXT NOT NULL REFERENCES provenance(provenance_id) ON DELETE RESTRICT,
        visibility             TEXT NOT NULL DEFAULT 'PRIVATE'
                               CHECK (visibility IN {_in(Visibility)} AND visibility = 'PRIVATE'),
        record_json            TEXT NOT NULL {_json('record_json', 'object')},
        schema_version         TEXT NOT NULL,
        created_at             TEXT NOT NULL {_ts('created_at')},
        recorded_at            TEXT NOT NULL {_ts('recorded_at')}
    ) STRICT
    """,
    "CREATE INDEX idx_episodes_agent_created ON episodes(agent_id, created_at)",
    "CREATE INDEX idx_episodes_task ON episodes(task_id)",
    "CREATE INDEX idx_episodes_run ON episodes(run_id)",
    # ---------------------------------------------- lessons (SHARED/REFERENCE)
    f"""
    CREATE TABLE lessons (
        lesson_id        TEXT PRIMARY KEY {_ident('lesson_id')},
        memory_tier      TEXT NOT NULL DEFAULT 'SHARED' CHECK (memory_tier IN {_in(LESSON_TIERS)}),
        current_version  INTEGER NOT NULL CHECK (current_version >= 1),
        authority        TEXT NOT NULL DEFAULT 'MEMBER_2_MEMORY_SERVICE'
                         CHECK (authority = 'MEMBER_2_MEMORY_SERVICE'),
        created_at       TEXT NOT NULL {_ts('created_at')},
        updated_at       TEXT NOT NULL {_ts('updated_at')},
        CHECK (updated_at >= created_at),
        FOREIGN KEY (lesson_id, current_version)
            REFERENCES lesson_versions(lesson_id, version) DEFERRABLE INITIALLY DEFERRED
    ) STRICT
    """,
    "CREATE INDEX idx_lessons_tier ON lessons(memory_tier)",
    f"""
    CREATE TABLE lesson_versions (
        lesson_id                    TEXT NOT NULL REFERENCES lessons(lesson_id) ON DELETE CASCADE,
        version                      INTEGER NOT NULL CHECK (version >= 1),
        lifecycle_status             TEXT NOT NULL CHECK (lifecycle_status IN {_LIFECYCLE}),
        title                        TEXT NOT NULL CHECK (length(title) BETWEEN 5 AND 160),
        description                  TEXT NOT NULL CHECK (length(description) BETWEEN 10 AND 2000),
        fault_type                   TEXT NOT NULL CHECK (fault_type IN {_FAULT}),
        database_engine              TEXT NOT NULL CHECK (database_engine IN {_ENGINE} AND database_engine <> 'UNKNOWN'),
        minimum_database_version     TEXT,
        maximum_database_version     TEXT,
        workload_profile             TEXT NOT NULL CHECK (workload_profile IN {_WORKLOAD} AND workload_profile <> 'UNKNOWN'),
        query_pattern                TEXT NOT NULL CHECK (length(query_pattern) BETWEEN 3 AND 240),
        table_size_band              TEXT NOT NULL CHECK (table_size_band IN {_BAND} AND table_size_band <> 'UNKNOWN'),
        action_id                    TEXT NOT NULL CHECK (action_id IN {_in(ActionName)}),
        action_fixture_id            TEXT NOT NULL,
        action_database_engine       TEXT NOT NULL CHECK (action_database_engine IN {_ENGINE}),
        draft_json                   TEXT NOT NULL {_json('draft_json', 'object')},
        content_hash                 TEXT NOT NULL CHECK (length(content_hash) = 64),
        provenance_id                TEXT NOT NULL REFERENCES provenance(provenance_id) ON DELETE RESTRICT,
        idempotency_key              TEXT UNIQUE CHECK (idempotency_key IS NULL OR length(idempotency_key) BETWEEN 1 AND 128),
        verification_id              TEXT,
        verification_policy_version  TEXT CHECK (verification_policy_version IS NULL OR length(verification_policy_version) <= 64),
        supersedes_version           INTEGER CHECK (supersedes_version IS NULL OR (supersedes_version >= 1 AND supersedes_version < version)),
        schema_version               TEXT NOT NULL,
        created_at                   TEXT NOT NULL {_ts('created_at')},
        updated_at                   TEXT NOT NULL {_ts('updated_at')},
        PRIMARY KEY (lesson_id, version),
        CHECK (updated_at >= created_at),
        CHECK (lifecycle_status NOT IN ('VERIFIED', 'CONDITIONAL') OR verification_id IS NOT NULL),
        CHECK ((verification_id IS NULL) = (verification_policy_version IS NULL)),
        FOREIGN KEY (verification_id)
            REFERENCES verification_references(verification_id) DEFERRABLE INITIALLY DEFERRED
    ) STRICT
    """,
    "CREATE INDEX idx_lesson_versions_status ON lesson_versions(lifecycle_status)",
    """
    CREATE INDEX idx_lesson_versions_scope
        ON lesson_versions(fault_type, database_engine, workload_profile, table_size_band)
    """,
    "CREATE INDEX idx_lesson_versions_fixture ON lesson_versions(action_fixture_id)",
    "CREATE INDEX idx_lesson_versions_content ON lesson_versions(content_hash)",
    f"""
    CREATE TABLE lesson_claims (
        lesson_id                         TEXT NOT NULL,
        version                           INTEGER NOT NULL,
        claim_id                          TEXT NOT NULL {_ident('claim_id')},
        ordinal                           INTEGER NOT NULL CHECK (ordinal >= 0),
        statement                         TEXT NOT NULL CHECK (length(statement) BETWEEN 10 AND 500),
        claim_type                        TEXT NOT NULL CHECK (claim_type IN {_in(ClaimType)}),
        criticality                       TEXT NOT NULL CHECK (criticality IN {_in(ClaimCriticality)}),
        expected_observation              TEXT NOT NULL,
        required_fixture_conditions_json  TEXT NOT NULL DEFAULT '[]' {_json('required_fixture_conditions_json', 'array')},
        required_evidence_types_json      TEXT NOT NULL {_json('required_evidence_types_json', 'array')},
        PRIMARY KEY (lesson_id, version, claim_id),
        UNIQUE (lesson_id, version, ordinal),
        FOREIGN KEY (lesson_id, version) REFERENCES lesson_versions(lesson_id, version) ON DELETE CASCADE
    ) STRICT
    """,
    f"""
    CREATE TABLE lesson_reference_evidence (
        lesson_id      TEXT NOT NULL,
        version        INTEGER NOT NULL,
        evidence_id    TEXT NOT NULL {_ident('evidence_id')},
        evidence_type  TEXT NOT NULL CHECK (evidence_type IN {_in(EvidenceType)}),
        reference      TEXT NOT NULL CHECK (length(reference) BETWEEN 1 AND 2000),
        description    TEXT NOT NULL CHECK (length(description) BETWEEN 3 AND 500),
        PRIMARY KEY (lesson_id, version, evidence_id),
        FOREIGN KEY (lesson_id, version) REFERENCES lesson_versions(lesson_id, version) ON DELETE CASCADE
    ) STRICT
    """,
    # ------------------------------- verification references (Member 3 output)
    f"""
    CREATE TABLE verification_references (
        verification_id      TEXT PRIMARY KEY {_ident('verification_id')},
        lesson_id            TEXT NOT NULL,
        lesson_version       INTEGER NOT NULL CHECK (lesson_version >= 1),
        policy_version       TEXT NOT NULL,
        verifier_version     TEXT NOT NULL,
        recommended_status   TEXT NOT NULL CHECK (recommended_status IN {_in(LifecycleRecommendation)}),
        disposition          TEXT NOT NULL CHECK (disposition IN {_in(VerificationDisposition)}),
        applied_status       TEXT CHECK (applied_status IS NULL OR applied_status IN {_LIFECYCLE}),
        verifier_mode        TEXT NOT NULL CHECK (verifier_mode IN {_in(ProviderMode)}),
        is_simulated         INTEGER NOT NULL CHECK (is_simulated IN (0, 1)),
        supported_count      INTEGER NOT NULL DEFAULT 0 CHECK (supported_count >= 0),
        contradicted_count   INTEGER NOT NULL DEFAULT 0 CHECK (contradicted_count >= 0),
        insufficient_count   INTEGER NOT NULL DEFAULT 0 CHECK (insufficient_count >= 0),
        report_json          TEXT NOT NULL {_json('report_json', 'object')},
        report_created_at    TEXT NOT NULL {_ts('report_created_at')},
        received_at          TEXT NOT NULL {_ts('received_at')},
        CHECK ((verifier_mode = 'FAKE') = (is_simulated = 1)),
        CHECK ((disposition = 'APPLIED') = (applied_status IS NOT NULL)),
        FOREIGN KEY (lesson_id, lesson_version) REFERENCES lesson_versions(lesson_id, version) ON DELETE CASCADE
    ) STRICT
    """,
    "CREATE INDEX idx_verification_lesson ON verification_references(lesson_id, lesson_version)",
    # ------------------------------------------------- outcomes (feedback)
    f"""
    CREATE TABLE outcomes (
        feedback_id      TEXT PRIMARY KEY {_ident('feedback_id')},
        agent_id         TEXT NOT NULL,
        run_id           TEXT NOT NULL,
        lesson_id        TEXT NOT NULL,
        lesson_version   INTEGER NOT NULL CHECK (lesson_version >= 1),
        outcome          TEXT NOT NULL CHECK (outcome IN {_in(OutcomeType)}),
        metrics_json     TEXT NOT NULL DEFAULT '{{}}' {_json('metrics_json', 'object')},
        reason           TEXT NOT NULL CHECK (length(reason) BETWEEN 3 AND 1000),
        scope_json       TEXT NOT NULL {_json('scope_json', 'object')},
        record_json      TEXT NOT NULL {_json('record_json', 'object')},
        schema_version   TEXT NOT NULL,
        created_at       TEXT NOT NULL {_ts('created_at')},
        recorded_at      TEXT NOT NULL {_ts('recorded_at')},
        FOREIGN KEY (lesson_id, lesson_version) REFERENCES lesson_versions(lesson_id, version) ON DELETE CASCADE
    ) STRICT
    """,
    "CREATE INDEX idx_outcomes_lesson ON outcomes(lesson_id, lesson_version)",
    "CREATE INDEX idx_outcomes_agent ON outcomes(agent_id, created_at)",
    # ------------------------------------------------------------ conflicts
    f"""
    CREATE TABLE conflicts (
        conflict_id           TEXT PRIMARY KEY {_ident('conflict_id')},
        lesson_id             TEXT NOT NULL,
        lesson_version        INTEGER NOT NULL,
        other_lesson_id       TEXT,
        other_lesson_version  INTEGER,
        conflict_type         TEXT NOT NULL CHECK (conflict_type IN {_in(ConflictType)}),
        status                TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN {_in(ConflictStatus)}),
        severity              TEXT NOT NULL CHECK (severity IN {_in(ConflictSeverity)}),
        description           TEXT NOT NULL CHECK (length(description) BETWEEN 5 AND 2000),
        evidence_json         TEXT NOT NULL DEFAULT '{{}}' {_json('evidence_json', 'object')},
        detected_by           TEXT NOT NULL CHECK (length(detected_by) BETWEEN 1 AND 128),
        detected_at           TEXT NOT NULL {_ts('detected_at')},
        resolution            TEXT CHECK (resolution IS NULL OR resolution IN {_in(ConflictResolution)}),
        resolution_notes      TEXT CHECK (resolution_notes IS NULL OR length(resolution_notes) <= 2000),
        resolved_by           TEXT CHECK (resolved_by IS NULL OR length(resolved_by) BETWEEN 1 AND 128),
        resolved_at           TEXT {_ts('resolved_at', nullable=True)},
        updated_at            TEXT NOT NULL {_ts('updated_at')},
        CHECK ((other_lesson_id IS NULL) = (other_lesson_version IS NULL)),
        CHECK (other_lesson_id IS NULL OR NOT (other_lesson_id = lesson_id AND other_lesson_version = lesson_version)),
        CHECK (
            (status IN ('RESOLVED', 'DISMISSED'))
            = (resolution IS NOT NULL AND resolved_by IS NOT NULL AND resolved_at IS NOT NULL)
        ),
        CHECK (resolved_at IS NULL OR resolved_at >= detected_at),
        CHECK (updated_at >= detected_at),
        FOREIGN KEY (lesson_id, lesson_version) REFERENCES lesson_versions(lesson_id, version) ON DELETE CASCADE,
        FOREIGN KEY (other_lesson_id, other_lesson_version)
            REFERENCES lesson_versions(lesson_id, version) ON DELETE CASCADE
    ) STRICT
    """,
    "CREATE INDEX idx_conflicts_status ON conflicts(status, severity)",
    "CREATE INDEX idx_conflicts_lesson ON conflicts(lesson_id, lesson_version)",
    "CREATE INDEX idx_conflicts_other ON conflicts(other_lesson_id, other_lesson_version)",
    """
    CREATE UNIQUE INDEX uq_conflicts_pair
        ON conflicts(lesson_id, lesson_version, ifnull(other_lesson_id, ''), ifnull(other_lesson_version, 0), conflict_type)
    """,
    # --------------------------------------------------- audit (append-only)
    f"""
    CREATE TABLE audit_events (
        event_seq       INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id        TEXT NOT NULL UNIQUE {_ident('event_id')},
        event_type      TEXT NOT NULL
                        CHECK (length(event_type) BETWEEN 3 AND 64 AND event_type NOT GLOB '*[^A-Z0-9_]*'),
        entity_type     TEXT NOT NULL CHECK (entity_type IN {_in(AuditEntityType)}),
        entity_id       TEXT NOT NULL CHECK (length(entity_id) BETWEEN 1 AND 128),
        lesson_id       TEXT,
        lesson_version  INTEGER CHECK (lesson_version IS NULL OR lesson_version >= 1),
        from_status     TEXT CHECK (from_status IS NULL OR from_status IN {_LIFECYCLE}),
        to_status       TEXT CHECK (to_status IS NULL OR to_status IN {_LIFECYCLE}),
        actor           TEXT NOT NULL CHECK (length(actor) BETWEEN 1 AND 128),
        reason          TEXT CHECK (reason IS NULL OR length(reason) <= 2000),
        details_json    TEXT NOT NULL DEFAULT '{{}}' {_json('details_json', 'object')},
        correlation_id  TEXT CHECK (correlation_id IS NULL OR length(correlation_id) <= 128),
        occurred_at     TEXT NOT NULL {_ts('occurred_at')}
    ) STRICT
    """,
    "CREATE INDEX idx_audit_entity ON audit_events(entity_type, entity_id, event_seq)",
    "CREATE INDEX idx_audit_lesson ON audit_events(lesson_id, lesson_version, event_seq)",
    "CREATE INDEX idx_audit_occurred ON audit_events(occurred_at)",
    """
    CREATE TRIGGER trg_audit_events_no_update
    BEFORE UPDATE ON audit_events
    BEGIN
        SELECT RAISE(ABORT, 'audit_events is append-only');
    END
    """,
    """
    CREATE TRIGGER trg_audit_events_no_delete
    BEFORE DELETE ON audit_events
    BEGIN
        SELECT RAISE(ABORT, 'audit_events is append-only');
    END
    """,
)


# ---------------------------------------------------------------------------
# Migration 2: FTS5 lesson search index (BM25), kept in sync by triggers
# ---------------------------------------------------------------------------

#: FTS5 columns in order; BM25 weights live in ``retrieval.index``.
SEARCH_COLUMNS: tuple[str, ...] = ("title", "description", "query_pattern", "claims", "guidance", "tags")


def _search_values(alias: str) -> str:
    """SQL expressions producing the indexed text for one ``lesson_versions`` row.

    ``avoid_when`` / ``avoid_conditions`` are deliberately NOT indexed: matching a query
    against "do not use when X" text would rank the lesson *up* for X.
    """
    a = alias

    def arr(path: str) -> str:
        return f"ifnull((SELECT group_concat(value, ' ') FROM json_each({a}.draft_json, '{path}')), '')"

    claims = (
        "ifnull((SELECT group_concat(json_extract(value, '$.statement') || ' ' || "
        f"json_extract(value, '$.expected_observation'), ' ') FROM json_each({a}.draft_json, '$.claims')), '')"
    )
    guidance = " || ' ' || ".join(
        [arr("$.preconditions"), arr("$.expected_effects"), arr("$.scope.required_conditions")]
    )
    tags = " || ' ' || ".join(
        [
            f"{a}.fault_type",
            f"{a}.database_engine",
            f"{a}.workload_profile",
            f"{a}.table_size_band",
            f"{a}.action_id",
            f"{a}.action_fixture_id",
            f"ifnull(json_extract({a}.draft_json, '$.action.table_id'), '')",
            arr("$.action.column_ids"),
        ]
    )
    return f"{a}.rowid, {a}.lesson_id, {a}.version, {a}.title, {a}.description, {a}.query_pattern, {claims}, {guidance}, {tags}"


_SEARCH_INSERT_COLUMNS = "rowid, lesson_id, version, " + ", ".join(SEARCH_COLUMNS)

_M2_STATEMENTS: tuple[str, ...] = (
    """
    CREATE VIRTUAL TABLE lesson_search USING fts5(
        lesson_id UNINDEXED,
        version UNINDEXED,
        title, description, query_pattern, claims, guidance, tags,
        tokenize = 'porter unicode61 remove_diacritics 2'
    )
    """,
    f"""
    CREATE TRIGGER trg_lesson_versions_search_insert
    AFTER INSERT ON lesson_versions
    BEGIN
        INSERT INTO lesson_search({_SEARCH_INSERT_COLUMNS}) SELECT {_search_values('NEW')};
    END
    """,
    f"""
    CREATE TRIGGER trg_lesson_versions_search_update
    AFTER UPDATE OF draft_json, title, description, query_pattern, fault_type, database_engine,
                    workload_profile, table_size_band, action_id, action_fixture_id ON lesson_versions
    BEGIN
        DELETE FROM lesson_search WHERE rowid = OLD.rowid;
        INSERT INTO lesson_search({_SEARCH_INSERT_COLUMNS}) SELECT {_search_values('NEW')};
    END
    """,
    """
    CREATE TRIGGER trg_lesson_versions_search_delete
    AFTER DELETE ON lesson_versions
    BEGIN
        DELETE FROM lesson_search WHERE rowid = OLD.rowid;
    END
    """,
    # Backfill versions stored before this migration.
    f"INSERT INTO lesson_search({_SEARCH_INSERT_COLUMNS}) SELECT {_search_values('lv')} FROM lesson_versions AS lv",
)

#: Statement used to (re)index every lesson version, e.g. by ``rebuild_search_index``.
SEARCH_BACKFILL_SQL: str = _M2_STATEMENTS[-1]


# ---------------------------------------------------------------------------
# Migration 3: indexes for bounded, paginated API reads
# ---------------------------------------------------------------------------
# Each index matches the ORDER BY of a paginated query, so SQLite walks the index and
# stops after LIMIT rows instead of sorting every matching row first.
_M3_STATEMENTS: tuple[str, ...] = (
    # audit history of a lesson, newest-first keyset pages (event_seq < ?)
    "CREATE INDEX idx_audit_lesson_seq ON audit_events(lesson_id, event_seq)",
    # outcome history of a lesson (all versions), oldest first
    "CREATE INDEX idx_outcomes_lesson_created ON outcomes(lesson_id, created_at, feedback_id)",
    # conflict listing, newest first
    "CREATE INDEX idx_conflicts_detected ON conflicts(detected_at, conflict_id)",
)


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]

    @property
    def checksum(self) -> str:
        normalised = "\n".join(" ".join(stmt.split()) for stmt in self.statements)
        return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


MIGRATIONS: tuple[Migration, ...] = (
    Migration(version=1, name="initial_collective_memory_schema", statements=_M1_STATEMENTS),
    Migration(version=2, name="lesson_search_fts5_index", statements=_M2_STATEMENTS),
    Migration(version=3, name="pagination_indexes", statements=_M3_STATEMENTS),
)

LATEST_SCHEMA_VERSION: int = MIGRATIONS[-1].version

#: Tables created by the schema (excluding SQLite internals and the migrations table).
CORE_TABLES: frozenset[str] = frozenset(
    {
        "provenance",
        "episodes",
        "lessons",
        "lesson_versions",
        "lesson_claims",
        "lesson_reference_evidence",
        "verification_references",
        "outcomes",
        "conflicts",
        "audit_events",
    }
)

#: FTS5 virtual table(s); not STRICT, so kept separate from CORE_TABLES.
SEARCH_TABLES: frozenset[str] = frozenset({"lesson_search"})

_MIGRATIONS_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version          INTEGER PRIMARY KEY CHECK (version >= 1),
    name             TEXT NOT NULL,
    checksum         TEXT NOT NULL CHECK (length(checksum) = 64),
    contract_schema  TEXT NOT NULL,
    applied_at       TEXT NOT NULL
) STRICT
"""


def _applied(conn: sqlite3.Connection) -> dict[int, str]:
    return {int(row[0]): str(row[1]) for row in conn.execute("SELECT version, checksum FROM schema_migrations")}


def _verify_known(applied: dict[int, str], migrations: tuple[Migration, ...]) -> None:
    known = {m.version: m for m in migrations}
    unknown = sorted(v for v in applied if v not in known)
    if unknown:
        raise MemorySchemaError(
            f"Memory database has schema migration(s) {unknown[:5]} unknown to this code; "
            "refusing to run against a newer schema."
        )
    for version, checksum in applied.items():
        if known[version].checksum != checksum:
            raise MemorySchemaError(
                f"Memory database migration {version} checksum mismatch; the schema was altered or "
                "a released migration was edited."
            )


def current_schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def apply_migrations(
    conn: sqlite3.Connection,
    migrations: tuple[Migration, ...] = MIGRATIONS,
) -> list[int]:
    """Apply pending migrations; return the versions applied by this call.

    Idempotent and safe under concurrent starters: each migration runs in its own
    ``BEGIN IMMEDIATE`` transaction and re-checks what is applied after taking the lock.
    """
    conn.execute(_MIGRATIONS_TABLE)
    newly_applied: list[int] = []
    for migration in migrations:
        with transaction(conn, mode="IMMEDIATE"):
            applied = _applied(conn)
            _verify_known(applied, migrations)
            if migration.version in applied:
                continue
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations(version, name, checksum, contract_schema, applied_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    migration.version,
                    migration.name,
                    migration.checksum,
                    SCHEMA_VERSION,
                    to_db_timestamp(datetime.now(timezone.utc)),
                ),
            )
            conn.execute(f"PRAGMA user_version = {int(migration.version)}")
            newly_applied.append(migration.version)
    # Final consistency check also covers the "nothing to apply" path.
    _verify_known(_applied(conn), migrations)
    return newly_applied


__all__ = [
    "CORE_TABLES",
    "SEARCH_BACKFILL_SQL",
    "SEARCH_COLUMNS",
    "SEARCH_TABLES",
    "LATEST_SCHEMA_VERSION",
    "MIGRATIONS",
    "Migration",
    "apply_migrations",
    "current_schema_version",
]
