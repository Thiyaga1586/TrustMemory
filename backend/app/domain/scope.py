"""Pure scope-compatibility matching between lesson drafts and task contexts.

This module intentionally depends only on the frozen shared contracts so both
orchestration policies and memory adapters can reuse it without coupling to
each other's implementations.
"""

from __future__ import annotations

from backend.app.contracts.lessons import LessonDraft, parse_version
from backend.app.contracts.tasks import TaskContext


def check_lesson_scope(draft: LessonDraft, task: TaskContext) -> tuple[bool, str]:
    """Return ``(compatible, explanation)`` for a lesson draft against a task context."""
    scope = draft.scope
    if draft.fault_type is not task.fault_type or scope.fault_type is not task.fault_type:
        return (
            False,
            f"fault_type {scope.fault_type.value} is incompatible with task fault_type {task.fault_type.value}",
        )
    if scope.database_engine is not task.database_engine:
        return (
            False,
            f"database_engine {scope.database_engine.value} is incompatible with task engine {task.database_engine.value}",
        )
    if scope.workload_profile is not task.workload_profile:
        return (
            False,
            f"workload_profile {scope.workload_profile.value} is incompatible with task workload {task.workload_profile.value}",
        )
    if scope.table_size_band is not task.row_count_band:
        return (
            False,
            f"table_size_band {scope.table_size_band.value} is incompatible with task band {task.row_count_band.value}",
        )
    try:
        task_version = parse_version(task.database_version)
        if scope.minimum_database_version and task_version < parse_version(scope.minimum_database_version):
            return (
                False,
                f"task database version {task.database_version} is below the lesson minimum {scope.minimum_database_version}",
            )
        if scope.maximum_database_version and task_version > parse_version(scope.maximum_database_version):
            return (
                False,
                f"task database version {task.database_version} is above the lesson maximum {scope.maximum_database_version}",
            )
    except (ValueError, AttributeError):
        return (False, "task or lesson scope contains a missing or unparseable database version bound")
    if draft.action.fixture_id != task.fixture_id:
        return (
            False,
            f"lesson action targets fixture {draft.action.fixture_id}, not the task fixture {task.fixture_id}",
        )
    if draft.action.database_engine is not task.database_engine:
        return (False, "lesson action targets a different database engine than the task")
    return (
        True,
        "Engine, version bounds, fault type, workload profile, table size band and fixture action target are compatible.",
    )


__all__ = ["check_lesson_scope"]
