"""Structured, ordered execution trace events."""

from __future__ import annotations

from typing import Any

from pydantic import Field, field_validator

from .base import (
    Identifier,
    JsonValue,
    StrictModel,
    Timestamp,
    assert_no_secret_keys,
    assert_no_secret_values,
    utc_now,
)
from .enums import AgentStage, TraceEventType

_MAX_PAYLOAD_KEYS = 24
_MAX_STRING_LENGTH = 1500


def _sanitize_json(value: Any, *, depth: int = 0) -> Any:
    if depth > 4:
        raise ValueError("trace payload nesting is too deep")
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > _MAX_STRING_LENGTH:
            raise ValueError("trace payload string value is too long")
        return value
    if isinstance(value, (list, tuple)):
        if len(value) > 32:
            raise ValueError("trace payload list is too long")
        return [_sanitize_json(item, depth=depth + 1) for item in value]
    if isinstance(value, dict):
        if len(value) > _MAX_PAYLOAD_KEYS:
            raise ValueError("nested trace payload has too many keys")
        assert_no_secret_keys(value, where="trace.payload")
        return {str(k): _sanitize_json(v, depth=depth + 1) for k, v in value.items()}
    raise ValueError("trace payload must be JSON serializable")


class TraceEvent(StrictModel):
    """One meaningful operation in an agent run or orchestration pipeline."""

    event_id: Identifier
    run_id: Identifier
    agent_id: Identifier
    task_id: Identifier
    stage: AgentStage
    event_type: TraceEventType
    timestamp: Timestamp = Field(default_factory=utc_now)
    payload: dict[str, JsonValue] = Field(default_factory=dict, max_length=_MAX_PAYLOAD_KEYS)
    sequence_number: int = Field(ge=1)
    correlation_id: Identifier

    @field_validator("payload", mode="after")
    @classmethod
    def _validate_payload(cls, value: dict[str, Any]) -> dict[str, Any]:
        assert_no_secret_keys(value, where="trace.payload")
        assert_no_secret_values(value, where="trace.payload")
        cleaned = {str(k): _sanitize_json(v) for k, v in value.items()}
        if len(cleaned) > _MAX_PAYLOAD_KEYS:
            raise ValueError("trace payload has too many keys")
        return cleaned
