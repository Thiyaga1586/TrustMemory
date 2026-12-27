"""Pure, deterministic conflict detectors over stored lesson versions.

Detection is lexical and rule-based (no LLM, no embeddings), so every finding can be
explained by the evidence it stores. Two lessons are only compared when their scopes
overlap (same fault type, engine, workload and table-size band, intersecting version
ranges); lessons for different situations cannot contradict each other.

Polarity: a statement is reduced to signals on three axes. Opposite signals on the same
axis about the same subject is a contradiction.

* ``direction``  - increase / decrease ("reduces latency" vs "increases latency")
* ``valence``    - improve / degrade
* ``stability``  - unchanged / changed ("results remain equivalent" vs "results change")

A negation word ("not", "never", "no", "doesn't" ...) flips every signal of the statement.
Mixed signals on one axis (e.g. "reduces X but increases Y") make that axis ambiguous and
it is ignored rather than guessed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from backend.app.contracts.enums import (
    ClaimCriticality,
    ClaimVerdict,
    LessonLifecycleStatus,
    OutcomeType,
)
from backend.app.contracts.lessons import LessonClaim, LessonRecord, parse_version
from backend.app.contracts.verification import VerificationReport
from backend.app.memory.enums import ConflictSeverity, ConflictType
from backend.app.memory.retrieval.query import STOPWORDS

S = LessonLifecycleStatus
ELIGIBLE = frozenset({S.VERIFIED, S.CONDITIONAL})

CLAIM_SIMILARITY_THRESHOLD = 0.5
EFFECT_SIMILARITY_THRESHOLD = 0.5
DUPLICATE_SIMILARITY_THRESHOLD = 0.8
MIN_OUTCOME_FAILURES = 2

_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)

_AXES: dict[str, dict[str, int]] = {
    "direction": {
        **dict.fromkeys(
            "increase increases increased increasing higher raise raises raised grow grows grew rise rises "
            "more longer slower".split(),
            1,
        ),
        **dict.fromkeys(
            "decrease decreases decreased decreasing lower lowers lowered reduce reduces reduced reducing "
            "drop drops dropped shrink shrinks less fewer shorter faster".split(),
            -1,
        ),
    },
    "valence": {
        **dict.fromkeys("improve improves improved improving better speeds benefit benefits".split(), 1),
        **dict.fromkeys(
            "degrade degrades degraded degrading worse worsen worsens worsened regress regresses regressed "
            "harm harms hurts slows".split(),
            -1,
        ),
    },
    "stability": {
        **dict.fromkeys(
            "unchanged equivalent identical preserved preserves preserve remains remain same matches match "
            "stable consistent".split(),
            1,
        ),
        **dict.fromkeys(
            "changes changed differ differs different altered alters alter mismatch mismatches diverges "
            "inconsistent".split(),
            -1,
        ),
    },
}
_POLARITY_WORDS = frozenset(word for axis in _AXES.values() for word in axis)
_NEGATIONS = frozenset("not no never cannot doesn don isn aren wasn weren won without".split())


# ----------------------------------------------------------------- text helpers
def tokens(text: str) -> list[str]:
    return [match.group(0).lower() for match in _TOKEN.finditer(text or "")]


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def subject_terms(text: str) -> frozenset[str]:
    """Content words with polarity, negation and stop words removed (lightly stemmed)."""
    return frozenset(
        _stem(word)
        for word in tokens(text)
        if word not in STOPWORDS and word not in _POLARITY_WORDS and word not in _NEGATIONS and len(word) > 1
    )


def jaccard(left: Iterable[str], right: Iterable[str]) -> float:
    a, b = set(left), set(right)
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


def polarity(text: str) -> dict[str, int]:
    """``{axis: +1/-1}`` for unambiguous axes, flipped once per negation (odd count flips)."""
    words = tokens(text)
    flip = -1 if sum(1 for word in words if word in _NEGATIONS) % 2 else 1
    signals: dict[str, int] = {}
    for axis, lexicon in _AXES.items():
        total = sum(lexicon[word] for word in words if word in lexicon)
        if total:
            signals[axis] = (1 if total > 0 else -1) * flip
    return signals


def opposing_axes(left: Mapping[str, int], right: Mapping[str, int]) -> list[str]:
    return sorted(axis for axis in left.keys() & right.keys() if left[axis] == -right[axis])


# ----------------------------------------------------------------- inputs / outputs
@dataclass(frozen=True)
class LessonSnapshot:
    """One stored lesson version plus the evidence detectors may use."""

    record: LessonRecord
    verification: VerificationReport | None = None  # APPLIED report for this exact version
    outcomes: Mapping[OutcomeType, Sequence[str]] = field(default_factory=dict)  # type -> feedback ids

    @property
    def key(self) -> tuple[str, int]:
        return (self.record.lesson_id, self.record.version)


@dataclass(frozen=True)
class ConflictFinding:
    conflict_type: ConflictType
    severity: ConflictSeverity
    lesson: tuple[str, int]
    other: tuple[str, int] | None
    description: str
    evidence: Mapping[str, Any]


# ----------------------------------------------------------------- scope & action
def _version_range(record: LessonRecord) -> tuple[tuple[int, ...] | None, tuple[int, ...] | None]:
    scope = record.draft.scope
    low = parse_version(scope.minimum_database_version) if scope.minimum_database_version else None
    high = parse_version(scope.maximum_database_version) if scope.maximum_database_version else None
    return low, high


def scopes_overlap(left: LessonRecord, right: LessonRecord) -> bool:
    a, b = left.draft.scope, right.draft.scope
    if (a.fault_type, a.database_engine, a.workload_profile, a.table_size_band) != (
        b.fault_type,
        b.database_engine,
        b.workload_profile,
        b.table_size_band,
    ):
        return False
    try:
        (a_low, a_high), (b_low, b_high) = _version_range(left), _version_range(right)
    except (ValueError, AttributeError):
        return True  # unparseable bounds: be conservative and compare
    if a_low is not None and b_high is not None and a_low > b_high:
        return False
    if b_low is not None and a_high is not None and b_low > a_high:
        return False
    return True


def action_target(record: LessonRecord) -> tuple[Any, ...]:
    """What the lesson's action does and to what (ignores tuning parameters and fixture)."""
    action = record.draft.action
    return (
        action.action_id.value,
        action.database_engine.value,
        getattr(action, "table_id", None),
        frozenset(getattr(action, "column_ids", ()) or ()),
        getattr(action, "query_template_id", None),
    )


def _target_evidence(record: LessonRecord) -> dict[str, Any]:
    action_id, engine, table, columns, template = action_target(record)
    return {
        "action_id": action_id,
        "database_engine": engine,
        "table_id": table,
        "column_ids": sorted(columns),
        "query_template_id": template,
    }


def _scope_evidence(record: LessonRecord) -> dict[str, Any]:
    scope = record.draft.scope
    return {
        "fault_type": scope.fault_type.value,
        "database_engine": scope.database_engine.value,
        "workload_profile": scope.workload_profile.value,
        "table_size_band": scope.table_size_band.value,
        "minimum_database_version": scope.minimum_database_version,
        "maximum_database_version": scope.maximum_database_version,
    }


def _versions(a: LessonSnapshot, b: LessonSnapshot) -> dict[str, Any]:
    return {
        "lessons": [
            {"lesson_id": snap.record.lesson_id, "version": snap.record.version, "lifecycle_status": snap.record.lifecycle_status.value}
            for snap in (a, b)
        ]
    }


# ----------------------------------------------------------------- detectors
def contradictory_claims(a: LessonSnapshot, b: LessonSnapshot) -> ConflictFinding | None:
    pairs: list[dict[str, Any]] = []
    critical_pair = critical_any = False
    for left in a.record.draft.claims:
        for right in b.record.draft.claims:
            hit = _claim_contradiction(left, right)
            if hit is None:
                continue
            pairs.append(hit)
            both = left.criticality is ClaimCriticality.CRITICAL and right.criticality is ClaimCriticality.CRITICAL
            critical_pair |= both
            critical_any |= ClaimCriticality.CRITICAL in (left.criticality, right.criticality)
    if not pairs:
        return None
    both_eligible = a.record.lifecycle_status in ELIGIBLE and b.record.lifecycle_status in ELIGIBLE
    if critical_pair and both_eligible:
        severity = ConflictSeverity.CRITICAL
    elif critical_any:
        severity = ConflictSeverity.HIGH
    else:
        severity = ConflictSeverity.MEDIUM
    return ConflictFinding(
        ConflictType.CONTRADICTORY_CLAIMS,
        severity,
        a.key,
        b.key,
        f"{len(pairs)} claim pair(s) make opposite statements about the same subject in overlapping scopes.",
        {**_versions(a, b), "scope": _scope_evidence(a.record), "claim_pairs": pairs[:20]},
    )


def _claim_contradiction(left: LessonClaim, right: LessonClaim) -> dict[str, Any] | None:
    if left.claim_type is not right.claim_type:
        return None
    left_text = f"{left.statement} {left.expected_observation}"
    right_text = f"{right.statement} {right.expected_observation}"
    axes = opposing_axes(polarity(left.statement), polarity(right.statement))
    if not axes:
        axes = opposing_axes(polarity(left.expected_observation), polarity(right.expected_observation))
    if not axes:
        return None
    similarity = jaccard(subject_terms(left_text), subject_terms(right_text))
    if similarity < CLAIM_SIMILARITY_THRESHOLD:
        return None
    return {
        "claim_id": left.claim_id,
        "other_claim_id": right.claim_id,
        "claim_type": left.claim_type.value,
        "criticality": [left.criticality.value, right.criticality.value],
        "opposing_axes": axes,
        "subject_similarity": round(similarity, 4),
        "statement": left.statement,
        "other_statement": right.statement,
    }


def contradictory_actions(a: LessonSnapshot, b: LessonSnapshot) -> ConflictFinding | None:
    """Same action on the same target, but the lessons disagree about its effects."""
    if action_target(a.record) != action_target(b.record):
        return None
    effects_a = [*a.record.draft.expected_effects, *getattr(a.record.draft.action, "expected_effects", [])]
    effects_b = [*b.record.draft.expected_effects, *getattr(b.record.draft.action, "expected_effects", [])]
    pairs = []
    for left in effects_a:
        for right in effects_b:
            axes = opposing_axes(polarity(left), polarity(right))
            similarity = jaccard(subject_terms(left), subject_terms(right))
            if axes and similarity >= EFFECT_SIMILARITY_THRESHOLD:
                pairs.append(
                    {"effect": left, "other_effect": right, "opposing_axes": axes, "subject_similarity": round(similarity, 4)}
                )
    if not pairs:
        return None
    both_eligible = a.record.lifecycle_status in ELIGIBLE and b.record.lifecycle_status in ELIGIBLE
    return ConflictFinding(
        ConflictType.CONTRADICTORY_ACTIONS,
        ConflictSeverity.HIGH if both_eligible else ConflictSeverity.MEDIUM,
        a.key,
        b.key,
        "Both lessons recommend the same action on the same target but predict opposite effects.",
        {**_versions(a, b), "action": _target_evidence(a.record), "effect_pairs": pairs[:20]},
    )


def _content_terms(record: LessonRecord) -> frozenset[str]:
    draft = record.draft
    text = " ".join([draft.title, draft.description, *(claim.statement for claim in draft.claims)])
    return subject_terms(text)


def duplicate_lesson(a: LessonSnapshot, b: LessonSnapshot) -> ConflictFinding | None:
    if action_target(a.record) != action_target(b.record):
        return None
    similarity = jaccard(_content_terms(a.record), _content_terms(b.record))
    if similarity < DUPLICATE_SIMILARITY_THRESHOLD:
        return None
    both_eligible = a.record.lifecycle_status in ELIGIBLE and b.record.lifecycle_status in ELIGIBLE
    return ConflictFinding(
        ConflictType.DUPLICATE_LESSON,
        ConflictSeverity.MEDIUM if both_eligible else ConflictSeverity.LOW,
        a.key,
        b.key,
        f"The lessons recommend the same action on the same target with {similarity:.0%} overlapping content.",
        {**_versions(a, b), "action": _target_evidence(a.record), "content_similarity": round(similarity, 4)},
    )


def verification_disagreement(a: LessonSnapshot, b: LessonSnapshot) -> ConflictFinding | None:
    """Same action/target: one lesson is verified, the other's verification contradicted it."""
    if action_target(a.record) != action_target(b.record):
        return None
    for good, bad in ((a, b), (b, a)):
        if good.record.lifecycle_status not in ELIGIBLE or bad.verification is None:
            continue
        contradicted = [
            item.claim_id for item in bad.verification.claim_assessments if item.verdict is ClaimVerdict.CONTRADICTED
        ]
        if not contradicted:
            continue
        return ConflictFinding(
            ConflictType.VERIFICATION_DISAGREEMENT,
            ConflictSeverity.HIGH,
            a.key,
            b.key,
            f"Lesson {good.record.lesson_id} v{good.record.version} is {good.record.lifecycle_status.value}, "
            f"but verification of {bad.record.lesson_id} v{bad.record.version} contradicted the same action.",
            {
                **_versions(a, b),
                "action": _target_evidence(a.record),
                "verified_lesson": {"lesson_id": good.record.lesson_id, "version": good.record.version,
                                    "verification_id": good.record.verification_id},
                "contradicted_lesson": {"lesson_id": bad.record.lesson_id, "version": bad.record.version,
                                        "verification_id": bad.verification.verification_id,
                                        "contradicted_claim_ids": contradicted},
            },
        )
    return None


PAIR_DETECTORS = (contradictory_claims, contradictory_actions, duplicate_lesson, verification_disagreement)


def detect_pair(a: LessonSnapshot, b: LessonSnapshot) -> list[ConflictFinding]:
    if a.key == b.key or a.record.lesson_id == b.record.lesson_id:
        return []
    if not scopes_overlap(a.record, b.record):
        return []
    findings = [finding for detector in PAIR_DETECTORS if (finding := detector(a, b)) is not None]
    # A contradiction is not a duplicate, however similar the wording.
    if any(f.conflict_type in (ConflictType.CONTRADICTORY_CLAIMS, ConflictType.CONTRADICTORY_ACTIONS) for f in findings):
        findings = [f for f in findings if f.conflict_type is not ConflictType.DUPLICATE_LESSON]
    return findings


def outcome_contradiction(snapshot: LessonSnapshot) -> ConflictFinding | None:
    """An eligible lesson whose reported outcomes are mostly failures."""
    record = snapshot.record
    if record.lifecycle_status not in ELIGIBLE:
        return None
    failures = list(snapshot.outcomes.get(OutcomeType.FAILURE, ()))
    positives = [
        *snapshot.outcomes.get(OutcomeType.SUCCESS, ()),
        *snapshot.outcomes.get(OutcomeType.IMPROVED, ()),
    ]
    if len(failures) < MIN_OUTCOME_FAILURES or len(failures) <= len(positives):
        return None
    return ConflictFinding(
        ConflictType.OUTCOME_CONTRADICTION,
        ConflictSeverity.HIGH if record.lifecycle_status is S.VERIFIED else ConflictSeverity.MEDIUM,
        snapshot.key,
        None,
        f"Lesson is {record.lifecycle_status.value} but {len(failures)} reported FAILURE outcome(s) outnumber "
        f"{len(positives)} successful one(s).",
        {
            "lessons": [{"lesson_id": record.lesson_id, "version": record.version,
                         "lifecycle_status": record.lifecycle_status.value}],
            "verification_id": record.verification_id,
            "failure_feedback_ids": failures[:20],
            "positive_feedback_ids": positives[:20],
            "outcome_counts": {kind.value: len(ids) for kind, ids in snapshot.outcomes.items()},
        },
    )


__all__ = [
    "CLAIM_SIMILARITY_THRESHOLD",
    "DUPLICATE_SIMILARITY_THRESHOLD",
    "ConflictFinding",
    "LessonSnapshot",
    "action_target",
    "contradictory_actions",
    "contradictory_claims",
    "detect_pair",
    "duplicate_lesson",
    "jaccard",
    "opposing_axes",
    "outcome_contradiction",
    "polarity",
    "scopes_overlap",
    "subject_terms",
    "verification_disagreement",
]
