"""Provenance storage (content-addressed, deduplicated).

A provenance row is a *pointer to evidence* (agent/run/task/trace IDs), never episode
content, so sharing one row between a private episode and a lesson derived from the
same run does not leak private memory.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from backend.app.contracts.provenance import Provenance
from backend.app.memory.db import MemoryCorruptionError, content_hash, from_db_timestamp, to_db_timestamp


def provenance_id_for(prov: Provenance) -> str:
    return f"prov_{content_hash(prov)}"


def upsert_provenance(conn: sqlite3.Connection, prov: Provenance, *, recorded_at: datetime) -> str:
    """Store ``prov`` once; return its stable content-addressed ID."""
    digest = content_hash(prov)
    row = conn.execute("SELECT provenance_id FROM provenance WHERE content_hash = ?", (digest,)).fetchone()
    if row is not None:
        return str(row["provenance_id"])
    provenance_id = f"prov_{digest}"
    conn.execute(
        """
        INSERT INTO provenance(
            provenance_id, source_agent_id, source_run_id, source_task_id, source_type, source_reference,
            prompt_version, provider, model_id, execution_trace_reference, source_created_at,
            content_hash, schema_version, recorded_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            provenance_id,
            prov.source_agent_id,
            prov.source_run_id,
            prov.source_task_id,
            prov.source_type.value,
            prov.source_reference,
            prov.prompt_version,
            prov.provider,
            prov.model_id,
            prov.execution_trace_reference,
            to_db_timestamp(prov.created_at),
            digest,
            prov.schema_version,
            to_db_timestamp(recorded_at),
        ),
    )
    return provenance_id


def load_provenance(conn: sqlite3.Connection, provenance_id: str) -> Provenance:
    """Rebuild the ``Provenance`` contract from its normalised row and verify its hash."""
    row = conn.execute("SELECT * FROM provenance WHERE provenance_id = ?", (provenance_id,)).fetchone()
    if row is None:
        raise MemoryCorruptionError("Stored record references missing provenance.")
    try:
        prov = Provenance(
            schema_version=row["schema_version"],
            source_agent_id=row["source_agent_id"],
            source_run_id=row["source_run_id"],
            source_task_id=row["source_task_id"],
            source_type=row["source_type"],
            source_reference=row["source_reference"],
            created_at=from_db_timestamp(row["source_created_at"]),
            prompt_version=row["prompt_version"],
            provider=row["provider"],
            model_id=row["model_id"],
            execution_trace_reference=row["execution_trace_reference"],
        )
    except ValueError:
        raise MemoryCorruptionError("Stored provenance no longer satisfies the shared contract.") from None
    if content_hash(prov) != row["content_hash"]:
        raise MemoryCorruptionError("Stored provenance does not match its content hash.")
    return prov


__all__ = ["load_provenance", "provenance_id_for", "upsert_provenance"]
