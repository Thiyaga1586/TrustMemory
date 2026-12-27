"""Shared provider helpers: safe JSON-object extraction and diagnostic redaction."""

from __future__ import annotations

import json
import re
from typing import Any

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]+"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)(api[_-]?key|authorization|token|secret|password)\s*[:=]\s*[^\s,;\"']+"), r"\1=[REDACTED]"),
    (re.compile(r"\b(sk|pk|rk|ghp|gho|ghs|ghu|github_pat|xoxb|xoxp)[_-][A-Za-z0-9_\-]{6,}"), "[REDACTED]"),
    (re.compile(r"(?i)-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"), "[REDACTED]"),
)


def redact_diagnostic(text: str | None, *, limit: int = 600) -> str | None:
    """Redact secret-like substrings and bound the length of an untrusted excerpt."""
    if not text:
        return None
    cleaned = text
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 15] + " ...[truncated]"
    return cleaned


def parse_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON *object* from model text. Raises ValueError otherwise.

    Only whole-object parsing is supported: code fences and surrounding prose are
    stripped, but no field-level regex extraction is performed.
    """
    if not isinstance(text, str):
        raise ValueError("model content is not a string")
    stripped = text.strip()
    if not stripped:
        raise ValueError("model content was empty")
    if stripped.startswith("```"):
        # Drop the first fence line and the trailing fence if present.
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError("model content did not contain a JSON object") from None
        try:
            parsed = json.loads(stripped[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ValueError("model content was not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("model output must be a JSON object")
    return parsed


def compact_payload_for_provider(payload: dict[str, Any], *, max_chars: int = 22_000) -> dict[str, Any]:
    """Return payload unchanged when serialisable within the request budget.

    The runtime is responsible for building a bounded payload already; this helper
    is a final safety check that refuses to send oversized data.
    """
    serialized = json.dumps(payload, default=str)
    if len(serialized) > max_chars:
        raise ValueError("provider payload exceeds the configured size budget")
    return payload
