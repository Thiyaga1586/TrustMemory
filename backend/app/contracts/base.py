"""Shared contract primitives for TrustMemory.

All durable/external contracts inherit from :class:`StrictModel`:
- unknown properties are rejected (``extra="forbid"``)
- assignments are validated (``validate_assignment=True``)
- string whitespace is stripped
- timestamps must be timezone-aware and are normalised to UTC
- collections use ``default_factory``
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

#: Version of the shared contract package. Bump on any breaking change.
CONTRACT_PACKAGE_VERSION: str = "1.0.0"
SCHEMA_VERSION: str = "1.0.0"

#: Upper bound deliberately enforced in code, not just documentation.
AGENT_TOOL_STEP_HARD_LIMIT: int = 3


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def ensure_utc(value: datetime) -> datetime:
    """Reject naive timestamps and normalise aware ones to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware (UTC)")
    return value.astimezone(timezone.utc)


Timestamp = Annotated[datetime, AfterValidator(ensure_utc)]


class StrictModel(BaseModel):
    """Base model for every TrustMemory contract."""

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True,
        str_strip_whitespace=True,
    )


# Identifiers: short, printable, URL-safe tokens. No whitespace, no SQL, no paths.
Identifier = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:\-]*$",
    ),
]

ShortText = Annotated[
    str,
    StringConstraints(min_length=1, max_length=240),
]

MediumText = Annotated[
    str,
    StringConstraints(min_length=1, max_length=2000),
]

LongText = Annotated[
    str,
    StringConstraints(min_length=1, max_length=20000),
]

#: Small, JSON-serialisable scalar used in metadata dictionaries.
MetadataValue = str | int | float | bool

#: Recursive JSON value used for trace payloads and untrusted provider payloads.
JsonValue = Any

SENSITIVE_KEY_FRAGMENTS: tuple[str, ...] = (
    "api_key",
    "apikey",
    "authorization",
    "secret",
    "password",
    "passwd",
    "credential",
    "access_token",
    "refresh_token",
    "bearer",
    "private_key",
    "session_cookie",
)

SENSITIVE_VALUE_PATTERNS: tuple[str, ...] = (
    "sk-",
    "sk_",
    "ghp_",
    "gho_",
    "github_pat_",
    "bearer ",
    "api_key=",
    "apikey=",
    "authorization:",
    "-----begin",
)


def assert_no_secret_keys(mapping: dict[str, Any], *, where: str = "payload") -> None:
    """Raise when a mapping contains a key that looks like secret material."""
    for key in mapping:
        lowered = str(key).lower()
        if any(fragment in lowered for fragment in SENSITIVE_KEY_FRAGMENTS):
            raise ValueError(f"{where} must not contain secret-bearing key '{key}'")


def assert_no_secret_values(mapping: dict[str, Any], *, where: str = "payload") -> None:
    """Raise when a mapping contains a string value that looks like secret material."""
    for key, value in mapping.items():
        _check_value(key, value, where)


def _check_value(key: str, value: Any, where: str) -> None:
    if isinstance(value, str):
        lowered = value.lower()
        if any(pattern in lowered for pattern in SENSITIVE_VALUE_PATTERNS):
            raise ValueError(f"{where}.{key} must not contain secret-like values")
    elif isinstance(value, dict):
        assert_no_secret_keys(value, where=f"{where}.{key}")
        for child_key, child_value in value.items():
            _check_value(child_key, child_value, f"{where}.{key}")
    elif isinstance(value, (list, tuple)):
        for item in value:
            _check_value(key, item, where)


class VersionedModel(StrictModel):
    """Base for durable external contracts carrying a schema version."""

    schema_version: Literal["1.0.0"] = SCHEMA_VERSION
