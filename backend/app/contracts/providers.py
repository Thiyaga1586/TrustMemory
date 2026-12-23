"""Provider request/response contracts shared by all agent profiles."""

from __future__ import annotations

from typing import Any

from pydantic import Field, model_validator

from .base import (
    Identifier,
    JsonValue,
    MediumText,
    ShortText,
    StrictModel,
    Timestamp,
    assert_no_secret_keys,
    assert_no_secret_values,
    utc_now,
)
from .enums import ProviderMode, ProviderPurpose, StructuredOutputSchema

_MAX_PAYLOAD_BYTES = 30_000


def _check_json(value: Any, *, depth: int, where: str) -> None:
    if depth > 6:
        raise ValueError(f"{where} nesting is too deep")
    if value is None or isinstance(value, (bool, int, float)):
        return
    if isinstance(value, str):
        return
    if isinstance(value, (list, tuple)):
        if len(value) > 64:
            raise ValueError(f"{where} list is too long")
        for item in value:
            _check_json(item, depth=depth + 1, where=where)
        return
    if isinstance(value, dict):
        if len(value) > 60:
            raise ValueError(f"{where} object has too many keys")
        assert_no_secret_keys(value, where=where)
        for key, item in value.items():
            _check_json(item, depth=depth + 1, where=f"{where}.{key}")
        return
    raise ValueError(f"{where} must be JSON serializable")


class ProviderRequest(StrictModel):
    """Provider-independent structured generation request.

    ``system_prompt`` is built only by trusted runtime code. ``user_payload`` carries
    task context, retrieved lessons, tool results and untrusted text strictly as data.
    """

    request_id: Identifier
    agent_id: Identifier
    purpose: ProviderPurpose
    provider_profile: str = Field(pattern=r"^[a-z][a-z0-9_\-]{1,31}$")
    expected_schema: StructuredOutputSchema
    system_prompt: str = Field(min_length=20, max_length=12000)
    user_payload: dict[str, JsonValue] = Field(default_factory=dict, max_length=60)
    temperature: float = Field(default=0.0, ge=0.0, le=1.0)
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=120.0)
    max_retries: int = Field(default=2, ge=0, le=4)
    idempotency_key: str = Field(min_length=1, max_length=160)

    @model_validator(mode="after")
    def _validate_payload(self) -> "ProviderRequest":
        assert_no_secret_keys(self.user_payload, where="provider.user_payload")
        _check_json(self.user_payload, depth=0, where="provider.user_payload")
        try:
            serialized = self.model_dump_json()
        except (TypeError, ValueError) as exc:  # pragma: no cover - defensive
            raise ValueError("provider request must be JSON serializable") from exc
        if len(serialized.encode("utf-8")) > _MAX_PAYLOAD_BYTES:
            raise ValueError("provider request is too large")
        return self


class ProviderUsage(StrictModel):
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)


class ProviderResponse(StrictModel):
    """Provider-independent structured generation response.

    When the provider could not obtain a JSON object from the model, ``output`` is
    ``None``, ``parse_error`` is set and ``diagnostic_reference`` holds a size-limited,
    secret-redacted excerpt for diagnostics (never an authoritative instruction).
    """

    request_id: Identifier
    provider_mode: ProviderMode
    provider: ShortText
    model_id: ShortText
    adapter: ShortText
    expected_schema: StructuredOutputSchema
    output: dict[str, JsonValue] | None = None
    parse_error: str | None = Field(default=None, max_length=500)
    diagnostic_reference: str | None = Field(default=None, max_length=1200)
    latency_ms: float = Field(default=0.0, ge=0.0)
    attempts: int = Field(default=1, ge=1, le=5)
    usage: ProviderUsage | None = None
    created_at: Timestamp = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _validate(self) -> "ProviderResponse":
        if self.output is None and not self.parse_error:
            raise ValueError("ProviderResponse requires either output or parse_error")
        if self.output is not None and self.parse_error is not None:
            raise ValueError("ProviderResponse cannot have both output and parse_error")
        if self.output is not None:
            _check_json(self.output, depth=0, where="provider.output")
        if self.diagnostic_reference:
            # Diagnostic excerpts are untrusted text and must never carry secrets.
            assert_no_secret_values({"diagnostic_reference": self.diagnostic_reference}, where="provider")
        return self


__all__ = ["ProviderRequest", "ProviderResponse", "ProviderUsage", "MediumText"]
