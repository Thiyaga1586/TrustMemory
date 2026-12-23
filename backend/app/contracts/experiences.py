"""Private experience records extracted from agent runs."""

from __future__ import annotations

from pydantic import Field, model_validator

from .base import Identifier, ShortText, StrictModel, Timestamp, VersionedModel, utc_now
from .enums import (
    DatabaseEngine,
    TableSizeBand,
    Visibility,
    WorkloadProfile,
)
from .provenance import Provenance


class EnvironmentScope(StrictModel):
    """Environmental conditions observed during the source run."""

    database_engine: DatabaseEngine
    database_version: str = Field(pattern=r"^\d+(\.\d+){0,3}$")
    workload_profile: WorkloadProfile
    fixture_id: Identifier
    query_template_id: Identifier
    table_ids: list[Identifier] = Field(min_length=1, max_length=16)
    row_count_band: TableSizeBand
    constraints: list[ShortText] = Field(default_factory=list, max_length=10)


class ExperienceRecord(VersionedModel):
    """Private episodic record. Never shared directly; visibility is always PRIVATE."""

    experience_id: Identifier
    agent_id: Identifier
    run_id: Identifier
    task_id: Identifier
    summary: str = Field(min_length=10, max_length=1500)
    observations: list[ShortText] = Field(min_length=1, max_length=12)
    failed_attempts: list[ShortText] = Field(default_factory=list, max_length=8)
    successful_steps: list[ShortText] = Field(default_factory=list, max_length=8)
    environment_scope: EnvironmentScope
    provenance: Provenance
    visibility: Visibility = Visibility.PRIVATE
    created_at: Timestamp = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _validate_provenance_links(self) -> "ExperienceRecord":
        if self.run_id != self.provenance.source_run_id:
            raise ValueError("run_id must match provenance.source_run_id")
        if self.agent_id != self.provenance.source_agent_id:
            raise ValueError("agent_id must match provenance.source_agent_id")
        if self.task_id != self.provenance.source_task_id:
            raise ValueError("task_id must match provenance.source_task_id")
        if self.visibility is not Visibility.PRIVATE:
            raise ValueError("experience visibility must remain PRIVATE")
        return self
