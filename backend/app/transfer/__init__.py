"""Evidence-Bounded Collective Intelligence package.

Implements:
- Verified Applicability Contracts (explicit experimental validity boundaries)
- Counterfactual Transfer Gate (DIRECT_TRANSFER / PROBE_REQUIRED / ABSTAIN)
- Two-stage gate-aware candidate discovery & starter-pack authorization
- Lineage-Complete Recovery (state, holder, and decision closure)
- Independence-Aware Evidence (lineage-deduplicated corroboration)
"""

from .applicability import build_applicability_contract, evaluate_applicability, task_fingerprint
from .candidates import (
    GateEvaluationRecord,
    StarterPackAuthorization,
    authorize_starter_pack,
    discover_gate_candidates,
    ensure_applicability_contract,
)
from .contracts import (
    ApplicabilityContract,
    ContractEvidenceSummary,
    ContractScope,
    CounterfactualProbeResult,
    IndependenceAssessment,
    LineageEdge,
    LineageEdgeType,
    RecoveryClosureReport,
    TransferDecision,
    TransferDecisionTrace,
)
from .gate import CounterfactualTransferGate
from .independence import assess_evidence_independence
from .lineage import LineageStore

__all__ = [
    "ApplicabilityContract",
    "ContractEvidenceSummary",
    "ContractScope",
    "CounterfactualProbeResult",
    "CounterfactualTransferGate",
    "GateEvaluationRecord",
    "IndependenceAssessment",
    "LineageEdge",
    "LineageEdgeType",
    "LineageStore",
    "RecoveryClosureReport",
    "StarterPackAuthorization",
    "TransferDecision",
    "TransferDecisionTrace",
    "assess_evidence_independence",
    "authorize_starter_pack",
    "build_applicability_contract",
    "discover_gate_candidates",
    "ensure_applicability_contract",
    "evaluate_applicability",
    "task_fingerprint",
]
