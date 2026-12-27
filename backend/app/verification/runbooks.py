"""Curated local reference material with content-addressed metadata."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from backend.app.adapters.verification.exceptions import verification_validation
from backend.app.contracts.enums import ActionName, FaultType
from backend.app.contracts.verification import RunbookReference


@dataclass(frozen=True)
class Runbook:
    reference: RunbookReference
    fault: FaultType
    action: ActionName
    guidance: str
    cautions: str


def _book(name: str, fault: FaultType, action: ActionName, guidance: str, cautions: str) -> Runbook:
    contents = {"fault": fault.value, "action": action.value, "guidance": guidance, "cautions": cautions}
    digest = hashlib.sha256(json.dumps(contents, sort_keys=True).encode()).hexdigest()
    reference = RunbookReference(
        runbook_id=f"runbook_sqlite_{name}",
        title=f"SQLite {name.replace('_', ' ').title()} Runbook",
        issuer="TrustMemory Curated References",
        version="1.0",
        canonical_reference=f"trustmemory://runbooks/sqlite/{name}@1.0",
        description=guidance,
        content_hash=digest,
    )
    return Runbook(reference, fault, action, guidance, cautions)


BOOKS = {
    book.reference.runbook_id: book
    for book in [
        _book(
            "index",
            FaultType.SLOW_QUERY,
            ActionName.CREATE_INDEX,
            "Evaluate an index on the actual selective lookup columns and compare results and access plans.",
            "Index maintenance adds write cost. A low-selectivity or already indexed query may not benefit.",
        ),
        _book(
            "statistics",
            FaultType.STALE_STATISTICS,
            ActionName.ANALYZE_TABLE,
            "Refresh stale query planner statistics with ANALYZE and measure its actual effect.",
            "Successful ANALYZE does not imply every query becomes faster.",
        ),
        _book(
            "locking",
            FaultType.LOCK_CONTENTION,
            ActionName.RETRY_WITH_BACKOFF,
            "Retry transient database locks with bounded exponential backoff and a deadline.",
            "A permanent lock or a nonretryable error must terminate safely.",
        ),
        _book(
            "cache",
            FaultType.REPEATED_SAFE_READS,
            ActionName.CACHE_READ_QUERY,
            "Cache registered safe read queries with a TTL and invalidate when controlled writes change results.",
            "A cached answer is unsafe if parameters or database identity differ or writes remain undetected.",
        ),
    ]
}


class RunbookRegistry:
    def list(self) -> list[RunbookReference]:
        return [book.reference for book in BOOKS.values()]

    def resolve(self, reference: RunbookReference) -> Runbook:
        book = BOOKS.get(reference.runbook_id)
        if book is None or book.reference != reference:
            raise verification_validation(
                "Runbook reference does not match a registered ID, version and content hash."
            )
        return book
