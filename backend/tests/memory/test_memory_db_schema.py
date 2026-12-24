"""Schema creation, migrations and storage invariants, using real contract fixtures."""

from __future__ import annotations

import json
import sqlite3

import pytest

from backend.app.contracts.enums import (
    ActionName,
    FaultType,
    LessonLifecycleStatus,
    OutcomeType,
    SourceType,
)
from backend.app.contracts.experiences import ExperienceRecord
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.retrieval import OutcomeFeedback
from backend.app.memory.db import (
    CORE_TABLES,
    LATEST_SCHEMA_VERSION,
    MIGRATIONS,
    MemoryDatabase,
    MemorySchemaError,
    Migration,
    apply_migrations,
    current_schema_version,
    from_db_timestamp,
    to_db_timestamp,
    transaction,
)
from backend.app.memory.enums import ConflictResolution, ConflictStatus, ConflictType

from backend.tests.memory.memory_seed import Seeder, now_ts


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _seed_lesson(conn, seed: Seeder, lesson_record, verification_report, **kwargs) -> str:
    with transaction(conn):
        return seed.lesson(conn, lesson_record, report=verification_report, **kwargs)


# --------------------------------------------------------------- migrations
def test_initialize_creates_all_tables(conn: sqlite3.Connection) -> None:
    tables = _tables(conn)
    assert CORE_TABLES <= tables
    assert "schema_migrations" in tables
    assert not any(name.startswith("fts5_probe") for name in tables)
    assert current_schema_version(conn) == LATEST_SCHEMA_VERSION


def test_all_core_tables_are_strict(conn: sqlite3.Connection) -> None:
    strict = {row["name"] for row in conn.execute("PRAGMA table_list") if row["strict"] == 1}
    assert CORE_TABLES <= strict


def test_migrations_are_idempotent(memory_db: MemoryDatabase) -> None:
    with memory_db.connection() as c:
        assert apply_migrations(c) == []
        rows = c.execute("SELECT version, name, contract_schema FROM schema_migrations").fetchall()
    assert [tuple(r) for r in rows] == [(m.version, m.name, "1.0.0") for m in MIGRATIONS]
    assert [tuple(r) for r in rows][:2] == [
        (1, "initial_collective_memory_schema", "1.0.0"),
        (2, "lesson_search_fts5_index", "1.0.0"),
    ]
    memory_db.initialize()  # second start is harmless


def test_fresh_database_reports_applied_versions(raw_db: MemoryDatabase) -> None:
    with raw_db.connection() as c:
        assert apply_migrations(c) == [m.version for m in MIGRATIONS]


def test_newer_unknown_schema_is_refused(memory_db: MemoryDatabase) -> None:
    with memory_db.connection() as c:
        c.execute(
            "INSERT INTO schema_migrations VALUES (99, 'future', ?, '9.9.9', ?)",
            ("f" * 64, now_ts()),
        )
    with pytest.raises(MemorySchemaError):
        memory_db.initialize()


def test_tampered_migration_checksum_is_refused(memory_db: MemoryDatabase) -> None:
    with memory_db.connection() as c:
        c.execute("UPDATE schema_migrations SET checksum = ? WHERE version = 1", ("0" * 64,))
    with pytest.raises(MemorySchemaError):
        memory_db.initialize()


def test_failed_migration_rolls_back_completely(raw_db: MemoryDatabase) -> None:
    broken = MIGRATIONS + (
        Migration(
            version=LATEST_SCHEMA_VERSION + 1,
            name="broken",
            statements=("CREATE TABLE half_done (id INTEGER) STRICT", "NOT SQL"),
        ),
    )
    with raw_db.connection() as c:
        with pytest.raises(sqlite3.OperationalError):
            apply_migrations(c, broken)
        assert "half_done" not in _tables(c)
        assert current_schema_version(c) == LATEST_SCHEMA_VERSION
        assert [r[0] for r in c.execute("SELECT version FROM schema_migrations")] == [m.version for m in MIGRATIONS]


# ------------------------------------------------------- foreign keys / FK
def test_foreign_keys_are_enforced(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO lesson_claims(lesson_id, version, claim_id, ordinal, statement, claim_type, criticality, "
            "expected_observation, required_evidence_types_json) VALUES "
            "('missing_lesson', 1, 'claim_x', 0, 'A statement of sufficient length', 'PERFORMANCE', 'CRITICAL', "
            "'observed', '[\"SANDBOX_RUN\"]')"
        )


def test_lesson_requires_its_current_version_at_commit(conn: sqlite3.Connection) -> None:
    ts = now_ts()
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(conn):
            conn.execute(
                "INSERT INTO lessons(lesson_id, current_version, created_at, updated_at) VALUES (?, 2, ?, ?)",
                ("lesson_x", ts, ts),
            )
    assert conn.execute("SELECT COUNT(*) FROM lessons").fetchone()[0] == 0


def test_verified_version_requires_verification_reference_row(conn, seed: Seeder, lesson_record) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(conn):
            seed.lesson(conn, lesson_record, report=None)  # verification_id points nowhere
    assert conn.execute("SELECT COUNT(*) FROM lesson_versions").fetchone()[0] == 0


# ---------------------------------------------------- contract round trips
def test_episode_round_trips_experience_record(conn, seed: Seeder, experience: ExperienceRecord) -> None:
    with transaction(conn):
        seed.episode(conn, experience)
    row = conn.execute("SELECT * FROM episodes WHERE experience_id = ?", (experience.experience_id,)).fetchone()
    assert row["visibility"] == "PRIVATE"
    assert row["provenance_id"].startswith("prov_")
    assert ExperienceRecord.model_validate_json(row["record_json"]) == experience
    assert from_db_timestamp(row["created_at"]) == experience.created_at
    prov = conn.execute("SELECT * FROM provenance WHERE provenance_id = ?", (row["provenance_id"],)).fetchone()
    assert prov["source_run_id"] == experience.run_id
    assert prov["source_type"] == SourceType.AGENT_RUN.value


def test_episode_visibility_cannot_be_shared(conn, seed: Seeder, experience) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(conn):
            seed.episode(conn, experience, visibility="SHARED")


def test_provenance_is_deduplicated_by_content_hash(conn, seed: Seeder, experience) -> None:
    with transaction(conn):
        first = seed.provenance(conn, experience.provenance)
        second = seed.provenance(conn, experience.provenance)
    assert first == second
    assert conn.execute("SELECT COUNT(*) FROM provenance").fetchone()[0] == 1


def test_lesson_record_round_trips(conn, seed: Seeder, lesson_record: LessonRecord, verification_report) -> None:
    _seed_lesson(conn, seed, lesson_record, verification_report)
    lesson = conn.execute("SELECT * FROM lessons WHERE lesson_id = ?", (lesson_record.lesson_id,)).fetchone()
    version = conn.execute(
        "SELECT * FROM lesson_versions WHERE lesson_id = ? AND version = ?",
        (lesson_record.lesson_id, lesson_record.version),
    ).fetchone()
    assert lesson["memory_tier"] == "SHARED"
    assert lesson["authority"] == "MEMBER_2_MEMORY_SERVICE"
    assert lesson["current_version"] == lesson_record.version
    assert version["lifecycle_status"] == lesson_record.lifecycle_status.value
    assert version["verification_id"] == lesson_record.verification_id
    assert LessonDraft.model_validate_json(version["draft_json"]) == lesson_record.draft

    rebuilt = LessonRecord(
        lesson_id=lesson["lesson_id"],
        version=version["version"],
        lifecycle_status=LessonLifecycleStatus(version["lifecycle_status"]),
        draft=LessonDraft.model_validate_json(version["draft_json"]),
        created_at=from_db_timestamp(version["created_at"]),
        updated_at=from_db_timestamp(version["updated_at"]),
        verification_id=version["verification_id"],
        verification_policy_version=version["verification_policy_version"],
        idempotency_key=version["idempotency_key"],
    )
    assert rebuilt == lesson_record

    claims = conn.execute(
        "SELECT claim_id FROM lesson_claims WHERE lesson_id = ? ORDER BY ordinal", (lesson_record.lesson_id,)
    ).fetchall()
    assert [c[0] for c in claims] == [c.claim_id for c in lesson_record.draft.claims]
    ref = conn.execute(
        "SELECT * FROM verification_references WHERE verification_id = ?", (lesson_record.verification_id,)
    ).fetchone()
    assert ref["disposition"] == "APPLIED"
    assert ref["verifier_mode"] == "FAKE" and ref["is_simulated"] == 1
    assert ref["supported_count"] == len(verification_report.claim_assessments)


def test_lesson_idempotency_key_is_unique(conn, seed: Seeder, lesson_record, verification_report) -> None:
    _seed_lesson(conn, seed, lesson_record, verification_report)
    dup = lesson_record.model_copy(update={"lesson_id": "lesson_dup_001", "verification_id": None,
                                           "verification_policy_version": None,
                                           "lifecycle_status": LessonLifecycleStatus.CANDIDATE})
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(conn):
            seed.lesson(conn, dup)


def test_candidate_lesson_needs_no_verification(conn, seed: Seeder, lesson_record) -> None:
    candidate = lesson_record.model_copy(
        update={"lifecycle_status": LessonLifecycleStatus.CANDIDATE, "verification_id": None,
                "verification_policy_version": None}
    )
    with transaction(conn):
        seed.lesson(conn, candidate)
    assert conn.execute("SELECT lifecycle_status FROM lesson_versions").fetchone()[0] == "CANDIDATE"


@pytest.mark.parametrize("status", list(LessonLifecycleStatus))
def test_every_contract_lifecycle_status_is_storable(
    conn, seed: Seeder, lesson_record, verification_report, status: LessonLifecycleStatus
) -> None:
    record = lesson_record.model_copy(update={"lifecycle_status": status})
    with transaction(conn):
        seed.lesson(conn, record, report=verification_report)
    assert conn.execute("SELECT lifecycle_status FROM lesson_versions").fetchone()[0] == status.value


def test_verified_without_verification_id_is_rejected(conn, seed: Seeder, lesson_record) -> None:
    candidate = lesson_record.model_copy(
        update={"lifecycle_status": LessonLifecycleStatus.CANDIDATE, "verification_id": None,
                "verification_policy_version": None}
    )
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(conn):
            seed.lesson(conn, candidate, version_overrides={"lifecycle_status": "VERIFIED"})


@pytest.mark.parametrize(
    "override",
    [
        {"lifecycle_status": "PROMOTED"},
        {"fault_type": "DISK_FULL"},
        {"database_engine": "UNKNOWN"},
        {"workload_profile": "UNKNOWN"},
        {"action_id": "execute_sql"},
        {"draft_json": "not json"},
        {"content_hash": "short"},
        {"created_at": "2026-12-24 10:00:00"},
        {"updated_at": "2000-01-01T00:00:00.000000Z"},
        {"supersedes_version": 1},
    ],
)
def test_lesson_version_check_constraints(conn, seed: Seeder, lesson_record, verification_report, override) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        with transaction(conn):
            seed.lesson(conn, lesson_record, report=verification_report, version_overrides=override)


def test_reference_tier_and_invalid_tier(conn, seed: Seeder, lesson_record) -> None:
    candidate = lesson_record.model_copy(
        update={"lifecycle_status": LessonLifecycleStatus.CANDIDATE, "verification_id": None,
                "verification_policy_version": None}
    )
    with transaction(conn):
        seed.lesson(conn, candidate, tier="REFERENCE")
    assert conn.execute("SELECT memory_tier FROM lessons").fetchone()[0] == "REFERENCE"
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(conn):
            seed.lesson(conn, candidate, tier="PRIVATE", lesson_id="lesson_private_001")


def test_contract_enums_match_schema_checks(conn: sqlite3.Connection) -> None:
    ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'lesson_versions'").fetchone()[0]
    for enum_cls in (LessonLifecycleStatus, FaultType, ActionName):
        for member in enum_cls:
            assert f"'{member.value}'" in ddl
    outcome_ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'outcomes'").fetchone()[0]
    for member in OutcomeType:
        assert f"'{member.value}'" in outcome_ddl


# ------------------------------------------------------------ verification
def test_verification_mode_and_simulation_must_agree(conn, seed: Seeder, lesson_record, verification_report) -> None:
    candidate = lesson_record.model_copy(
        update={"lifecycle_status": LessonLifecycleStatus.CANDIDATE, "verification_id": None,
                "verification_policy_version": None}
    )
    with transaction(conn):
        seed.lesson(conn, candidate)
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(conn):
            seed.verification(conn, verification_report, applied_status="VERIFIED", is_simulated=0)
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(conn):  # APPLIED must record the resulting status
            seed.verification(conn, verification_report, applied_status=None)
    with transaction(conn):  # a rejected (stale) report is stored without applied status
        seed.verification(conn, verification_report, applied_status=None, disposition="REJECTED_STALE")
    assert conn.execute("SELECT disposition FROM verification_references").fetchone()[0] == "REJECTED_STALE"


def test_verification_must_reference_existing_lesson_version(conn, seed: Seeder, verification_report) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(conn):
            seed.verification(conn, verification_report, applied_status="VERIFIED")


# ---------------------------------------------------------------- outcomes
def test_outcome_round_trips(conn, seed: Seeder, lesson_record, verification_report, outcome_feedback) -> None:
    _seed_lesson(conn, seed, lesson_record, verification_report)
    with transaction(conn):
        seed.outcome(conn, outcome_feedback)
    row = conn.execute("SELECT * FROM outcomes").fetchone()
    assert OutcomeFeedback.model_validate_json(row["record_json"]) == outcome_feedback
    assert json.loads(row["metrics_json"]) == outcome_feedback.metrics


def test_outcome_requires_known_lesson_version(conn, seed: Seeder, lesson_record, verification_report,
                                               outcome_feedback) -> None:
    _seed_lesson(conn, seed, lesson_record, verification_report)
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(conn):
            seed.outcome(conn, outcome_feedback, lesson_version=7)
    with pytest.raises(sqlite3.IntegrityError):
        with transaction(conn):
            seed.outcome(conn, outcome_feedback, outcome="GREAT")


# --------------------------------------------------------------- conflicts
@pytest.fixture
def two_lessons(conn, seed: Seeder, lesson_record, verification_report) -> tuple[str, str]:
    _seed_lesson(conn, seed, lesson_record, verification_report)
    other = lesson_record.model_copy(
        update={"lifecycle_status": LessonLifecycleStatus.CANDIDATE, "verification_id": None,
                "verification_policy_version": None}
    )
    with transaction(conn):
        seed.lesson(conn, other, lesson_id="lesson_other_001")
    return lesson_record.lesson_id, "lesson_other_001"


def test_conflict_lifecycle_constraints(conn, seed: Seeder, two_lessons) -> None:
    with transaction(conn):
        conflict_id = seed.conflict(conn)
    ts = now_ts()
    # RESOLVED without resolution metadata is rejected.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE conflicts SET status = 'RESOLVED' WHERE conflict_id = ?", (conflict_id,))
    conn.execute(
        "UPDATE conflicts SET status = 'RESOLVED', resolution = ?, resolved_by = 'reviewer_1', resolved_at = ?, "
        "updated_at = ? WHERE conflict_id = ?",
        (ConflictResolution.KEEP_BOTH_SCOPED.value, ts, ts, conflict_id),
    )
    assert conn.execute("SELECT status FROM conflicts").fetchone()[0] == ConflictStatus.RESOLVED.value
    # Re-opening without clearing resolution is rejected.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE conflicts SET status = 'OPEN' WHERE conflict_id = ?", (conflict_id,))


def test_conflict_rejects_self_reference_duplicates_and_bad_enums(conn, seed: Seeder, two_lessons) -> None:
    primary, _ = two_lessons
    with pytest.raises(sqlite3.IntegrityError):
        seed.conflict(conn, other_lesson_id=primary, other_lesson_version=1)
    seed.conflict(conn)
    with pytest.raises(sqlite3.IntegrityError):
        seed.conflict(conn)  # same pair + type
    seed.conflict(conn, conflict_type=ConflictType.OVERLAPPING_SCOPE.value)  # different type is fine
    with pytest.raises(sqlite3.IntegrityError):
        seed.conflict(conn, conflict_type="VIBES")
    with pytest.raises(sqlite3.IntegrityError):
        seed.conflict(conn, other_lesson_id="lesson_other_001", other_lesson_version=None)
    with pytest.raises(sqlite3.IntegrityError):
        seed.conflict(conn, other_lesson_id="lesson_ghost", other_lesson_version=1)


def test_single_lesson_conflict_is_allowed_once(conn, seed: Seeder, two_lessons) -> None:
    kwargs = {"other_lesson_id": None, "other_lesson_version": None,
              "conflict_type": ConflictType.OUTCOME_CONTRADICTION.value}
    seed.conflict(conn, **kwargs)
    with pytest.raises(sqlite3.IntegrityError):
        seed.conflict(conn, **kwargs)


# ------------------------------------------------------------------- audit
def test_audit_events_are_append_only(conn, seed: Seeder) -> None:
    event_id = seed.audit(conn)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE audit_events SET reason = 'rewritten' WHERE event_id = ?", (event_id,))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM audit_events WHERE event_id = ?", (event_id,))
    assert conn.execute("SELECT reason FROM audit_events").fetchone()[0] == "candidate admitted"


def test_audit_survives_without_lesson_and_orders_events(conn, seed: Seeder) -> None:
    seed.audit(conn, event_type="VERIFICATION_REJECTED", entity_type="VERIFICATION", entity_id="ver_unknown",
               lesson_id="lesson_never_stored", to_status=None)
    seed.audit(conn)
    seqs = [row[0] for row in conn.execute("SELECT event_seq FROM audit_events ORDER BY event_seq")]
    assert seqs == sorted(seqs) and len(seqs) == 2


@pytest.mark.parametrize(
    "override",
    [
        {"event_type": "lower_case"},
        {"entity_type": "USER"},
        {"to_status": "PROMOTED"},
        {"details_json": "[]"},
        {"event_id": "bad id with spaces"},
        {"occurred_at": "yesterday"},
    ],
)
def test_audit_check_constraints(conn, seed: Seeder, override) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        seed.audit(conn, **override)


# ------------------------------------------------------------------- codec
def test_timestamp_codec_is_canonical_utc() -> None:
    from datetime import datetime, timedelta, timezone

    aware = datetime(2026, 12, 24, 15, 30, 0, 123, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    text = to_db_timestamp(aware)
    assert text == "2026-12-24T10:00:00.000123Z"
    assert from_db_timestamp(text) == aware
    with pytest.raises(ValueError):
        to_db_timestamp(datetime(2026, 12, 24))
