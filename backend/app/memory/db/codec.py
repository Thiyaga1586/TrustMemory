"""Canonical encodings used when persisting shared contract objects.

- Timestamps: UTC ISO-8601 with microseconds and a ``Z`` suffix, so lexical order
  equals chronological order (the schema relies on this for ``updated_at >= created_at``).
- JSON: deterministic (sorted keys, compact separators) so content hashes are stable.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel

from backend.app.contracts.base import ensure_utc

_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def to_db_timestamp(value: datetime) -> str:
    """Encode an aware datetime as canonical UTC text. Naive datetimes are rejected."""
    return ensure_utc(value).strftime(_TIMESTAMP_FORMAT)


def from_db_timestamp(value: str) -> datetime:
    return datetime.strptime(value, _TIMESTAMP_FORMAT).replace(tzinfo=timezone.utc)


def to_json(value: Any) -> str:
    """Deterministic JSON text. Pydantic models are dumped in JSON mode first."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_hash(value: Any) -> str:
    """SHA-256 hex digest of the canonical JSON encoding of ``value``."""
    return hashlib.sha256(to_json(value).encode("utf-8")).hexdigest()


__all__ = ["content_hash", "from_db_timestamp", "to_db_timestamp", "to_json"]
