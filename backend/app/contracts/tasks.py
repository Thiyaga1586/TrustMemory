"""Task context supplied to agents, verifier and action executor."""

from __future__ import annotations

from pydantic import Field, model_validator

from .base import (
    Identifier,
    MediumText,
    MetadataValue,
    StrictModel,
    Timestamp,
    VersionedModel,
    utc_now,
)
from .enums import DatabaseEngine, FaultType, TableSizeBand, WorkloadProfile

#: Only engines with concrete fixture support can be executed.
_EXECUTABLE_ENGINES = frozenset(
    {
        DatabaseEngine.POSTGRESQL,
        DatabaseEngine.MYSQL,
        DatabaseEngine.SQLITE,
        DatabaseEngine.SQLSERVER,
        DatabaseEngine.ORACLE,
    }
)


class TaskContext(VersionedModel):
    """Trusted description of the problem an agent must solve.

    ``fixture_id`` and ``database_engine``/``database_version`` are verified fixture
    metadata. Actions proposed by an agent must target the same fixture identity;
    agents cannot substitute another fixture.
    """

    task_id: Identifier
    request_id: Identifier | None = None
    description: MediumText
    fault_type: FaultType
    database_engine: DatabaseEngine
    database_version: str = Field(pattern=r"^\d+(\.\d+){0,3}$")
    workload_profile: WorkloadProfile
    fixture_id: Identifier
    query_template_id: Identifier
    table_ids: list[Identifier] = Field(min_length=1, max_length=16)
    row_count_band: TableSizeBand
    constraints: list[str] = Field(default_factory=list, max_length=10)
    operation_deadline: Timestamp | None = None
    task_metadata: dict[str, MetadataValue] = Field(default_factory=dict, max_length=16)
    environment_metadata: dict[str, MetadataValue] = Field(default_factory=dict, max_length=16)
    created_at: Timestamp = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _validate_task_context(self) -> "TaskContext":
        if len(set(self.table_ids)) != len(self.table_ids):
            raise ValueError("table_ids must be unique")
        if self.database_engine is DatabaseEngine.UNKNOWN:
            raise ValueError("task context requires a known database_engine")
        if self.database_engine not in _EXECUTABLE_ENGINES:
            raise ValueError("unsupported database_engine")
        if self.workload_profile is WorkloadProfile.UNKNOWN:
            raise ValueError("task context requires a known workload_profile")
        if self.row_count_band is TableSizeBand.UNKNOWN:
            raise ValueError("task context requires a known row_count_band")
        for field_name in ("task_metadata", "environment_metadata"):
            metadata = getattr(self, field_name)
            for key, value in metadata.items():
                if len(str(key)) > 64:
                    raise ValueError(f"{field_name} key is too long")
                if isinstance(value, str) and len(value) > 240:
                    raise ValueError(f"{field_name} value is too long")
        return self
