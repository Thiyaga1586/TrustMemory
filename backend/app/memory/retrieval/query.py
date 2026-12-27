"""Turn free text into a safe FTS5 MATCH expression.

User/agent text is never passed to ``MATCH`` verbatim: FTS5 has its own query syntax
(``AND``/``OR``/``NEAR``, ``column:``, ``*``, ``^``, quotes, parentheses), so raw text could
change the query's meaning or raise a syntax error. Text is reduced to alphanumeric
terms, each emitted as a quoted FTS5 string and OR-ed together; BM25 then rewards
lessons that match more (and rarer) terms.
"""

from __future__ import annotations

import re

MAX_QUERY_TERMS = 32
MIN_TERM_LENGTH = 2
MAX_TERM_LENGTH = 64

# Same notion of a token as FTS5's unicode61 tokenizer: letters and digits; "_" separates.
_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)

STOPWORDS: frozenset[str] = frozenset(
    """
    a an and are as at be but by can do does for from has have how i if in into is it its
    no not of on or our should so than that the their then there these this those to was
    we were what when where which while who why will with without you your
    """.split()
)


def query_terms(text: str, *, max_terms: int = MAX_QUERY_TERMS) -> tuple[str, ...]:
    """Lower-cased, de-duplicated search terms in first-seen order."""
    terms: list[str] = []
    seen: set[str] = set()
    for match in _TOKEN.finditer(text or ""):
        term = match.group(0).lower()
        if len(term) < MIN_TERM_LENGTH or len(term) > MAX_TERM_LENGTH or term in STOPWORDS or term in seen:
            continue
        seen.add(term)
        terms.append(term)
        if len(terms) >= max_terms:
            break
    return tuple(terms)


def quote_term(term: str) -> str:
    """Quote one term as an FTS5 string (terms are alphanumeric, but escape anyway)."""
    return '"' + term.replace('"', '""') + '"'


def match_expression(terms: tuple[str, ...] | list[str]) -> str | None:
    """``"a" OR "b" ...`` or ``None`` when there is nothing to search for."""
    if not terms:
        return None
    return " OR ".join(quote_term(term) for term in terms)


__all__ = ["MAX_QUERY_TERMS", "STOPWORDS", "match_expression", "query_terms", "quote_term"]
