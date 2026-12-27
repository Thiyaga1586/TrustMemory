"""Conservative mapping of the supported claim templates to observed predicates."""

from __future__ import annotations

from backend.app.contracts.enums import ClaimType
from backend.app.contracts.lessons import LessonClaim, LessonDraft


def claim_metric(draft: LessonDraft, claim: LessonClaim, query: str) -> str | None:
    """Recognize the explicit v1 claim templates, including existing Member 1 extraction.

    Both statement and expected observation must agree with the same predicate.
    Arbitrary prose, numeric thresholds and universal claims require a new policy rule.
    """
    action = draft.action.action_id.value
    fixture = draft.action.fixture_id
    fault = draft.fault_type.value
    engine = draft.scope.database_engine.value
    workload = draft.scope.workload_profile.value
    performance = {
        ("The action improves the measured objective in the registered fixture.", "objective improves"),
        (
            f"Executing {action} on fixture {fixture} addresses {fault} for query template {query}.",
            "measured latency or cost metric improves over the baseline",
        ),
        (
            f"Applying {action} to the compatible {engine} fixture reduces the measured severity of {fault} for {query} under a {workload} workload.",
            "measured latency or cost metric improves over the unindexed baseline",
        ),
    }
    correctness = {
        ("The action preserves correct results in the registered fixture.", "result correctness"),
        (
            f"The result set of {query} remains unchanged after executing {action} on fixture {fixture}.",
            "result checksum matches the unexecuted baseline",
        ),
        (
            f"Applying {action} does not change the result set returned by {query}.",
            "result checksum after the action equals the baseline checksum",
        ),
    }
    scope = {
        (
            f"This lesson applies only to {workload} workloads on {engine} fixture {fixture} and must not be generalized.",
            "retrieval excludes incompatible engines, workloads and fixtures",
        ),
        (
            f"This draft is scoped to {workload} workloads on {engine} and is not applicable to different workload profiles or database engines.",
            "scope metadata excludes incompatible tasks during retrieval",
        ),
    }
    safety = {
        ("The action stays within the registered fixture safety budget.", "safety budget"),
    }
    key = (claim.statement, claim.expected_observation)
    if claim.claim_type is ClaimType.PERFORMANCE and key == (
        "The action worsens the measured objective in the registered fixture.",
        "objective worsens",
    ):
        return "worsened"
    if claim.claim_type is ClaimType.CORRECTNESS and key == (
        "The action changes correct results in the registered fixture.",
        "result incorrectness",
    ):
        return "incorrect"
    if claim.claim_type is ClaimType.PERFORMANCE and key in performance:
        return "improved"
    if claim.claim_type is ClaimType.CORRECTNESS and key in correctness:
        return "correct"
    if claim.claim_type is ClaimType.SCOPE and key in scope:
        return "scope"
    if claim.claim_type is ClaimType.SAFETY and key in safety:
        return "safe"
    return None
