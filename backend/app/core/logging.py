"""Structured JSON logging with correlation context. Never logs secrets."""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

CORRELATION_ID: ContextVar[str | None] = ContextVar("trustmemory_correlation_id", default=None)
RUN_CONTEXT: ContextVar[dict[str, str] | None] = ContextVar("trustmemory_run_context", default=None)

_SAFE_FIELDS = ("request_id", "correlation_id", "run_id", "agent_id", "task_id", "mode", "stage")
_FORBIDDEN_LOG_KEY_FRAGMENTS = ("key", "secret", "authorization", "password", "token", "credential")


class JsonFormatter(logging.Formatter):
    """Formats every record as a single JSON object."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        correlation = getattr(record, "correlation_id", None) or CORRELATION_ID.get()
        if correlation:
            payload["correlation_id"] = correlation
        run_ctx = RUN_CONTEXT.get() or {}
        for field_name in ("run_id", "agent_id", "task_id", "mode", "stage"):
            value = getattr(record, field_name, None) or run_ctx.get(field_name)
            if value:
                payload[field_name] = value
        request_id = getattr(record, "request_id", None)
        if request_id:
            payload["request_id"] = request_id
        extras = getattr(record, "extra_fields", None)
        if isinstance(extras, dict):
            for key, value in extras.items():
                lowered = key.lower()
                if any(fragment in lowered for fragment in _FORBIDDEN_LOG_KEY_FRAGMENTS):
                    continue
                payload[key] = value
        if record.exc_info:
            payload["exception_type"] = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
        return json.dumps(payload, default=str, ensure_ascii=True)


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger("trustmemory")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root.propagate = False
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]


def get_logger(name: str) -> logging.Logger:
    if not name.startswith("trustmemory"):
        name = f"trustmemory.{name}"
    return logging.getLogger(name)
