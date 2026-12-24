"""Member 2 lesson retrieval: SQLite FTS5 index, BM25 ranking, scope-aware retrieval."""

from .index import (
    COLUMN_WEIGHTS,
    SearchIndex,
    SearchIndexStatus,
    bm25_scores,
    check_search_index,
    rebuild_search_index,
    search_index_status,
    term_coverage,
)
from .query import match_expression, query_terms
from .service import (
    LIFECYCLE_FACTORS,
    STARTER_PACK_TOP_K,
    Exclusion,
    Ranking,
    RetrievalService,
    eligible_statuses,
    task_query_text,
    trust_limitations,
)

__all__ = [
    "COLUMN_WEIGHTS",
    "LIFECYCLE_FACTORS",
    "STARTER_PACK_TOP_K",
    "Exclusion",
    "Ranking",
    "RetrievalService",
    "SearchIndex",
    "SearchIndexStatus",
    "bm25_scores",
    "check_search_index",
    "eligible_statuses",
    "match_expression",
    "query_terms",
    "rebuild_search_index",
    "search_index_status",
    "task_query_text",
    "term_coverage",
    "trust_limitations",
]
