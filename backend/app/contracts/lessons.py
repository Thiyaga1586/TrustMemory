"""Lesson claims, scope, untrusted drafts and memory-owned lesson records."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .actions import ActionSpec
from .base import (
    Identifier,
    MediumText,
    ShortText,
    StrictModel,
    Timestamp,
    VersionedModel,
    utc_now,
)
from .enums import (
    ClaimCriticality,
    ClaimType,
    DatabaseEngine,
    EvidenceType,
    FaultType,
    LessonLifecycleStatus,
    ScopeMatchLevel,
    TableSizeBand,
    WorkloadProfile,
)
from .provenance import Provenance

VERSION_PATTERN = r"^\d+(\.\d+){0,3}$"


def parse_version(value: str) -> tuple[int, ...]:
    """Parse a dotted version into a comparable tuple (numeric components only)."""
    parts = [int(part) for part in value.split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


class LessonClaim(StrictModel):
    """One atomic, testable claim. A lesson must have at least one."""

    claim_id: Identifier
    statement: str = Field(min_length=10, max_length=500)
    claim_type: ClaimType
    criticality: ClaimCriticality
    expected_observation: str = Field(min_length=3, max_length=500)
    required_fixture_conditions: list[ShortText] = Field(default_factory=list, max_length=8)
    required_evidence_types: list[EvidenceType] = Field(min_length=1, max_length=6)

    @field_validator("required_evidence_types")
    @classmethod
    def _unique_evidence(cls, value: list[EvidenceType]) -> list[EvidenceType]:
        if len(set(value)) != len(value):
            raise ValueError("required_evidence_types must be unique")
        return value


class LessonScope(StrictModel):
    """Explicit conditions under which a lesson is claimed to apply."""

    database_engine: DatabaseEngine
    minimum_database_version: str | None = Field(default=None, pattern=VERSION_PATTERN)
    maximum_database_version: str | None = Field(default=None, pattern=VERSION_PATTERN)
    fault_type: FaultType
    workload_profile: WorkloadProfile
    query_pattern: str = Field(min_length=3, max_length=240)
    table_size_band: TableSizeBand
    required_conditions: list[ShortText] = Field(default_factory=list, max_length=10)
    avoid_conditions: list[ShortText] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _validate_scope(self) -> "LessonScope":
        if self.database_engine is DatabaseEngine.UNKNOWN:
            raise ValueError("lesson scope requires a known database_engine")
        if self.workload_profile is WorkloadProfile.UNKNOWN:
            raise ValueError("lesson scope requires an explicit workload_profile")
        if self.table_size_band is TableSizeBand.UNKNOWN:
            raise ValueError("lesson scope requires an explicit table_size_band")
        if self.minimum_database_version and self.maximum_database_version:
            if parse_version(self.minimum_database_version) > parse_version(self.maximum_database_version):
                raise ValueError("minimum_database_version must be <= maximum_database_version")
        return self


class ReferenceEvidence(StrictModel):
    """Pointer to curated reference material (e.g. a runbook section). Never executable."""

    evidence_id: Identifier
    evidence_type: EvidenceType
    reference: MediumText
    description: str = Field(min_length=3, max_length=500)


class LessonDraft(VersionedModel):
    """UNTRUSTED lesson contributed by an agent or external source.

    CRITICAL: this model deliberately has no lifecycle status, no verifier verdict,
    no verifier confidence, no trust score and no promotion fields. Admission and
    lifecycle authority belong exclusively to collective memory (Member 2).
    """

    title: str = Field(min_length=5, max_length=160)
    description: str = Field(min_length=10, max_length=2000)
    fault_type: FaultType
    scope: LessonScope
    preconditions: list[ShortText] = Field(default_factory=list, max_length=10)
    avoid_when: list[ShortText] = Field(default_factory=list, max_length=10)
    action: ActionSpec
    expected_effects: list[ShortText] = Field(min_length=1, max_length=10)
    claims: list[LessonClaim] = Field(min_length=1, max_length=12)
    provenance: Provenance
    reference_evidence: list[ReferenceEvidence] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _validate_draft(self) -> "LessonDraft":
        if self.fault_type is not self.scope.fault_type:
            raise ValueError("fault_type must match scope.fault_type")
        claim_ids = [claim.claim_id for claim in self.claims]
        if len(set(claim_ids)) != len(claim_ids):
            raise ValueError("claim_id values must be unique within a lesson")
        evidence_ids = [item.evidence_id for item in self.reference_evidence]
        if len(set(evidence_ids)) != len(evidence_ids):
            raise ValueError("reference_evidence evidence_id values must be unique")
        return self


class LessonReference(StrictModel):
    """Compact reference to a lesson stored in collective memory."""

    lesson_id: Identifier
    version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=160)
    lifecycle_status: LessonLifecycleStatus
    scope_match: ScopeMatchLevel = ScopeMatchLevel.UNKNOWN
    verification_id: Identifier | None = None


class LessonRecord(VersionedModel):
    """Authoritative record owned by Member 2's collective memory.

    ``lifecycle_status`` is assigned only by the memory service. Member 1 treats
    this object as read-only output of a MemoryPort call.
    """

    lesson_id: Identifier
    version: int = Field(ge=1)
    lifecycle_status: LessonLifecycleStatus
    draft: LessonDraft
    created_at: Timestamp
    updated_at: Timestamp
    verification_id: Identifier | None = None
    verification_policy_version: str | None = Field(default=None, max_length=64)
    idempotency_key: str | None = Field(default=None, max_length=128)
    authority: Literal["MEMBER_2_MEMORY_SERVICE"] = "MEMBER_2_MEMORY_SERVICE"

    @model_validator(mode="after")
    def _validate_record(self) -> "LessonRecord":
        if self.updated_at < self.created_at:
            raise ValueError("updated_at must not be before created_at")
        return self
