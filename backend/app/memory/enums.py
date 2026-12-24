"""Member 2-owned enumerations for collective memory storage.

These complement (never replace) the frozen shared enums in
``backend.app.contracts.enums``. They describe concepts that exist only inside the
collective-memory boundary: memory tiers, conflicts and audit vocabulary.
"""

from __future__ import annotations

from enum import Enum


class MemoryTier(str, Enum):
    """Where a piece of knowledge lives.

    - ``PRIVATE``: episodic experience of one agent (``ExperienceRecord``); never shared.
    - ``SHARED``: collective lessons admitted through ``publish_candidate``.
    - ``REFERENCE``: lessons backed by curated reference material (e.g. runbooks).
    """

    PRIVATE = "PRIVATE"
    SHARED = "SHARED"
    REFERENCE = "REFERENCE"


#: Tiers a lesson (as opposed to an episode) may occupy.
LESSON_TIERS: frozenset[MemoryTier] = frozenset({MemoryTier.SHARED, MemoryTier.REFERENCE})


class ConflictType(str, Enum):
    CONTRADICTORY_CLAIMS = "CONTRADICTORY_CLAIMS"
    CONTRADICTORY_ACTIONS = "CONTRADICTORY_ACTIONS"
    OVERLAPPING_SCOPE = "OVERLAPPING_SCOPE"
    DUPLICATE_LESSON = "DUPLICATE_LESSON"
    OUTCOME_CONTRADICTION = "OUTCOME_CONTRADICTION"
    VERIFICATION_DISAGREEMENT = "VERIFICATION_DISAGREEMENT"


class ConflictStatus(str, Enum):
    OPEN = "OPEN"
    UNDER_REVIEW = "UNDER_REVIEW"
    RESOLVED = "RESOLVED"
    DISMISSED = "DISMISSED"


#: Statuses that close a conflict and therefore require resolution metadata.
CLOSED_CONFLICT_STATUSES: frozenset[ConflictStatus] = frozenset(
    {ConflictStatus.RESOLVED, ConflictStatus.DISMISSED}
)


class ConflictSeverity(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ConflictResolution(str, Enum):
    KEEP_BOTH_SCOPED = "KEEP_BOTH_SCOPED"
    PREFER_PRIMARY = "PREFER_PRIMARY"
    PREFER_OTHER = "PREFER_OTHER"
    MERGE_INTO_NEW_VERSION = "MERGE_INTO_NEW_VERSION"
    QUARANTINE_BOTH = "QUARANTINE_BOTH"
    DEPRECATE_PRIMARY = "DEPRECATE_PRIMARY"
    FALSE_POSITIVE = "FALSE_POSITIVE"


class VerificationDisposition(str, Enum):
    """What collective memory did with a received verification report."""

    APPLIED = "APPLIED"
    REJECTED_STALE = "REJECTED_STALE"
    REJECTED_INVALID = "REJECTED_INVALID"


class AuditEntityType(str, Enum):
    EPISODE = "EPISODE"
    LESSON = "LESSON"
    LESSON_VERSION = "LESSON_VERSION"
    PROVENANCE = "PROVENANCE"
    VERIFICATION = "VERIFICATION"
    OUTCOME = "OUTCOME"
    CONFLICT = "CONFLICT"


class AuditEventType(str, Enum):
    """Audit vocabulary. Stored with a format CHECK (not an IN list) so new event
    types can be added without rebuilding the append-only audit table."""

    EPISODE_RECORDED = "EPISODE_RECORDED"
    CANDIDATE_PUBLISHED = "CANDIDATE_PUBLISHED"
    CANDIDATE_PUBLISH_REPLAYED = "CANDIDATE_PUBLISH_REPLAYED"
    LESSON_VERSION_CREATED = "LESSON_VERSION_CREATED"
    LIFECYCLE_TRANSITION = "LIFECYCLE_TRANSITION"
    VERIFICATION_APPLIED = "VERIFICATION_APPLIED"
    VERIFICATION_REJECTED = "VERIFICATION_REJECTED"
    OUTCOME_RECORDED = "OUTCOME_RECORDED"
    CONFLICT_DETECTED = "CONFLICT_DETECTED"
    CONFLICT_STATUS_CHANGED = "CONFLICT_STATUS_CHANGED"
    CONFLICT_RESOLVED = "CONFLICT_RESOLVED"


__all__ = [
    "AuditEntityType",
    "AuditEventType",
    "CLOSED_CONFLICT_STATUSES",
    "ConflictResolution",
    "ConflictSeverity",
    "ConflictStatus",
    "ConflictType",
    "LESSON_TIERS",
    "MemoryTier",
    "VerificationDisposition",
]
