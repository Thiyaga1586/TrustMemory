"""Pure scope-compatibility matching between lesson drafts and task contexts.

This module intentionally depends only on the frozen shared contracts so both
orchestration policies and memory adapters can reuse it without coupling to
each other's implementations.
"""

from __future__ import annotations

from backend.app.contracts.enums import DatabaseEngine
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
    # The live SQLite verifier admits registered query templates only. Legacy
    # non-SQLite lesson descriptions may contain prose or an SQL pattern.
    pattern = scope.query_pattern
    prefix = "fixture query template "
    if pattern.startswith(prefix):
        query_id = pattern[len(prefix) :]
    elif pattern.startswith("query_template_"):
        query_id = pattern
    else:
        query_id = None
    if query_id is not None and query_id != task.query_template_id:
        return False, "Declared query template is incompatible with task query_template_id"
    if getattr(draft.action, "query_template_id", task.query_template_id) != task.query_template_id:
        return False, "Action targets a different query template than the task"
    if hasattr(draft.action, "table_id") and draft.action.table_id not in task.table_ids:
        return False, "Action targets a table outside the task"
    if scope.database_engine is DatabaseEngine.SQLITE:
        if query_id is None:
            return False, "SQLite lesson scope requires an explicit registered query template"
        if not registered_conditions_match(draft, task):
            return False, "SQLite preconditions or avoid conditions do not match structured task context"
    return (
        True,
        "Engine, version bounds, fault type, workload profile, table size band and fixture action target are compatible.",
    )


def registered_conditions_match(draft: LessonDraft, task: TaskContext) -> bool:
    """Conservatively evaluate the supported SQLite condition grammar.

    Positive and negative lists have distinct polarity, so a true positive
    predicate in an avoid list can never be mistaken for a safe restriction.
    """
    fixture, query, version = task.fixture_id, task.query_template_id, task.database_version
    workload, engine = task.workload_profile.value, task.database_engine.value
    positive = {
        f"fixture {fixture}",
        f"fixture {fixture} is available",
        f"verified fixture {fixture}",
        f"fixture {fixture} at database version {version}",
        f"query template is {query}",
        f"query template {query}",
        f"workload profile is {workload}",
        f"database version is {version}",
        *(f"table {table} exists in fixture {fixture}" for table in task.table_ids),
    }
    inactive_avoid = {
        f"workload is not {workload}",
        f"workload differs from {workload}",
        f"database engine is not {engine}",
        f"fixture is not {fixture}",
    }
    return set(draft.preconditions + draft.scope.required_conditions).issubset(positive) and set(
        draft.avoid_when + draft.scope.avoid_conditions
    ).issubset(inactive_avoid)


__all__ = ["check_lesson_scope"]
