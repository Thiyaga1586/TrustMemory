"""Evidence-Bounded Collective Intelligence package.

Implements:
- Verified Applicability Contracts (explicit experimental validity boundaries)
- Counterfactual Transfer Gate (DIRECT_TRANSFER / PROBE_REQUIRED / ABSTAIN)
- Lineage-Complete Recovery (state, holder, and decision closure)
- Independence-Aware Evidence (lineage-deduplicated corroboration)
"""

from .applicability import build_applicability_contract, evaluate_applicability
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
    "IndependenceAssessment",
    "LineageEdge",
    "LineageEdgeType",
    "LineageStore",
    "RecoveryClosureReport",
    "TransferDecision",
    "TransferDecisionTrace",
    "assess_evidence_independence",
    "build_applicability_contract",
    "evaluate_applicability",
]
