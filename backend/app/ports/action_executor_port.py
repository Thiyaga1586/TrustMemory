"""Member 3 dependency boundary: allow-listed action execution."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from backend.app.contracts.actions import ActionSpec, ToolExecutionResult
from backend.app.contracts.tasks import TaskContext
from .base import DependencyDescriptor


@runtime_checkable
class ActionExecutorPort(Protocol):
    """Executes only typed, validated, allow-listed actions on a verified fixture.

    There is no method accepting SQL, code or shell text. Real sandbox isolation and
    action handlers are owned by Member 3. Implementations must be idempotent per
    ``idempotency_key`` so a provider retry never executes an action twice.
    """

    def execute_action(
        self,
        task: TaskContext,
        action: ActionSpec,
        run_id: str,
        idempotency_key: str,
    ) -> ToolExecutionResult:
        """Execute ``action`` against the fixture identified by ``task``.

        Must reject actions targeting a different fixture/engine than ``task`` and
        must label simulated results with ``simulated=True`` and ``verifier_mode=FAKE``.
        """
        ...

    def describe(self) -> DependencyDescriptor:
        """Return an honest label (FAKE or LIVE) for this executor."""
        ...


__all__ = ["ActionExecutorPort"]
