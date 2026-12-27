"""Unit tests for the neutral domain scope-compatibility matcher."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.app.contracts.enums import (
    DatabaseEngine,
    FaultType,
    TableSizeBand,
    WorkloadProfile,
)
from backend.app.contracts.lessons import LessonDraft
from backend.app.contracts.tasks import TaskContext
from backend.app.domain import check_lesson_scope

FIXTURES = Path(__file__).resolve().parents[2] / "app" / "contracts" / "fixtures" / "valid"


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _draft(**updates: Any) -> LessonDraft:
    data = _load("lesson_draft.json")
    data.update(updates)
    return LessonDraft.model_validate(data)


def _task(**updates: Any) -> TaskContext:
    data = _load("task_context.json")
    data.update(updates)
    return TaskContext.model_validate(data)


def test_compatible_engine_workload_band_and_version() -> None:
    draft = _draft()
    task = _task()
    compatible, explanation = check_lesson_scope(draft, task)
    assert compatible is True
    assert "compatible" in explanation.lower()


def test_incompatible_engine_in_scope_and_action() -> None:
    draft = _draft()
    task = _task(database_engine=DatabaseEngine.MYSQL)
    compatible, explanation = check_lesson_scope(draft, task)
    assert compatible is False
    assert "database_engine" in explanation

    # Scope matches task engine, but action targets a different engine.
    mismatched_action = draft.model_copy(
        update={"action": draft.action.model_copy(update={"database_engine": DatabaseEngine.SQLITE})}
    )
    compatible2, explanation2 = check_lesson_scope(mismatched_action, _task())
    assert compatible2 is False
    assert "different database engine" in explanation2.lower()


def test_compatible_and_incompatible_workload() -> None:
    draft = _draft()
    compatible, _ = check_lesson_scope(draft, _task(workload_profile=WorkloadProfile.READ_HEAVY))
    assert compatible is True

    incompatible, explanation = check_lesson_scope(draft, _task(workload_profile=WorkloadProfile.WRITE_HEAVY))
    assert incompatible is False
    assert "workload_profile" in explanation


def test_incompatible_fault_type_table_size_and_fixture() -> None:
    draft = _draft()
    ok_fault, exp_fault = check_lesson_scope(draft, _task(fault_type=FaultType.LOCK_CONTENTION))
    assert ok_fault is False and "fault_type" in exp_fault

    ok_band, exp_band = check_lesson_scope(draft, _task(row_count_band=TableSizeBand.SMALL))
    assert ok_band is False and "table_size_band" in exp_band

    ok_fix, exp_fix = check_lesson_scope(draft, _task(fixture_id="fixture_other_v2"))
    assert ok_fix is False and "fixture" in exp_fix


def test_version_incompatibility_below_min_and_above_max() -> None:
    data = _load("lesson_draft.json")
    data["scope"]["minimum_database_version"] = "14.0"
    data["scope"]["maximum_database_version"] = "16.0"
    draft = LessonDraft.model_validate(data)

    ok_in, _ = check_lesson_scope(draft, _task(database_version="15.4"))
    assert ok_in is True

    ok_low, exp_low = check_lesson_scope(draft, _task(database_version="13.9"))
    assert ok_low is False and "below" in exp_low

    ok_high, exp_high = check_lesson_scope(draft, _task(database_version="17.0"))
    assert ok_high is False and "above" in exp_high


def test_missing_or_unparseable_version_context_fails_closed() -> None:
    draft = _draft()
    # model_construct simulates a malformed/missing version bypassing request validation.
    bad_task = _task().model_copy(update={"database_version": "not-a-version"})
    compatible, explanation = check_lesson_scope(draft, bad_task)
    assert compatible is False
    assert "version" in explanation.lower()

    empty_task = _task().model_copy(update={"database_version": ""})
    compatible_empty, explanation_empty = check_lesson_scope(draft, empty_task)
    assert compatible_empty is False
    assert "version" in explanation_empty.lower()


def test_conditional_restrictions_metadata_preserved_with_matching_scope() -> None:
    data = _load("lesson_draft.json")
    data["scope"]["required_conditions"] = ["read-heavy analytics workload", "replica lag < 1s"]
    data["scope"]["avoid_conditions"] = ["high-churn write table"]
    draft = LessonDraft.model_validate(data)
    compatible, explanation = check_lesson_scope(draft, _task())
    assert compatible is True
    assert "compatible" in explanation.lower()
    # Conditional restrictions stay explicit on the draft for callers/agents to evaluate.
    assert "replica lag < 1s" in draft.scope.required_conditions
    assert "high-churn write table" in draft.scope.avoid_conditions
