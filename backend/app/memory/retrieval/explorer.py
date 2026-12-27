"""Read-only lesson browsing and free-text search for the Knowledge Explorer.

This is *not* agent retrieval: ``RetrievalService.retrieve_lessons`` is scope-aware and
returns only lessons an agent may use. The explorer shows every current lesson version,
whatever its lifecycle status, so curators and reviewers can inspect candidates,
quarantined and deprecated lessons too. Status and tier are returned alongside each hit
so the UI can label them; nothing here changes memory.

Search uses the same FTS5 ``lesson_search`` index and BM25 column weights as retrieval.
User text is tokenized by ``query_terms`` and never reaches ``MATCH`` verbatim.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import LessonLifecycleStatus
from backend.app.contracts.lessons import LessonRecord
from backend.app.memory.db import MemoryDatabase, MemoryValidationError
from backend.app.memory.enums import MemoryTier
from backend.app.memory.repositories._base import (
    Clock,
    Page,
    RepositoryBase,
    require_limit,
    require_offset,
)
from backend.app.memory.repositories.lessons import LessonRepository

from .index import _BM25
from .query import match_expression, query_terms

#: Largest page of browse/search results.
MAX_EXPLORER_PAGE = 100
#: Longest accepted search text (characters); longer text is a client error.
MAX_SEARCH_TEXT = 500


@dataclass(frozen=True)
class LessonHit:
    record: LessonRecord
    memory_tier: MemoryTier
    score: float | None = None  # BM25 relevance (higher is better); None when browsing


class LessonExplorer(RepositoryBase):
    def __init__(self, db: MemoryDatabase, *, clock: Clock = utc_now, lessons: LessonRepository | None = None) -> None:
        super().__init__(db, clock=clock)
        self._lessons = lessons or LessonRepository(db, clock=clock)

    def browse(
        self,
        *,
        lifecycle_status: LessonLifecycleStatus | None = None,
        memory_tier: MemoryTier | None = None,
        limit: int = 25,
        offset: int = 0,
        conn: sqlite3.Connection | None = None,
    ) -> Page[LessonHit]:
        """Current lesson versions, most recently updated first."""
        limit = require_limit(limit, maximum=MAX_EXPLORER_PAGE)
        offset = require_offset(offset)
        where, params = self._filters(lifecycle_status, memory_tier)
        sql = (
            "SELECT l.lesson_id, l.current_version, l.memory_tier FROM lessons AS l "
            "JOIN lesson_versions AS v ON v.lesson_id = l.lesson_id AND v.version = l.current_version"
            + (" WHERE " + " AND ".join(where) if where else "")
            + " ORDER BY l.updated_at DESC, l.lesson_id LIMIT ? OFFSET ?"
        )
        with self._read(conn) as c:
            rows = c.execute(sql, [*params, limit + 1, offset]).fetchall()
            hits = [self._hit(c, row, None) for row in rows[:limit]]
        return self._page(hits, len(rows), limit, offset)

    def search(
        self,
        text: str,
        *,
        lifecycle_status: LessonLifecycleStatus | None = None,
        memory_tier: MemoryTier | None = None,
        limit: int = 25,
        offset: int = 0,
        conn: sqlite3.Connection | None = None,
    ) -> Page[LessonHit]:
        """Current lesson versions matching any search term, best BM25 match first.

        Text without searchable terms (only stop words or punctuation) matches nothing.
        """
        if not isinstance(text, str) or len(text) > MAX_SEARCH_TEXT:
            raise MemoryValidationError(f"search text must be a string of at most {MAX_SEARCH_TEXT} characters.")
        limit = require_limit(limit, maximum=MAX_EXPLORER_PAGE)
        offset = require_offset(offset)
        expression = match_expression(query_terms(text))
        if expression is None:
            return Page(items=[], limit=limit, offset=offset, has_more=False)
        where, params = self._filters(lifecycle_status, memory_tier)
        sql = (
            f"SELECT l.lesson_id, l.current_version, l.memory_tier, -{_BM25} AS score "
            "FROM lesson_search "
            "JOIN lesson_versions AS v ON v.rowid = lesson_search.rowid "
            "JOIN lessons AS l ON l.lesson_id = v.lesson_id AND l.current_version = v.version "
            "WHERE lesson_search MATCH ?"
            + "".join(f" AND {clause}" for clause in where)
            + " ORDER BY score DESC, l.lesson_id LIMIT ? OFFSET ?"
        )
        with self._read(conn) as c:
            rows = c.execute(sql, [expression, *params, limit + 1, offset]).fetchall()
            hits = [self._hit(c, row, float(row["score"])) for row in rows[:limit]]
        return self._page(hits, len(rows), limit, offset)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _filters(
        lifecycle_status: LessonLifecycleStatus | None, memory_tier: MemoryTier | None
    ) -> tuple[list[str], list[object]]:
        where: list[str] = []
        params: list[object] = []
        if lifecycle_status is not None:
            where.append("v.lifecycle_status = ?")
            params.append(LessonLifecycleStatus(lifecycle_status).value)
        if memory_tier is not None:
            tier = MemoryTier(memory_tier)
            if tier not in (MemoryTier.SHARED, MemoryTier.REFERENCE):
                raise MemoryValidationError("memory_tier must be SHARED or REFERENCE for lessons.")
            where.append("l.memory_tier = ?")
            params.append(tier.value)
        return where, params

    def _hit(self, c: sqlite3.Connection, row: sqlite3.Row, score: float | None) -> LessonHit:
        record = self._lessons.get_lesson(row["lesson_id"], int(row["current_version"]), conn=c)
        return LessonHit(record=record, memory_tier=MemoryTier(row["memory_tier"]), score=score)

    @staticmethod
    def _page(hits: list[LessonHit], fetched: int, limit: int, offset: int) -> Page[LessonHit]:
        return Page(items=hits, limit=limit, offset=offset, has_more=fetched > limit)


__all__ = ["MAX_EXPLORER_PAGE", "MAX_SEARCH_TEXT", "LessonExplorer", "LessonHit"]
