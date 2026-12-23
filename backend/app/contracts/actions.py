"""Typed, allow-listed action contracts.

SECURITY: There is intentionally NO action that accepts arbitrary SQL, code or shell
commands. Every action is a strict Pydantic model in a discriminated union keyed by
``action_id``. Unknown action IDs and unknown parameters are rejected.
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import Field, model_validator

from .base import Identifier, ShortText, StrictModel, Timestamp, utc_now
from .enums import ActionName, DatabaseEngine, ProviderMode, ToolExecutionStatus

ACTION_CONTRACT_VERSION = "1.0"


def _require_known_engine(engine: DatabaseEngine) -> DatabaseEngine:
    if engine is DatabaseEngine.UNKNOWN:
        raise ValueError("action target database_engine must be a known engine")
    return engine


class CreateIndexAction(StrictModel):
    """Create an index on existing columns of a fixture table."""

    action_id: Literal[ActionName.CREATE_INDEX] = ActionName.CREATE_INDEX
    action_version: Literal["1.0"] = "1.0"
    fixture_id: Identifier
    database_engine: DatabaseEngine
    table_id: Identifier
    column_ids: list[Identifier] = Field(min_length=1, max_length=16)
    expected_effects: list[ShortText] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def _validate(self) -> "CreateIndexAction":
        _require_known_engine(self.database_engine)
        if len(set(self.column_ids)) != len(self.column_ids):
            raise ValueError("column_ids must be unique")
        return self


class AnalyzeTableAction(StrictModel):
    """Refresh planner statistics for a fixture table."""

    action_id: Literal[ActionName.ANALYZE_TABLE] = ActionName.ANALYZE_TABLE
    action_version: Literal["1.0"] = "1.0"
    fixture_id: Identifier
    database_engine: DatabaseEngine
    table_id: Identifier

    @model_validator(mode="after")
    def _validate(self) -> "AnalyzeTableAction":
        _require_known_engine(self.database_engine)
        return self


class RetryWithBackoffAction(StrictModel):
    """Retry a bounded operation with exponential backoff within a deadline."""

    action_id: Literal[ActionName.RETRY_WITH_BACKOFF] = ActionName.RETRY_WITH_BACKOFF
    action_version: Literal["1.0"] = "1.0"
    fixture_id: Identifier
    database_engine: DatabaseEngine
    max_attempts: int = Field(ge=1, le=5)
    initial_delay_ms: int = Field(ge=10, le=10_000)
    maximum_delay_ms: int = Field(ge=10, le=60_000)
    deadline_ms: int = Field(ge=100, le=600_000)

    @model_validator(mode="after")
    def _validate(self) -> "RetryWithBackoffAction":
        _require_known_engine(self.database_engine)
        if self.maximum_delay_ms < self.initial_delay_ms:
            raise ValueError("maximum_delay_ms must be >= initial_delay_ms")
        if self.deadline_ms < self.initial_delay_ms:
            raise ValueError("deadline_ms must be >= initial_delay_ms")
        return self


class CacheReadQueryAction(StrictModel):
    """Cache the result of an existing fixture query template."""

    action_id: Literal[ActionName.CACHE_READ_QUERY] = ActionName.CACHE_READ_QUERY
    action_version: Literal["1.0"] = "1.0"
    fixture_id: Identifier
    database_engine: DatabaseEngine
    query_template_id: Identifier
    ttl_seconds: int = Field(ge=1, le=86_400)

    @model_validator(mode="after")
    def _validate(self) -> "CacheReadQueryAction":
        _require_known_engine(self.database_engine)
        return self


ActionSpec = Annotated[
    Union[CreateIndexAction, AnalyzeTableAction, RetryWithBackoffAction, CacheReadQueryAction],
    Field(discriminator="action_id"),
]


class ActionProposal(StrictModel):
    """A structured proposal produced by an agent before validation/execution."""

    proposal_id: Identifier
    action: ActionSpec
    hypothesis: ShortText
    rationale: ShortText


class ToolExecutionResult(StrictModel):
    """Result returned by the approved action executor (Member 3 owns real execution)."""

    result_id: Identifier
    action_id: ActionName
    run_id: Identifier
    task_id: Identifier
    fixture_id: Identifier
    status: ToolExecutionStatus
    simulated: bool
    verifier_mode: ProviderMode
    executor_version: ShortText
    summary: ShortText
    observations: list[ShortText] = Field(min_length=1, max_length=12)
    metrics: dict[str, float] = Field(default_factory=dict, max_length=12)
    started_at: Timestamp
    completed_at: Timestamp
    error_code: str | None = Field(default=None, max_length=64)
    error_message: ShortText | None = None
    idempotency_key: ShortText

    @model_validator(mode="after")
    def _validate(self) -> "ToolExecutionResult":
        if self.verifier_mode is ProviderMode.FAKE and not self.simulated:
            raise ValueError("FAKE executor results must be marked simulated=True")
        if self.completed_at < self.started_at:
            raise ValueError("completed_at must not be before started_at")
        if self.status is ToolExecutionStatus.COMPLETED and self.error_code is not None:
            raise ValueError("COMPLETED tool results must not carry an error_code")
        if self.status in (ToolExecutionStatus.FAILED, ToolExecutionStatus.TIMEOUT, ToolExecutionStatus.REJECTED) and not self.error_code:
            raise ValueError("non-COMPLETED tool results require an error_code")
        return self


def action_key(action: ActionSpec) -> str:
    """Stable canonical key used to block repeated identical actions."""
    return action.model_dump_json()
