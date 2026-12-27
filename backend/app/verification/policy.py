"""Versioned admission recommendation from measured claim results."""

from backend.app.contracts.enums import ClaimCriticality, ClaimVerdict, LifecycleRecommendation
from backend.app.contracts.lessons import LessonDraft
from backend.app.contracts.verification import ClaimAssessment, VerdictRecommendation

POLICY_VERSION = "verification-policy-2026.1"


def recommend(
    draft: LessonDraft,
    assessments: list[ClaimAssessment],
    coverage: bool,
    unsafe: bool = False,
    *,
    objective_met: bool = False,
) -> VerdictRecommendation:
    verdicts = {assessment.claim_id: assessment.verdict for assessment in assessments}
    required = [
        verdicts[claim.claim_id]
        for claim in draft.claims
        if claim.criticality in (ClaimCriticality.CRITICAL, ClaimCriticality.IMPORTANT)
    ]
    if unsafe or ClaimVerdict.CONTRADICTED in required:
        status = LifecycleRecommendation.QUARANTINED
        rationale = "A material claim or safety requirement failed its controlled verification."
    elif not required or any(v != ClaimVerdict.SUPPORTED for v in required):
        status = LifecycleRecommendation.NEEDS_REVIEW
        rationale = "Required claim evidence is absent, ambiguous or inconclusive."
    elif not objective_met:
        status = LifecycleRecommendation.NEEDS_REVIEW
        rationale = "The actual registered remediation objective and correctness must be established independently of the submitted claims."
    elif not coverage:
        status = LifecycleRecommendation.NEEDS_REVIEW
        rationale = "Target and independent holdout coverage are required for admission."
    elif any(v != ClaimVerdict.SUPPORTED for v in verdicts.values()):
        status = LifecycleRecommendation.NEEDS_REVIEW
        rationale = "A supplied informational claim is contradicted or not sufficiently established."
    else:
        status = LifecycleRecommendation.VERIFIED
        rationale = "Required claims passed the registered target and independent holdout fixtures."
    return VerdictRecommendation(
        recommended_status=status,
        rationale=rationale,
        limitations=["Collective memory owns the final lifecycle transition."],
    )
