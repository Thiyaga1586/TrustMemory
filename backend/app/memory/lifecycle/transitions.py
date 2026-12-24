"""Pure lifecycle rules: allowed transitions and verification-outcome mapping.

Member 2 (collective memory) is the only authority that changes
``LessonLifecycleStatus``. Two drivers exist:

* ``VERIFICATION``: applying a version-bound ``VerificationReport`` (Member 3 output).
  It is the only way to reach ``VERIFIED`` or ``CONDITIONAL``.
* ``MANUAL``: an explicit, reasoned, audited operator/service action (start verifying,
  send to review, quarantine, deprecate, abort verification). It can never grant
  ``VERIFIED`` / ``CONDITIONAL``.

``resolve_verification_status`` reproduces Member 1's ``FakeMemoryAdapter`` mapping
exactly so the live adapter and the fake agree on every report.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import Enum

from backend.app.contracts.enums import (
    ClaimCriticality,
    ClaimVerdict,
    LessonLifecycleStatus,
    LifecycleRecommendation,
)
from backend.app.contracts.lessons import LessonClaim

S = LessonLifecycleStatus


class TransitionDriver(str, Enum):
    VERIFICATION = "VERIFICATION"
    MANUAL = "MANUAL"


#: Directed graph of every permitted status change (self-loops listed explicitly).
ALLOWED_TRANSITIONS: Mapping[LessonLifecycleStatus, frozenset[LessonLifecycleStatus]] = {
    S.CANDIDATE: frozenset({S.VERIFYING, S.VERIFIED, S.CONDITIONAL, S.NEEDS_REVIEW, S.QUARANTINED, S.DEPRECATED}),
    S.VERIFYING: frozenset({S.CANDIDATE, S.VERIFIED, S.CONDITIONAL, S.NEEDS_REVIEW, S.QUARANTINED, S.DEPRECATED}),
    # Re-verification of an already-final lesson may confirm (self-loop) or change it.
    S.VERIFIED: frozenset({S.VERIFIED, S.CONDITIONAL, S.NEEDS_REVIEW, S.QUARANTINED, S.DEPRECATED}),
    S.CONDITIONAL: frozenset({S.VERIFIED, S.CONDITIONAL, S.NEEDS_REVIEW, S.QUARANTINED, S.DEPRECATED}),
    S.NEEDS_REVIEW: frozenset(
        {S.VERIFYING, S.VERIFIED, S.CONDITIONAL, S.NEEDS_REVIEW, S.QUARANTINED, S.DEPRECATED}
    ),
    # Quarantine must be released for review before it can be re-verified.
    S.QUARANTINED: frozenset({S.NEEDS_REVIEW, S.DEPRECATED}),
    # Terminal.
    S.DEPRECATED: frozenset(),
}

#: Statuses each driver may produce.
VERIFICATION_TARGETS: frozenset[LessonLifecycleStatus] = frozenset(
    {S.VERIFIED, S.CONDITIONAL, S.NEEDS_REVIEW, S.QUARANTINED}
)
MANUAL_TARGETS: frozenset[LessonLifecycleStatus] = frozenset(
    {S.CANDIDATE, S.VERIFYING, S.NEEDS_REVIEW, S.QUARANTINED, S.DEPRECATED}
)

#: Source statuses from which a verification report may be applied.
VERIFIABLE_SOURCES: frozenset[LessonLifecycleStatus] = frozenset(
    {S.CANDIDATE, S.VERIFYING, S.VERIFIED, S.CONDITIONAL, S.NEEDS_REVIEW}
)


def transition_error(
    current: LessonLifecycleStatus, target: LessonLifecycleStatus, driver: TransitionDriver
) -> str | None:
    """Return why ``current -> target`` is not allowed for ``driver``, or None if it is."""
    if driver is TransitionDriver.VERIFICATION:
        if target not in VERIFICATION_TARGETS:
            return f"verification cannot produce {target.value}"
        if current not in VERIFIABLE_SOURCES:
            return f"a {current.value} lesson cannot accept a verification report"
    else:
        if target not in MANUAL_TARGETS:
            return f"{target.value} can only be assigned by applying a verification report"
        if target is current:
            return f"lesson is already {current.value}"
        if target is S.CANDIDATE and current is not S.VERIFYING:
            return "only an in-progress verification (VERIFYING) can be returned to CANDIDATE"
    if target not in ALLOWED_TRANSITIONS[current]:
        return f"transition {current.value} -> {target.value} is not permitted"
    return None


def resolve_verification_status(
    recommendation: LifecycleRecommendation,
    verdicts: Mapping[str, ClaimVerdict],
    claims: Iterable[LessonClaim],
) -> LessonLifecycleStatus:
    """Map a verifier recommendation + per-claim verdicts to the authoritative status.

    Mirrors ``FakeMemoryAdapter.apply_verification_report``:

    * VERIFIED recommendation: any CONTRADICTED -> NEEDS_REVIEW; otherwise any
      INSUFFICIENT_EVIDENCE (critical or not) -> CONDITIONAL; otherwise VERIFIED.
    * CONDITIONAL: any CONTRADICTED -> NEEDS_REVIEW, else CONDITIONAL.
    * NEEDS_REVIEW -> NEEDS_REVIEW; QUARANTINED -> QUARANTINED.

    The recommendation can only be *downgraded* by evidence, never upgraded.
    """
    claims = list(claims)
    values = list(verdicts.values())
    any_contradicted = ClaimVerdict.CONTRADICTED in values
    any_insufficient = ClaimVerdict.INSUFFICIENT_EVIDENCE in values
    critical_insufficient = any(
        claim.criticality is ClaimCriticality.CRITICAL
        and verdicts.get(claim.claim_id) is ClaimVerdict.INSUFFICIENT_EVIDENCE
        for claim in claims
    )
    if recommendation is LifecycleRecommendation.VERIFIED:
        if any_contradicted:
            return S.NEEDS_REVIEW
        if critical_insufficient or any_insufficient:
            return S.CONDITIONAL
        return S.VERIFIED
    if recommendation is LifecycleRecommendation.CONDITIONAL:
        return S.NEEDS_REVIEW if any_contradicted else S.CONDITIONAL
    if recommendation is LifecycleRecommendation.NEEDS_REVIEW:
        return S.NEEDS_REVIEW
    if recommendation is LifecycleRecommendation.QUARANTINED:
        return S.QUARANTINED
    return S.NEEDS_REVIEW  # pragma: no cover - enum exhaustiveness (fail safe)


__all__ = [
    "ALLOWED_TRANSITIONS",
    "MANUAL_TARGETS",
    "TransitionDriver",
    "VERIFIABLE_SOURCES",
    "VERIFICATION_TARGETS",
    "resolve_verification_status",
    "transition_error",
]
