"""Safety validation helpers shared by runtime, extraction and orchestration."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from backend.app.contracts.actions import (
    ActionSpec,
    AnalyzeTableAction,
    CacheReadQueryAction,
    CreateIndexAction,
    RetryWithBackoffAction,
)
from backend.app.contracts.tasks import TaskContext
from backend.app.core.errors import ActionRejectedError

_ID_SAFE = re.compile(r"[^A-Za-z0-9._:\-]+")


def safe_identifier(prefix: str, value: str, *, max_length: int = 128) -> str:
    """Build a deterministic Identifier (<=128 chars, safe charset) from ``value``."""
    cleaned = _ID_SAFE.sub("_", str(value)).strip("_") or "x"
    candidate = f"{prefix}{cleaned}"
    if len(candidate) <= max_length:
        return candidate
    digest = hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:32]
    room = max_length - len(prefix) - len(digest) - 1
    return f"{prefix}{cleaned[:room]}_{digest}"


def stable_key(prefix: str, *parts: str, max_length: int = 128) -> str:
    """Stable idempotency key from multiple parts (always <= max_length)."""
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
    return f"{prefix}_{digest}"[:max_length]


def validate_action_targets_task(action: ActionSpec, task: TaskContext) -> None:
    """Ensure an agent-proposed action only targets the task's verified fixture.

    Raises ActionRejectedError (ACTION_REJECTED) on any mismatch.
    """
    if action.fixture_id != task.fixture_id:
        raise ActionRejectedError(
            "Proposed action must target the task's verified fixture; fixture substitution is rejected.",
            details={"action_id": action.action_id.value, "expected_fixture_id": task.fixture_id},
        )
    if action.database_engine is not task.database_engine:
        raise ActionRejectedError(
            "Proposed action database_engine does not match the task's verified engine.",
            details={"action_id": action.action_id.value, "expected_engine": task.database_engine.value},
        )
    if isinstance(action, (CreateIndexAction, AnalyzeTableAction)):
        if action.table_id not in task.table_ids:
            raise ActionRejectedError(
                "Proposed action targets a table that is not part of the task context.",
                details={"action_id": action.action_id.value, "table_id": action.table_id},
            )
    if isinstance(action, CacheReadQueryAction):
        if action.query_template_id != task.query_template_id:
            raise ActionRejectedError(
                "cache_read_query must target the task's query template.",
                details={"action_id": action.action_id.value},
            )
    if isinstance(action, RetryWithBackoffAction):
        if action.deadline_ms <= 0:  # pragma: no cover - contract enforces >= 100
            raise ActionRejectedError("retry_with_backoff requires a positive deadline.")


def action_matches_lesson(action: ActionSpec, expected: ActionSpec) -> bool:
    """Compare canonical action payloads (used for memory usage accounting)."""
    return action.model_dump_json() == expected.model_dump_json()


def payload_without_secrets(mapping: dict[str, Any]) -> dict[str, Any]:
    """Defensive shallow copy for provider payload construction."""
    return dict(mapping)


__all__ = [
    "action_matches_lesson",
    "payload_without_secrets",
    "safe_identifier",
    "stable_key",
    "validate_action_targets_task",
]
