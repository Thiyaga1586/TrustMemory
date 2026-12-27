"""FTS5 ``lesson_search`` index access: BM25 scoring, term coverage, status and rebuild.

The index itself is created by schema migration 2 and kept in step with
``lesson_versions`` by triggers, so every write path (publish, new version, import,
status update) is indexed in the same transaction without application code having
to remember to do it. One FTS row per lesson version; FTS ``rowid`` equals the
``lesson_versions`` rowid.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from backend.app.memory.db import SEARCH_BACKFILL_SQL, SEARCH_COLUMNS, MemoryDatabase, transaction

from .query import match_expression, quote_term

#: BM25 column weights. Title matches matter most; tags (scope/action identifiers) least.
COLUMN_WEIGHTS: dict[str, float] = {
    "title": 4.0,
    "description": 2.0,
    "query_pattern": 2.0,
    "claims": 1.5,
    "guidance": 1.0,
    "tags": 1.0,
}
assert tuple(COLUMN_WEIGHTS) == SEARCH_COLUMNS, "BM25 weights must follow the FTS column order"

# lesson_id and version are UNINDEXED columns, but bm25() still takes a weight for them.
_BM25 = "bm25(lesson_search, 0.0, 0.0, " + ", ".join(str(w) for w in COLUMN_WEIGHTS.values()) + ")"


def _rowid_json(rowids: Iterable[int]) -> str:
    return json.dumps(sorted({int(r) for r in rowids}))


def bm25_scores(conn: sqlite3.Connection, terms: tuple[str, ...], rowids: Iterable[int]) -> dict[int, float]:
    """Positive BM25 relevance (``-bm25()``) for the given lesson-version rowids that match.

    Rows that match no term are absent from the result.
    """
    expression = match_expression(terms)
    ids = _rowid_json(rowids)
    if expression is None or ids == "[]":
        return {}
    rows = conn.execute(
        f"SELECT rowid, {_BM25} AS score FROM lesson_search "
        "WHERE lesson_search MATCH ? AND rowid IN (SELECT value FROM json_each(?))",
        (expression, ids),
    ).fetchall()
    return {int(row[0]): -float(row[1]) for row in rows}


def term_coverage(conn: sqlite3.Connection, terms: tuple[str, ...], rowids: Iterable[int]) -> dict[int, float]:
    """Fraction of ``terms`` that each rowid matches (0..1); unmatched rows are absent."""
    ids = _rowid_json(rowids)
    if not terms or ids == "[]":
        return {}
    hits: dict[int, int] = {}
    for term in terms:
        for row in conn.execute(
            "SELECT rowid FROM lesson_search WHERE lesson_search MATCH ? AND rowid IN (SELECT value FROM json_each(?))",
            (quote_term(term), ids),
        ):
            hits[int(row[0])] = hits.get(int(row[0]), 0) + 1
    return {rowid: count / len(terms) for rowid, count in hits.items()}


@dataclass(frozen=True)
class SearchIndexStatus:
    lesson_versions: int
    indexed_rows: int
    missing_rows: int
    orphaned_rows: int

    @property
    def in_sync(self) -> bool:
        return self.missing_rows == 0 and self.orphaned_rows == 0 and self.indexed_rows == self.lesson_versions


def search_index_status(conn: sqlite3.Connection) -> SearchIndexStatus:
    versions = conn.execute("SELECT count(*) FROM lesson_versions").fetchone()[0]
    indexed = conn.execute("SELECT count(*) FROM lesson_search").fetchone()[0]
    missing = conn.execute(
        "SELECT count(*) FROM lesson_versions AS v WHERE NOT EXISTS "
        "(SELECT 1 FROM lesson_search AS s WHERE s.rowid = v.rowid AND s.lesson_id = v.lesson_id "
        "AND s.version = v.version)"
    ).fetchone()[0]
    orphaned = conn.execute(
        "SELECT count(*) FROM lesson_search AS s WHERE NOT EXISTS "
        "(SELECT 1 FROM lesson_versions AS v WHERE v.rowid = s.rowid AND v.lesson_id = s.lesson_id "
        "AND v.version = s.version)"
    ).fetchone()[0]
    return SearchIndexStatus(int(versions), int(indexed), int(missing), int(orphaned))


def rebuild_search_index(conn: sqlite3.Connection) -> SearchIndexStatus:
    """Drop and re-derive every FTS row from ``lesson_versions`` (atomic)."""
    with transaction(conn):
        conn.execute("DELETE FROM lesson_search")
        conn.execute(SEARCH_BACKFILL_SQL)
        conn.execute("INSERT INTO lesson_search(lesson_search) VALUES ('optimize')")
    return search_index_status(conn)


def check_search_index(conn: sqlite3.Connection) -> None:
    """Run FTS5's own integrity check; raises ``sqlite3.DatabaseError`` on corruption."""
    conn.execute("INSERT INTO lesson_search(lesson_search) VALUES ('integrity-check')")


class SearchIndex:
    """Convenience wrapper for maintenance of the lesson search index."""

    def __init__(self, db: MemoryDatabase) -> None:
        self._db = db

    def status(self) -> SearchIndexStatus:
        with self._db.connection() as conn:
            return search_index_status(conn)

    def rebuild(self) -> SearchIndexStatus:
        with self._db.connection() as conn:
            return rebuild_search_index(conn)

    def check(self) -> None:
        with self._db.connection() as conn:
            check_search_index(conn)


__all__ = [
    "COLUMN_WEIGHTS",
    "SearchIndex",
    "SearchIndexStatus",
    "bm25_scores",
    "check_search_index",
    "rebuild_search_index",
    "search_index_status",
    "term_coverage",
]
