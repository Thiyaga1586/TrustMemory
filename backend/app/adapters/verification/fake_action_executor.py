"""Deterministic FAKE action executor (Member 3 boundary double).

Executes no real database work. Every result is labelled ``simulated=True`` and
``verifier_mode=FAKE`` and is idempotent per ``idempotency_key``.
"""

from __future__ import annotations

import hashlib
import threading

from backend.app.contracts.actions import (
    ActionSpec,
    AnalyzeTableAction,
    CacheReadQueryAction,
    CreateIndexAction,
    RetryWithBackoffAction,
    ToolExecutionResult,
)
from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import (
    ProviderMode,
    ToolExecutionStatus,
)
from backend.app.contracts.errors import ErrorCode
from backend.app.contracts.tasks import TaskContext
from backend.app.ports.action_executor_port import ActionExecutorPort
from backend.app.ports.base import DependencyDescriptor
from .exceptions import verification_validation

FAKE_EXECUTOR_ADAPTER = "FakeActionExecutor"
FAKE_EXECUTOR_VERSION = "fake-action-executor-1.0.0"

_LATENCY_AFTER = {
    "create_index": 95.0,
    "analyze_table": 120.0,
    "retry_with_backoff": 210.0,
    "cache_read_query": 40.0,
}

_ACTION_TYPES = (
    CreateIndexAction,
    AnalyzeTableAction,
    RetryWithBackoffAction,
    CacheReadQueryAction,
)


class FakeActionExecutor(ActionExecutorPort):
    """Deterministic simulated executor implementing ActionExecutorPort."""

    def __init__(self) -> None:
        self._results: dict[str, ToolExecutionResult] = {}
        self._lock = threading.RLock()

    def describe(self) -> DependencyDescriptor:
        return DependencyDescriptor(
            dependency="action_executor",
            implementation=FAKE_EXECUTOR_ADAPTER,
            mode=ProviderMode.FAKE,
            is_simulated=True,
            notes=(
                "Deterministic simulated action executor; no database, SQL or sandbox is "
                "executed. Not Member 3's real sandboxed executor."
            ),
        )

    def execute_action(
        self,
        task: TaskContext,
        action: ActionSpec,
        run_id: str,
        idempotency_key: str,
    ) -> ToolExecutionResult:
        if not isinstance(action, _ACTION_TYPES):
            raise verification_validation(
                "Action executor only accepts a typed, allow-listed ActionSpec.",
                code=ErrorCode.ACTION_REJECTED,
            )
        if action.fixture_id != task.fixture_id:
            raise verification_validation(
                "Action fixture_id does not match the task's verified fixture.",
                code=ErrorCode.ACTION_REJECTED,
            )
        if action.database_engine is not task.database_engine:
            raise verification_validation(
                "Action database_engine does not match the task's verified engine.",
                code=ErrorCode.ACTION_REJECTED,
            )
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise verification_validation(
                "execute_action requires a non-empty idempotency_key.",
                code=ErrorCode.ACTION_REJECTED,
            )
        with self._lock:
            cached = self._results.get(idempotency_key)
            if cached is not None:
                return cached
            started_at = utc_now()
            digest = hashlib.sha256(
                f"{task.task_id}|{run_id}|{action.model_dump_json()}|{idempotency_key}".encode("utf-8")
            ).hexdigest()[:12]
            scenario = str(task.task_metadata.get("fake_scenario") or "default")
            action_id = action.action_id.value
            base_metrics = {"baseline_p95_ms": 820.0}
            if scenario == "tool_failed":
                completed_at = utc_now()
                result = ToolExecutionResult(
                    result_id=f"tool_res_{digest}",
                    action_id=action.action_id,
                    run_id=run_id,
                    task_id=task.task_id,
                    fixture_id=task.fixture_id,
                    status=ToolExecutionStatus.FAILED,
                    simulated=True,
                    verifier_mode=ProviderMode.FAKE,
                    executor_version=FAKE_EXECUTOR_VERSION,
                    summary=f"Simulated {action_id} failed on fixture {task.fixture_id} (FAKE)."[:240],
                    observations=[
                        "FAKE executor simulated a tool failure; no real database operation was performed."
                    ],
                    metrics=base_metrics,
                    started_at=started_at,
                    completed_at=completed_at,
                    error_code="SIMULATED_TOOL_FAILURE",
                    error_message="Simulated executor failure requested by fake_scenario=tool_failed.",
                    idempotency_key=idempotency_key[:240],
                )
            elif scenario == "tool_timeout":
                completed_at = utc_now()
                result = ToolExecutionResult(
                    result_id=f"tool_res_{digest}",
                    action_id=action.action_id,
                    run_id=run_id,
                    task_id=task.task_id,
                    fixture_id=task.fixture_id,
                    status=ToolExecutionStatus.TIMEOUT,
                    simulated=True,
                    verifier_mode=ProviderMode.FAKE,
                    executor_version=FAKE_EXECUTOR_VERSION,
                    summary=f"Simulated {action_id} timed out on fixture {task.fixture_id} (FAKE)."[:240],
                    observations=[
                        "FAKE executor simulated a timeout; no real database operation was performed."
                    ],
                    metrics=base_metrics,
                    started_at=started_at,
                    completed_at=completed_at,
                    error_code="SIMULATED_TOOL_TIMEOUT",
                    error_message="Simulated executor timeout requested by fake_scenario=tool_timeout.",
                    idempotency_key=idempotency_key[:240],
                )
            else:
                after = _LATENCY_AFTER.get(action_id, 100.0)
                completed_at = utc_now()
                target_note = _target_note(action)
                result = ToolExecutionResult(
                    result_id=f"tool_res_{digest}",
                    action_id=action.action_id,
                    run_id=run_id,
                    task_id=task.task_id,
                    fixture_id=task.fixture_id,
                    status=ToolExecutionStatus.COMPLETED,
                    simulated=True,
                    verifier_mode=ProviderMode.FAKE,
                    executor_version=FAKE_EXECUTOR_VERSION,
                    summary=f"Simulated {action_id} on {target_note} completed (FAKE)."[:240],
                    observations=[
                        f"FAKE executor recorded simulated p95 latency change from 820.0 ms to {after} ms for {task.query_template_id}.",
                        "FAKE executor reported simulated result checksum equal to the baseline checksum.",
                    ],
                    metrics={
                        "baseline_p95_ms": 820.0,
                        "after_p95_ms": after,
                        "write_cost_ratio": 0.04,
                    },
                    started_at=started_at,
                    completed_at=completed_at,
                    error_code=None,
                    error_message=None,
                    idempotency_key=idempotency_key[:240],
                )
            self._results[idempotency_key] = result
            return result

    def cached_result(self, idempotency_key: str) -> ToolExecutionResult | None:
        with self._lock:
            return self._results.get(idempotency_key)

    def execution_count(self) -> int:
        with self._lock:
            return len(self._results)


def _target_note(action: ActionSpec) -> str:
    if isinstance(action, CreateIndexAction):
        return f"fixture {action.fixture_id} {action.table_id}({', '.join(action.column_ids)})"
    if isinstance(action, AnalyzeTableAction):
        return f"fixture {action.fixture_id} {action.table_id}"
    if isinstance(action, CacheReadQueryAction):
        return f"fixture {action.fixture_id} query {action.query_template_id}"
    return f"fixture {action.fixture_id}"


__all__ = [
    "FAKE_EXECUTOR_ADAPTER",
    "FAKE_EXECUTOR_VERSION",
    "FakeActionExecutor",
]
