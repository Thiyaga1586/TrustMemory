"""EpisodeRepository: private ExperienceRecord persistence and isolation."""

from __future__ import annotations

import pytest

from backend.app.contracts.experiences import ExperienceRecord
from backend.app.memory.db import (
    MemoryConflictError,
    MemoryCorruptionError,
    MemoryDatabase,
    MemoryNotFoundError,
    MemoryValidationError,
    transaction,
)
from backend.app.memory.enums import AuditEntityType, AuditEventType
from backend.app.memory.repositories import EpisodeRepository
from backend.app.memory.repositories import episodes as episodes_module
from backend.app.ports.base import PortConflictError, PortNotFoundError, PortValidationError


def _variant(base: ExperienceRecord, *, experience_id: str, agent_id: str | None = None,
             task_id: str | None = None, created_offset_s: int = 0) -> ExperienceRecord:
    """Contract-valid copy with new IDs (provenance kept consistent)."""
    from datetime import timedelta

    data = base.model_dump(mode="json")
    data["experience_id"] = experience_id
    if agent_id:
        data["agent_id"] = agent_id
        data["provenance"]["source_agent_id"] = agent_id
    if task_id:
        data["task_id"] = task_id
        data["provenance"]["source_task_id"] = task_id
    record = ExperienceRecord.model_validate(data)
    return record.model_copy(update={"created_at": record.created_at + timedelta(seconds=created_offset_s)})


def _count(db: MemoryDatabase, table: str) -> int:
    with db.connection() as c:
        return int(c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # table names are test constants


# ----------------------------------------------------------------- save/read
def test_save_and_read_round_trips_contract(episode_repo: EpisodeRepository, experience: ExperienceRecord) -> None:
    result = episode_repo.save_episode(experience)
    assert result.created is True
    assert result.record == experience
    loaded = episode_repo.get_episode(experience.experience_id, agent_id=experience.agent_id)
    assert isinstance(loaded, ExperienceRecord)
    assert loaded == experience
    assert loaded.model_dump() == experience.model_dump()


def test_save_writes_identifier_only_audit_event(episode_repo, audit_repo, experience) -> None:
    episode_repo.save_episode(experience, correlation_id="corr_episode_1")
    events = audit_repo.events_for_entity(AuditEntityType.EPISODE, experience.experience_id)
    assert [e.event_type for e in events] == [AuditEventType.EPISODE_RECORDED]
    assert events[0].correlation_id == "corr_episode_1"
    assert set(events[0].details) == {"agent_id", "run_id", "task_id"}
    assert experience.summary not in str(events[0].details)


def test_identical_replay_is_idempotent(episode_repo, memory_db, experience) -> None:
    first = episode_repo.save_episode(experience)
    second = episode_repo.save_episode(experience)
    assert second.created is False
    assert second.record == experience
    assert second.recorded_at == first.recorded_at
    assert _count(memory_db, "episodes") == 1
    assert _count(memory_db, "audit_events") == 1


def test_conflicting_replay_is_rejected(episode_repo, experience) -> None:
    episode_repo.save_episode(experience)
    changed = experience.model_copy(update={"summary": "A completely different summary of the same run."})
    with pytest.raises(MemoryConflictError) as info:
        episode_repo.save_episode(changed)
    assert isinstance(info.value, PortConflictError)
    assert episode_repo.get_episode(experience.experience_id, agent_id=experience.agent_id) == experience


# --------------------------------------------------------------- isolation
def test_other_agents_cannot_read_private_episode(episode_repo, experience) -> None:
    episode_repo.save_episode(experience)
    with pytest.raises(MemoryNotFoundError) as info:
        episode_repo.get_episode(experience.experience_id, agent_id="agent_beta")
    assert isinstance(info.value, PortNotFoundError)
    # Same error as a genuinely missing episode: existence is not leaked.
    with pytest.raises(MemoryNotFoundError) as missing:
        episode_repo.get_episode("exp_does_not_exist", agent_id="agent_beta")
    assert info.value.message == missing.value.message
    assert episode_repo.list_episodes(agent_id="agent_beta") == []
    assert episode_repo.count_episodes(agent_id="agent_beta") == 0


def test_episodes_never_become_lessons(episode_repo, memory_db, experience) -> None:
    episode_repo.save_episode(experience)
    assert _count(memory_db, "lessons") == 0
    assert _count(memory_db, "lesson_versions") == 0
    with memory_db.connection() as c:
        assert c.execute("SELECT visibility FROM episodes").fetchone()[0] == "PRIVATE"


def test_list_is_owner_scoped_newest_first_and_filterable(episode_repo, experience) -> None:
    older = _variant(experience, experience_id="exp_alpha_older", created_offset_s=-60)
    newer = _variant(experience, experience_id="exp_alpha_newer", task_id="task_other", created_offset_s=60)
    other_agent = _variant(experience, experience_id="exp_beta_001", agent_id="agent_beta")
    for record in (experience, older, newer, other_agent):
        episode_repo.save_episode(record)

    listed = episode_repo.list_episodes(agent_id=experience.agent_id)
    assert [r.experience_id for r in listed] == ["exp_alpha_newer", experience.experience_id, "exp_alpha_older"]
    assert [r.experience_id for r in episode_repo.list_episodes(agent_id=experience.agent_id, task_id="task_other")] \
        == ["exp_alpha_newer"]
    assert len(episode_repo.list_episodes(agent_id=experience.agent_id, limit=1)) == 1
    assert [r.experience_id for r in episode_repo.list_episodes(agent_id="agent_beta")] == ["exp_beta_001"]
    assert episode_repo.count_episodes(agent_id=experience.agent_id) == 3


def test_shared_provenance_row_is_reused(episode_repo, memory_db, experience) -> None:
    episode_repo.save_episode(experience)
    episode_repo.save_episode(_variant(experience, experience_id="exp_alpha_002"))
    assert _count(memory_db, "provenance") == 1


# ---------------------------------------------------------- invalid input
@pytest.mark.parametrize(
    "update",
    [
        {"visibility": "SHARED"},
        {"run_id": "run_mismatch"},  # must equal provenance.source_run_id
        {"observations": []},
        {"summary": "short"},
    ],
)
def test_contract_invalid_records_are_rejected(episode_repo, memory_db, experience, update) -> None:
    invalid = experience.model_copy(update=update)  # model_copy skips validation
    with pytest.raises(MemoryValidationError) as info:
        episode_repo.save_episode(invalid)
    assert isinstance(info.value, PortValidationError)
    assert _count(memory_db, "episodes") == 0


def test_non_contract_input_is_rejected(episode_repo, experience) -> None:
    with pytest.raises(MemoryValidationError):
        episode_repo.save_episode(experience.model_dump())  # type: ignore[arg-type]


@pytest.mark.parametrize("kwargs", [{"agent_id": "bad agent"}, {"agent_id": ""}, {"agent_id": "a", "limit": 0},
                                    {"agent_id": "a", "limit": 201}, {"agent_id": "a", "limit": True}])
def test_invalid_list_arguments(episode_repo, kwargs) -> None:
    with pytest.raises(MemoryValidationError):
        episode_repo.list_episodes(**kwargs)


def test_invalid_lookup_identifier(episode_repo) -> None:
    with pytest.raises(MemoryValidationError):
        episode_repo.get_episode("exp' OR '1'='1", agent_id="agent_alpha")


# ------------------------------------------------------- rollback/atomicity
def test_failure_mid_save_rolls_back_everything(episode_repo, memory_db, experience, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(episodes_module, "append_audit_event", boom)
    with pytest.raises(RuntimeError):
        episode_repo.save_episode(experience)
    assert _count(memory_db, "episodes") == 0
    assert _count(memory_db, "provenance") == 0
    monkeypatch.undo()
    assert episode_repo.save_episode(experience).created is True


def test_joins_caller_transaction_and_rolls_back_with_it(episode_repo, memory_db, experience) -> None:
    conn = memory_db.connect()
    try:
        with pytest.raises(RuntimeError):
            with transaction(conn):
                episode_repo.save_episode(experience, conn=conn)
                assert episode_repo.count_episodes(agent_id=experience.agent_id, conn=conn) == 1
                raise RuntimeError("outer unit of work failed")
    finally:
        conn.close()
    assert _count(memory_db, "episodes") == 0


# --------------------------------------------------------------- corruption
def test_tampered_record_is_detected(episode_repo, memory_db, experience) -> None:
    episode_repo.save_episode(experience)
    with memory_db.connection() as c:
        c.execute("UPDATE episodes SET agent_id = 'agent_beta'")
    with pytest.raises(MemoryCorruptionError):
        episode_repo.get_episode(experience.experience_id, agent_id="agent_beta")


def test_tampered_provenance_is_detected(episode_repo, memory_db, experience) -> None:
    episode_repo.save_episode(experience)
    with memory_db.connection() as c:
        c.execute("UPDATE provenance SET model_id = 'tampered-model'")
    with pytest.raises(MemoryCorruptionError):
        episode_repo.get_episode(experience.experience_id, agent_id=experience.agent_id)
