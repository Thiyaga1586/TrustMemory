"""Strict parsing of provider output into typed response models."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from backend.app.contracts.base import StrictModel
from backend.app.contracts.enums import StructuredOutputSchema
from backend.app.providers.base import redact_diagnostic
from backend.app.providers.response_models import RESPONSE_MODEL_BY_SCHEMA


@dataclass(frozen=True)
class ParsedOutput:
    model: StrictModel | None
    errors: list[str] = field(default_factory=list)
    diagnostic_reference: str | None = None


def summarize_validation_error(exc: ValidationError) -> list[str]:
    """Return safe, bounded error strings without echoing input values."""
    summary: list[str] = []
    for error in exc.errors()[:8]:
        location = ".".join(str(part) for part in error.get("loc", ())) or "$"
        message = str(error.get("msg", "invalid value"))
        summary.append(f"{location}: {message}"[:220])
    return summary or ["schema validation failed"]


def parse_structured_output(
    schema: StructuredOutputSchema,
    *,
    output: dict[str, Any] | None,
    parse_error: str | None,
    diagnostic_reference: str | None,
) -> ParsedOutput:
    """Validate ``output`` against the response model registered for ``schema``."""
    safe_diag = redact_diagnostic(diagnostic_reference)
    if output is None:
        return ParsedOutput(
            model=None,
            errors=[(parse_error or "provider returned no structured output")[:300]],
            diagnostic_reference=safe_diag,
        )
    response_model = RESPONSE_MODEL_BY_SCHEMA.get(schema)
    if response_model is None:
        return ParsedOutput(model=None, errors=[f"no response model registered for schema {schema.value}"])
    try:
        parsed = response_model.model_validate(output)
    except ValidationError as exc:
        diag = safe_diag or redact_diagnostic(json.dumps(output, default=str, ensure_ascii=True), limit=600)
        return ParsedOutput(model=None, errors=summarize_validation_error(exc), diagnostic_reference=diag)
    return ParsedOutput(model=parsed, errors=[], diagnostic_reference=None)


__all__ = ["ParsedOutput", "parse_structured_output", "summarize_validation_error"]
