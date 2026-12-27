"""Structured provenance linking source execution, experience and lesson."""

from __future__ import annotations

from pydantic import Field

from .base import Identifier, MediumText, StrictModel, Timestamp, VersionedModel, utc_now
from .enums import SourceType


class Provenance(VersionedModel):
    """Lineage of a lesson or experience.

    Provenance is a *pointer to evidence*, not evidence itself. An LLM statement that
    an operation succeeded is never independent verification.
    """

    source_agent_id: Identifier
    source_run_id: Identifier
    source_task_id: Identifier
    source_type: SourceType
    source_reference: MediumText
    created_at: Timestamp = Field(default_factory=utc_now)
    prompt_version: Identifier
    provider: Identifier
    model_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{0,127}$")
    execution_trace_reference: Identifier
