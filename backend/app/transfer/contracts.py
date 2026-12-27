"""Strict Pydantic v2 models for Evidence-Bounded Collective Intelligence."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import Field

from backend.app.contracts.base import StrictModel, utc_now


class TransferDecision(str, Enum):
    """Deterministic three-way outcome of the Counterfactual Transfer Gate."""

    DIRECT_TRANSFER = "DIRECT_TRANSFER"
    PROBE_REQUIRED = "PROBE_REQUIRED"
    ABSTAIN = "ABSTAIN"


class LineageEdgeType(str, Enum):
    DERIVED_FROM = "DERIVED_FROM"
    DELIVERED_TO = "DELIVERED_TO"
    DECIDED_WITH = "DECIDED_WITH"
    EVIDENCE_FOR = "EVIDENCE_FOR"


class ContractScope(StrictModel):
    """Experimentally validated scope. Missing/unmeasured fields stay ``'unknown'``."""

    engine: str = "unknown"
    engine_version: str = "unknown"
    fixture_id: str = "unknown"
    fixture_checksum: str = "unknown"
    fixture_profile: str = "unknown"
    table: str = "unknown"
    query_shape: str = "unknown"
    workload_type: str = "unknown"
    read_write_profile: str = "unknown"
    table_size_band: str = "unknown"
    schema_fingerprint: str = "unknown"


class ContractEvidenceSummary(StrictModel):
    """Separates correctness evidence from performance/write-overhead evidence."""

    baseline_observations: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    candidate_observations: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    repetitions: int = Field(default=0, ge=0)
    measurement_method: str = "unknown"
    correctness_verified: bool = False
    performance_conclusive: bool = False
    performance_improved: bool = False
    plan_changed: bool | None = None
    stats_changed: bool | None = None
    max_write_overhead_ratio: float | None = None


class ApplicabilityContract(StrictModel):
    """Machine-readable validity envelope attached to a verified lesson version."""

    schema_version: Literal["1"] = "1"
    lesson_id: str = Field(min_length=1, max_length=128)
    lesson_version: int = Field(ge=1)
    action_type: str = Field(min_length=1, max_length=64)
    validated_scope: ContractScope
    preconditions: list[str] = Field(default_factory=list, max_length=20)
    contraindications: list[str] = Field(default_factory=list, max_length=20)
    supported_claims: list[str] = Field(default_factory=list, max_length=20)
    unsupported_claims: list[str] = Field(default_factory=list, max_length=20)
    evidence: ContractEvidenceSummary
    verification_report_id: str = Field(min_length=1, max_length=128)
    verifier_version: str = Field(min_length=1, max_length=64)
    is_simulated: bool = False
    source_agent_id: str = "unknown"
    source_lineage_root: str = "unknown"
    created_at: datetime = Field(default_factory=utc_now)


class CounterfactualProbeResult(StrictModel):
    """Result of one isolated disposable-SQLite counterfactual probe."""

    probe_id: str = Field(min_length=1, max_length=128)
    lesson_id: str = Field(min_length=1, max_length=128)
    lesson_version: int = Field(ge=1)
    task_fixture_id: str = Field(min_length=1, max_length=128)
    receiving_task_fingerprint: str = "unknown"
    receiving_workload: str = "unknown"
    receiving_engine_version: str = "unknown"
    action_type: str = Field(min_length=1, max_length=64)
    baseline_median_ms: float | None = None
    candidate_median_ms: float | None = None
    speedup: float | None = None
    write_overhead_ratio: float | None = None
    write_overhead_budget: float | None = None
    correct: bool = False
    plan_changed: bool | None = None
    stats_changed: bool | None = None
    performance_conclusive: bool = False
    improved: bool = False
    status: str = "FAILED"
    decision_after_probe: TransferDecision = TransferDecision.ABSTAIN
    rationale: str = ""
    evidence_payload: dict[str, Any] = Field(default_factory=dict)
    executed_at: datetime = Field(default_factory=utc_now)


class TransferDecisionTrace(StrictModel):
    """Explainable audit trace produced for every transfer gate evaluation."""

    trace_id: str = Field(min_length=1, max_length=128)
    lesson_id: str = Field(min_length=1, max_length=128)
    lesson_version: int = Field(ge=1)
    receiving_agent_id: str = Field(min_length=1, max_length=128)
    receiving_task_id: str = Field(min_length=1, max_length=128)
    receiving_task_fingerprint: str = Field(min_length=1, max_length=128)
    matched_preconditions: list[str] = Field(default_factory=list)
    mismatched_preconditions: list[str] = Field(default_factory=list)
    unknown_preconditions: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    initial_decision: TransferDecision
    final_decision: TransferDecision
    rationale: str
    probe_id: str | None = None
    probe_outcome: str | None = None
    decided_at: datetime = Field(default_factory=utc_now)


class LineageEdge(StrictModel):
    """Real provenance edge linking source lessons, derivations, holders, or decisions."""

    edge_id: str
    edge_type: LineageEdgeType
    source_id: str
    source_version: int | None = None
    target_id: str
    target_version: int | None = None
    reason: str = ""
    created_at: datetime = Field(default_factory=utc_now)


class RecoveryClosureReport(StrictModel):
    """Quantified closure across stored state, agent holders, and dependent decisions."""

    revocation_id: str
    source_lesson_id: str
    source_version: int
    reason: str
    withdrawn_lessons: list[dict[str, Any]] = Field(default_factory=list)
    memory_transitions: list[dict[str, Any]] = Field(default_factory=list)
    affected_holders: list[dict[str, Any]] = Field(default_factory=list)
    affected_decisions: list[dict[str, Any]] = Field(default_factory=list)
    unresolved_external_effects: list[dict[str, Any]] = Field(default_factory=list)
    state_closure: float = Field(ge=0.0, le=1.0)
    holder_closure: float = Field(ge=0.0, le=1.0)
    decision_closure: float = Field(ge=0.0, le=1.0)
    recovery_state: Literal["COMPLETE", "PENDING_MEMORY_SYNC", "SIDECAR_ONLY"] = "COMPLETE"
    idempotent_replay: bool = False
    audit_event_ids: list[str] = Field(default_factory=list)
    executed_at: datetime = Field(default_factory=utc_now)


class IndependenceAssessment(StrictModel):
    """Lineage-aware independence evaluation preventing echo amplification."""

    claim_key: str
    total_reports: int = Field(ge=0)
    unique_source_lineages: int = Field(ge=0)
    unique_agents: int = Field(ge=0)
    independent_sandbox_runs: int = Field(ge=0)
    copied_or_echo_reports: int = Field(ge=0)
    llm_only_opinions: int = Field(ge=0)
    is_independently_corroborated: bool
    lineage_roots: list[str] = Field(default_factory=list)
    rationale: str


__all__ = [
    "ApplicabilityContract",
    "ContractEvidenceSummary",
    "ContractScope",
    "CounterfactualProbeResult",
    "IndependenceAssessment",
    "LineageEdge",
    "LineageEdgeType",
    "RecoveryClosureReport",
    "TransferDecision",
    "TransferDecisionTrace",
]
