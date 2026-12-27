"""Conflict detection over stored lessons (Member 2).

``detect_for_lesson`` compares one lesson version with the current version of every
other lesson (and with its own outcome history). ``scan`` checks a bounded window of
current lessons against every later lesson (by ``lesson_id``) and returns a cursor to
resume from; ``scan_all`` runs ``scan`` windows until every pair has been checked.
Lesson lifecycle is never modified.

Resource limits and batching (``ConflictScanLimits``)
------------------------------------------------------
* Snapshots are loaded ``batch_size`` lessons at a time, so memory stays bounded.
* Detection runs inside a read snapshot (WAL readers never block writers); each batch's
  findings are then stored in their own short ``BEGIN IMMEDIATE`` transaction, so the
  write lock is never held for the O(n^2) comparison work.
* Before storing, every affected version that was current when it was read must still
  be current; findings for versions replaced mid-scan are skipped (``stale_skipped``) and
  are picked up by the next scan.
* One ``scan`` call checks at most ``max_lessons`` lessons and about ``max_pairs`` pairs
  (it always finishes at least one lesson, so every call makes progress).
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import LessonLifecycleStatus, OutcomeType
from backend.app.contracts.lessons import LessonRecord
from backend.app.contracts.verification import VerificationReport
from backend.app.memory.db import MemoryConfigurationError, MemoryDatabase, MemoryValidationError
from backend.app.memory.enums import VerificationDisposition
from backend.app.memory.repositories._base import Clock, RepositoryBase, load_model, require_identifier, require_key
from backend.app.memory.repositories.lessons import LessonRepository
from backend.app.memory.repositories.verification_refs import find_verification_reference

from .detection import ConflictFinding, LessonSnapshot, detect_pair, outcome_contradiction
from .repository import DEFAULT_DETECTOR, ConflictRecord, ConflictRepository

#: Deprecated lessons are retired; they are neither checked nor compared against.
SKIPPED_STATUSES = frozenset({LessonLifecycleStatus.DEPRECATED})

_LIMIT_RANGES: dict[str, tuple[str, int, int]] = {
    # field: (environment variable, minimum, maximum)
    "max_lessons": ("MEMORY_CONFLICT_SCAN_MAX_LESSONS", 1, 100_000),
    "batch_size": ("MEMORY_CONFLICT_SCAN_BATCH_SIZE", 1, 1_000),
    "max_pairs": ("MEMORY_CONFLICT_SCAN_MAX_PAIRS", 1, 100_000_000),
    "max_report_items": ("MEMORY_CONFLICT_REPORT_MAX_ITEMS", 1, 10_000),
}


@dataclass(frozen=True)
class ConflictScanLimits:
    """Bounds for one conflict scan request."""

    max_lessons: int = 200  # lessons checked (against every later lesson) per scan call
    batch_size: int = 50  # lessons loaded per batch; each batch's findings commit separately
    max_pairs: int = 50_000  # pair comparisons per scan call (stops at a lesson boundary)
    max_report_items: int = 500  # conflicts listed per report category over HTTP

    def __post_init__(self) -> None:
        for name, (env_name, low, high) in _LIMIT_RANGES.items():
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise MemoryValidationError(f"{env_name} must be an integer between {low} and {high}.")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "ConflictScanLimits":
        """Read the ``MEMORY_CONFLICT_*`` variables; invalid values raise ``MemoryConfigurationError`` (503)."""
        env = os.environ if environ is None else environ
        values: dict[str, int] = {}
        for name, (env_name, low, high) in _LIMIT_RANGES.items():
            raw = (env.get(env_name) or "").strip()
            if not raw:
                continue
            try:
                values[name] = int(raw)
            except ValueError:
                raise MemoryConfigurationError(f"{env_name} must be an integer between {low} and {high}.") from None
        try:
            return cls(**values)
        except MemoryValidationError as exc:
            raise MemoryConfigurationError(str(exc)) from None


@dataclass(frozen=True)
class DetectionReport:
    created: list[ConflictRecord] = field(default_factory=list)
    existing: list[ConflictRecord] = field(default_factory=list)  # already recorded (any status)
    superseded: list[ConflictRecord] = field(default_factory=list)  # active, on non-current versions
    lessons_checked: int = 0
    pairs_compared: int = 0
    stale_skipped: int = 0  # findings dropped because a version changed during the scan
    batches: int = 0
    complete: bool = True  # False: call ``scan(start_after=next_cursor)`` to continue
    next_cursor: str | None = None
    superseded_total: int | None = None  # set when ``superseded`` was truncated to a limit

    @property
    def findings(self) -> list[ConflictRecord]:
        return [*self.created, *self.existing]


@dataclass(frozen=True)
class _Current:
    lesson_id: str
    version: int


def _chunks(items: Sequence[_Current], size: int) -> Iterator[Sequence[_Current]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


class ConflictDetectionService(RepositoryBase):
    def __init__(
        self,
        db: MemoryDatabase,
        *,
        clock: Clock = utc_now,
        lessons: LessonRepository | None = None,
        conflicts: ConflictRepository | None = None,
        limits: ConflictScanLimits | None = None,
    ) -> None:
        super().__init__(db, clock=clock)
        self._lessons = lessons or LessonRepository(db, clock=clock)
        self.conflicts = conflicts or ConflictRepository(db, clock=clock)
        self.limits = limits or ConflictScanLimits()

    def detect_for_lesson(
        self,
        lesson_id: str,
        version: int | None = None,
        *,
        detected_by: str = DEFAULT_DETECTOR,
        correlation_id: str | None = None,
        superseded_limit: int | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> DetectionReport:
        """Compare one lesson version with every other current lesson (loaded in batches)."""
        lesson_id = require_identifier(lesson_id, name="lesson_id")
        detected_by = require_key(detected_by, name="detected_by")
        pairs = 0
        findings: list[ConflictFinding] = []
        with self._read(conn) as c:
            record = self._lessons.get_lesson(lesson_id, version, conn=c)
            target = self._snapshot(c, record)
            expected: dict[str, int] = {}
            if self._current_version(c, lesson_id) == record.version:
                expected[lesson_id] = record.version
            if record.lifecycle_status not in SKIPPED_STATUSES:
                others = self._current_lessons(c, exclude=lesson_id)
                for chunk in _chunks(others, self.limits.batch_size):
                    for other in self._load(c, chunk):
                        if other is None:
                            continue
                        expected[other.record.lesson_id] = other.record.version
                        findings += detect_pair(target, other)
                        pairs += 1
                if (finding := outcome_contradiction(target)) is not None:
                    findings.append(finding)
        with self._write(conn) as c:
            created, existing, stale = self._store(c, findings, expected, detected_by, correlation_id)
            superseded = self.conflicts.list_superseded(lesson_id=lesson_id, limit=superseded_limit, conn=c)
            total = (
                self.conflicts.count_superseded(lesson_id=lesson_id, conn=c) if superseded_limit is not None else None
            )
        return DetectionReport(
            created=created,
            existing=existing,
            superseded=superseded,
            lessons_checked=1,
            pairs_compared=pairs,
            stale_skipped=stale,
            batches=1,
            superseded_total=total,
        )

    def scan(
        self,
        *,
        start_after: str | None = None,
        max_lessons: int | None = None,
        detected_by: str = DEFAULT_DETECTOR,
        correlation_id: str | None = None,
        superseded_limit: int | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> DetectionReport:
        """Check a bounded window of current lessons; resume with ``start_after=next_cursor``.

        Each lesson in the window is compared with every current lesson whose id sorts
        after it, so a sequence of windows checks every pair exactly once.
        """
        detected_by = require_key(detected_by, name="detected_by")
        if start_after is not None:
            start_after = require_identifier(start_after, name="start_after")
        window = self.limits.max_lessons
        if max_lessons is not None:
            if isinstance(max_lessons, bool) or not isinstance(max_lessons, int) or max_lessons < 1:
                raise MemoryValidationError("max_lessons must be an integer >= 1.")
            window = min(window, max_lessons)

        with self._read(conn) as c:
            current = self._current_lessons(c)
        first = 0
        if start_after is not None:
            first = next((i for i, item in enumerate(current) if item.lesson_id > start_after), len(current))
        selected_end, budget = first, 0
        while selected_end < len(current) and selected_end - first < window:
            cost = len(current) - selected_end - 1  # pairs with every later lesson
            if selected_end > first and budget + cost > self.limits.max_pairs:
                break
            budget += cost
            selected_end += 1

        created: list[ConflictRecord] = []
        existing: list[ConflictRecord] = []
        pairs = stale = batches = 0
        for start in range(first, selected_end, self.limits.batch_size):
            stop = min(start + self.limits.batch_size, selected_end)
            findings, expected, compared = self._detect_batch(conn, current, start, stop)
            pairs += compared
            with self._write(conn) as c:
                made, seen, skipped = self._store(c, findings, expected, detected_by, correlation_id)
            created += made
            existing += seen
            stale += skipped
            batches += 1

        complete = selected_end >= len(current)
        with self._read(conn) as c:
            superseded = self.conflicts.list_superseded(limit=superseded_limit, conn=c)
            total = self.conflicts.count_superseded(conn=c) if superseded_limit is not None else None
        return DetectionReport(
            created=created,
            existing=existing,
            superseded=superseded,
            lessons_checked=selected_end - first,
            pairs_compared=pairs,
            stale_skipped=stale,
            batches=batches,
            complete=complete,
            next_cursor=None if complete else current[selected_end - 1].lesson_id,
            superseded_total=total,
        )

    def scan_all(
        self,
        *,
        detected_by: str = DEFAULT_DETECTOR,
        correlation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> DetectionReport:
        """Check every pair of current lesson versions once, plus outcome contradictions.

        Runs ``scan`` windows until complete. Each batch commits on its own, so the write
        lock is held only briefly; the total work is still O(n^2) (for operators and
        jobs; the HTTP API exposes the bounded ``scan`` instead).
        """
        created: list[ConflictRecord] = []
        existing: list[ConflictRecord] = []
        checked = pairs = stale = batches = 0
        cursor: str | None = None
        while True:
            report = self.scan(start_after=cursor, detected_by=detected_by, correlation_id=correlation_id, conn=conn)
            created += report.created
            existing += report.existing
            checked += report.lessons_checked
            pairs += report.pairs_compared
            stale += report.stale_skipped
            batches += report.batches
            if report.complete:
                break
            cursor = report.next_cursor
        return DetectionReport(
            created=created,
            existing=existing,
            superseded=report.superseded,
            lessons_checked=checked,
            pairs_compared=pairs,
            stale_skipped=stale,
            batches=batches,
        )

    # ------------------------------------------------------------------ helpers
    def _detect_batch(
        self, conn: sqlite3.Connection | None, current: Sequence[_Current], start: int, stop: int
    ) -> tuple[list[ConflictFinding], dict[str, int], int]:
        """Findings for ``current[start:stop]`` against every later lesson, in one read snapshot.

        Later lessons are loaded ``batch_size`` at a time. Order matches a nested loop: per
        left lesson, pairs by ascending right id, then the outcome contradiction.
        """
        size = self.limits.batch_size
        per_left: dict[int, list[ConflictFinding]] = {i: [] for i in range(start, stop)}
        expected: dict[str, int] = {}
        pairs = 0
        with self._read(conn) as c:
            left = dict(zip(range(start, stop), self._load(c, current[start:stop]), strict=True))
            for snap in left.values():
                if snap is not None:
                    expected[snap.record.lesson_id] = snap.record.version
            for chunk_start in range(start + 1, len(current), size):
                chunk_stop = min(chunk_start + size, len(current))
                missing = [j for j in range(chunk_start, chunk_stop) if j not in left]
                loaded = dict(zip(missing, self._load(c, [current[j] for j in missing]), strict=True))
                for j in range(chunk_start, chunk_stop):
                    other = left[j] if j in left else loaded[j]
                    if other is None:
                        continue
                    expected[other.record.lesson_id] = other.record.version
                    for i, mine in left.items():
                        if i < j and mine is not None:
                            per_left[i] += detect_pair(mine, other)
                            pairs += 1
            for i, mine in left.items():
                if mine is not None and (finding := outcome_contradiction(mine)) is not None:
                    per_left[i].append(finding)
        return [finding for i in range(start, stop) for finding in per_left[i]], expected, pairs

    def _store(
        self,
        c: sqlite3.Connection,
        findings: list[ConflictFinding],
        expected: Mapping[str, int],
        detected_by: str,
        correlation_id: str | None,
    ) -> tuple[list[ConflictRecord], list[ConflictRecord], int]:
        """Record findings whose versions are unchanged since they were read; count the rest."""
        created: list[ConflictRecord] = []
        existing: list[ConflictRecord] = []
        stale = 0
        current: dict[str, int | None] = {}
        for finding in findings:
            sides = [finding.lesson] if finding.other is None else [finding.lesson, finding.other]
            unchanged = True
            for lesson_id, version in sides:
                if lesson_id not in expected:
                    continue  # an explicitly requested historical version: nothing to re-check
                if lesson_id not in current:
                    current[lesson_id] = self._current_version(c, lesson_id)
                if current[lesson_id] != version:
                    unchanged = False
            if not unchanged:
                stale += 1
                continue
            result = self.conflicts.record_finding(
                finding, detected_by=detected_by, correlation_id=correlation_id, conn=c
            )
            (created if result.created else existing).append(result.record)
        return created, existing, stale

    @staticmethod
    def _current_version(c: sqlite3.Connection, lesson_id: str) -> int | None:
        row = c.execute("SELECT current_version FROM lessons WHERE lesson_id = ?", (lesson_id,)).fetchone()
        return None if row is None else int(row[0])

    @staticmethod
    def _current_lessons(c: sqlite3.Connection, *, exclude: str | None = None) -> list[_Current]:
        """(lesson_id, current version) of every non-retired lesson, ordered by lesson_id (ids only)."""
        skipped = sorted(status.value for status in SKIPPED_STATUSES)
        sql = (
            "SELECT l.lesson_id, l.current_version FROM lessons AS l "
            "JOIN lesson_versions AS v ON v.lesson_id = l.lesson_id AND v.version = l.current_version "
            f"WHERE v.lifecycle_status NOT IN ({', '.join('?' for _ in skipped)}) ORDER BY l.lesson_id"
        )
        return [
            _Current(row[0], int(row[1])) for row in c.execute(sql, skipped) if row[0] != exclude
        ]

    def _load(self, c: sqlite3.Connection, items: Sequence[_Current]) -> list[LessonSnapshot | None]:
        """Snapshots of the listed versions; None for a version retired since it was listed."""
        snapshots: list[LessonSnapshot | None] = []
        for item in items:
            record = self._lessons.get_lesson(item.lesson_id, item.version, conn=c)
            snapshots.append(None if record.lifecycle_status in SKIPPED_STATUSES else self._snapshot(c, record))
        return snapshots

    def _snapshot(self, c: sqlite3.Connection, record: LessonRecord) -> LessonSnapshot:
        verification = None
        if record.verification_id:
            ref = find_verification_reference(c, record.verification_id)
            if (
                ref is not None
                and ref.disposition is VerificationDisposition.APPLIED
                and (ref.lesson_id, ref.lesson_version) == (record.lesson_id, record.version)
            ):
                verification = load_model(ref.report_json, VerificationReport, what="verification report")
        outcomes: dict[OutcomeType, list[str]] = {}
        for row in c.execute(
            "SELECT feedback_id, outcome FROM outcomes WHERE lesson_id = ? AND lesson_version = ? "
            "ORDER BY created_at, feedback_id",
            (record.lesson_id, record.version),
        ):
            outcomes.setdefault(OutcomeType(row["outcome"]), []).append(row["feedback_id"])
        return LessonSnapshot(record=record, verification=verification, outcomes=outcomes)


__all__ = ["ConflictDetectionService", "ConflictScanLimits", "DetectionReport", "SKIPPED_STATUSES"]
