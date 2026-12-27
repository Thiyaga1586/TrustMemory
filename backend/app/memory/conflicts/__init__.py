"""Member 2 conflict detection, storage and review (no automatic lifecycle changes)."""

from .detection import (
    ConflictFinding,
    LessonSnapshot,
    action_target,
    detect_pair,
    outcome_contradiction,
    polarity,
    scopes_overlap,
)
from .repository import (
    ACTIVE_STATUSES,
    CONFLICT_TRANSITIONS,
    DEFAULT_DETECTOR,
    DEFAULT_REVIEWER,
    ConflictRecord,
    ConflictRepository,
    ConflictWriteResult,
    canonical_pair,
    conflict_id_for,
)
from .service import SKIPPED_STATUSES, ConflictDetectionService, ConflictScanLimits, DetectionReport

__all__ = [
    "ACTIVE_STATUSES",
    "CONFLICT_TRANSITIONS",
    "DEFAULT_DETECTOR",
    "DEFAULT_REVIEWER",
    "SKIPPED_STATUSES",
    "ConflictDetectionService",
    "ConflictFinding",
    "ConflictRecord",
    "ConflictScanLimits",
    "ConflictRepository",
    "ConflictWriteResult",
    "DetectionReport",
    "LessonSnapshot",
    "action_target",
    "canonical_pair",
    "conflict_id_for",
    "detect_pair",
    "outcome_contradiction",
    "polarity",
    "scopes_overlap",
]
