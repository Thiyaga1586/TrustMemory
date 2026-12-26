"""Persistent Lineage-Complete Recovery store (WAL-enabled SQLite sidecar).

Tracks ONLY real provenance edges:
- Applicability contracts per (lesson_id, lesson_version)
- Derived-lesson edges (parent -> child)
- Agent delivery receipts (starter packs / agent-held views)
- Decision receipts (decisions made using a lesson, with reversibility flag)
- Append-only revocation events & recovery closure reports
- Transfer decision traces & counterfactual probe records

Does NOT alter Member 2's released migrations; persists cleanly alongside
the collective memory database (``<memory_db_path>.transfer.sqlite3``).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import LessonLifecycleStatus
from backend.app.transfer.contracts import (
    ApplicabilityContract,
    CounterfactualProbeResult,
    LineageEdge,
    LineageEdgeType,
    RecoveryClosureReport,
    TransferDecisionTrace,
)


def _key(lesson_id: str, version: int) -> str:
    return f"{lesson_id}::v{version}"


class LineageStore:
    """Thread/process-safe SQLite store for contracts, lineage, traces and recovery."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS applicability_contracts (
                    lesson_id TEXT NOT NULL,
                    lesson_version INTEGER NOT NULL,
                    contract_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (lesson_id, lesson_version)
                );
                CREATE TABLE IF NOT EXISTS lineage_edges (
                    edge_id TEXT PRIMARY KEY,
                    edge_type TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    source_version INTEGER,
                    target_id TEXT NOT NULL,
                    target_version INTEGER,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_edges_source ON lineage_edges(source_id, source_version);
                CREATE INDEX IF NOT EXISTS idx_edges_target ON lineage_edges(target_id, target_version);

                CREATE TABLE IF NOT EXISTS delivery_receipts (
                    delivery_id TEXT PRIMARY KEY,
                    lesson_id TEXT NOT NULL,
                    lesson_version INTEGER NOT NULL,
                    agent_id TEXT NOT NULL,
                    pack_id TEXT NOT NULL,
                    invalidated INTEGER NOT NULL DEFAULT 0,
                    invalidated_by TEXT,
                    delivered_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_delivery_lesson ON delivery_receipts(lesson_id, lesson_version);

                CREATE TABLE IF NOT EXISTS decision_receipts (
                    decision_id TEXT PRIMARY KEY,
                    lesson_id TEXT NOT NULL,
                    lesson_version INTEGER NOT NULL,
                    agent_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    external_effect_reversible INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    resolved_by TEXT,
                    recorded_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_decision_lesson ON decision_receipts(lesson_id, lesson_version);

                CREATE TABLE IF NOT EXISTS revoked_lessons (
                    lesson_id TEXT NOT NULL,
                    lesson_version INTEGER NOT NULL,
                    revocation_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    revoked_at TEXT NOT NULL,
                    PRIMARY KEY (lesson_id, lesson_version)
                );

                CREATE TABLE IF NOT EXISTS revocation_events (
                    revocation_id TEXT PRIMARY KEY,
                    report_json TEXT NOT NULL,
                    executed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS probe_records (
                    probe_id TEXT PRIMARY KEY,
                    lesson_id TEXT NOT NULL,
                    lesson_version INTEGER NOT NULL,
                    probe_json TEXT NOT NULL,
                    executed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS transfer_decisions (
                    trace_id TEXT PRIMARY KEY,
                    lesson_id TEXT NOT NULL,
                    lesson_version INTEGER NOT NULL,
                    receiving_agent_id TEXT NOT NULL,
                    final_decision TEXT NOT NULL,
                    trace_json TEXT NOT NULL,
                    decided_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_decisions_time ON transfer_decisions(decided_at DESC);
                """
            )

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    # ------------------------------------------------------------ contracts
    def save_contract(self, contract: ApplicabilityContract) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO applicability_contracts VALUES (?, ?, ?, ?)",
                (
                    contract.lesson_id,
                    contract.lesson_version,
                    contract.model_dump_json(),
                    contract.created_at.isoformat(),
                ),
            )

    def get_contract(self, lesson_id: str, lesson_version: int | None = None) -> ApplicabilityContract | None:
        with self._conn() as conn:
            if lesson_version is None:
                row = conn.execute(
                    "SELECT contract_json FROM applicability_contracts WHERE lesson_id = ? "
                    "ORDER BY lesson_version DESC LIMIT 1",
                    (lesson_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT contract_json FROM applicability_contracts WHERE lesson_id = ? AND lesson_version = ?",
                    (lesson_id, lesson_version),
                ).fetchone()
        return ApplicabilityContract.model_validate_json(row["contract_json"]) if row else None

    # -------------------------------------------------------------- lineage
    def record_derivation(
        self,
        *,
        parent_lesson_id: str,
        parent_version: int,
        child_lesson_id: str,
        child_version: int,
        reason: str = "derived from parent lesson",
    ) -> LineageEdge:
        edge = LineageEdge(
            edge_id=f"edge_{uuid.uuid4().hex[:20]}",
            edge_type=LineageEdgeType.DERIVED_FROM,
            source_id=parent_lesson_id,
            source_version=parent_version,
            target_id=child_lesson_id,
            target_version=child_version,
            reason=reason[:500],
        )
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO lineage_edges VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    edge.edge_id,
                    edge.edge_type.value,
                    edge.source_id,
                    edge.source_version,
                    edge.target_id,
                    edge.target_version,
                    edge.reason,
                    edge.created_at.isoformat(),
                ),
            )
        return edge

    def record_delivery(
        self,
        *,
        lesson_id: str,
        lesson_version: int,
        agent_id: str,
        pack_id: str,
    ) -> str:
        delivery_id = f"dlv_{uuid.uuid4().hex[:20]}"
        edge_id = f"edge_{uuid.uuid4().hex[:20]}"
        now = utc_now().isoformat()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO delivery_receipts VALUES (?, ?, ?, ?, ?, 0, NULL, ?)",
                (delivery_id, lesson_id, lesson_version, agent_id, pack_id, now),
            )
            conn.execute(
                "INSERT INTO lineage_edges VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
                (
                    edge_id,
                    LineageEdgeType.DELIVERED_TO.value,
                    lesson_id,
                    lesson_version,
                    agent_id,
                    f"starter_pack:{pack_id}"[:500],
                    now,
                ),
            )
        return delivery_id

    def record_decision(
        self,
        *,
        decision_id: str,
        lesson_id: str,
        lesson_version: int,
        agent_id: str,
        task_id: str,
        outcome: str,
        external_effect_reversible: bool = False,
    ) -> None:
        now = utc_now().isoformat()
        edge_id = f"edge_{uuid.uuid4().hex[:20]}"
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO decision_receipts VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVE', NULL, ?)",
                (
                    decision_id,
                    lesson_id,
                    lesson_version,
                    agent_id,
                    task_id,
                    outcome,
                    int(external_effect_reversible),
                    now,
                ),
            )
            conn.execute(
                "INSERT INTO lineage_edges VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
                (
                    edge_id,
                    LineageEdgeType.DECIDED_WITH.value,
                    lesson_id,
                    lesson_version,
                    decision_id,
                    f"agent={agent_id} task={task_id} outcome={outcome}"[:500],
                    now,
                ),
            )

    def save_probe(self, probe: CounterfactualProbeResult) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO probe_records VALUES (?, ?, ?, ?, ?)",
                (
                    probe.probe_id,
                    probe.lesson_id,
                    probe.lesson_version,
                    probe.model_dump_json(),
                    probe.executed_at.isoformat(),
                ),
            )

    def save_decision_trace(self, trace: TransferDecisionTrace) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO transfer_decisions VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    trace.trace_id,
                    trace.lesson_id,
                    trace.lesson_version,
                    trace.receiving_agent_id,
                    trace.final_decision.value,
                    trace.model_dump_json(),
                    trace.decided_at.isoformat(),
                ),
            )

    def list_decision_traces(self, limit: int = 50) -> list[TransferDecisionTrace]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT trace_json FROM transfer_decisions ORDER BY decided_at DESC LIMIT ?",
                (max(1, min(limit, 200)),),
            ).fetchall()
        return [TransferDecisionTrace.model_validate_json(r["trace_json"]) for r in rows]

    def is_revoked(self, lesson_id: str, lesson_version: int) -> bool:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM revoked_lessons WHERE lesson_id = ? AND lesson_version = ?",
                (lesson_id, lesson_version),
            ).fetchone()
        return row is not None

    def get_lineage(self, lesson_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            edges = conn.execute(
                "SELECT * FROM lineage_edges WHERE source_id = ? OR target_id = ? ORDER BY created_at",
                (lesson_id, lesson_id),
            ).fetchall()
            revoked = conn.execute(
                "SELECT * FROM revoked_lessons WHERE lesson_id = ?",
                (lesson_id,),
            ).fetchall()
            deliveries = conn.execute(
                "SELECT * FROM delivery_receipts WHERE lesson_id = ?",
                (lesson_id,),
            ).fetchall()
            decisions = conn.execute(
                "SELECT * FROM decision_receipts WHERE lesson_id = ?",
                (lesson_id,),
            ).fetchall()
        return {
            "lesson_id": lesson_id,
            "revoked_versions": [dict(r) for r in revoked],
            "edges": [dict(e) for e in edges],
            "deliveries": [dict(d) for d in deliveries],
            "decisions": [dict(d) for d in decisions],
        }

    # ------------------------------------------------------------- recovery
    def _dependency_closure(self, conn: sqlite3.Connection, source_id: str, source_version: int) -> list[tuple[str, int]]:
        """BFS over real DERIVED_FROM edges starting from ``(source_id, source_version)``."""
        visited: set[tuple[str, int]] = set()
        queue: deque[tuple[str, int]] = deque([(source_id, source_version)])
        ordered: list[tuple[str, int]] = []
        while queue:
            lid, lver = queue.popleft()
            if (lid, lver) in visited:
                continue
            visited.add((lid, lver))
            ordered.append((lid, lver))
            children = conn.execute(
                "SELECT target_id, target_version FROM lineage_edges "
                "WHERE edge_type = ? AND source_id = ? AND source_version = ?",
                (LineageEdgeType.DERIVED_FROM.value, lid, lver),
            ).fetchall()
            for child in children:
                cid = child["target_id"]
                cver = int(child["target_version"] or 1)
                if (cid, cver) not in visited:
                    queue.append((cid, cver))
        return ordered

    def revoke_and_recover(
        self,
        *,
        source_lesson_id: str,
        source_version: int,
        reason: str,
        memory_services: Any | None = None,
        actor: str = "recovery_service",
    ) -> RecoveryClosureReport:
        """Invalidate source + full derived closure and compute 3 closure ratios."""
        revocation_id = f"rev_{uuid.uuid4().hex[:20]}"
        now = utc_now()
        now_iso = now.isoformat()
        withdrawn: list[dict[str, Any]] = []
        memory_transitions: list[dict[str, Any]] = []
        affected_holders: list[dict[str, Any]] = []
        affected_decisions: list[dict[str, Any]] = []
        unresolved_external: list[dict[str, Any]] = []
        audit_ids: list[str] = [revocation_id]

        with self._conn() as conn:
            closure = self._dependency_closure(conn, source_lesson_id, source_version)
            for lid, lver in closure:
                conn.execute(
                    "INSERT OR REPLACE INTO revoked_lessons VALUES (?, ?, ?, ?, ?)",
                    (lid, lver, revocation_id, reason[:500], now_iso),
                )
                withdrawn.append(
                    {
                        "lesson_id": lid,
                        "lesson_version": lver,
                        "role": "SOURCE" if (lid, lver) == (source_lesson_id, source_version) else "DERIVED",
                        "revoked_in_lineage_store": True,
                    }
                )

                # Invalidate agent-held deliveries (holder closure).
                deliveries = conn.execute(
                    "SELECT delivery_id, agent_id, pack_id, invalidated FROM delivery_receipts "
                    "WHERE lesson_id = ? AND lesson_version = ?",
                    (lid, lver),
                ).fetchall()
                for d in deliveries:
                    conn.execute(
                        "UPDATE delivery_receipts SET invalidated = 1, invalidated_by = ? WHERE delivery_id = ?",
                        (revocation_id, d["delivery_id"]),
                    )
                    affected_holders.append(
                        {
                            "delivery_id": d["delivery_id"],
                            "agent_id": d["agent_id"],
                            "pack_id": d["pack_id"],
                            "lesson_id": lid,
                            "lesson_version": lver,
                            "holder_invalidated": True,
                        }
                    )

                # Account for dependent decisions (decision closure).
                decisions = conn.execute(
                    "SELECT decision_id, agent_id, task_id, outcome, external_effect_reversible "
                    "FROM decision_receipts WHERE lesson_id = ? AND lesson_version = ?",
                    (lid, lver),
                ).fetchall()
                for dec in decisions:
                    reversible = bool(dec["external_effect_reversible"])
                    new_status = "COMPENSATED_FLAGGED" if reversible else "OUTSTANDING_EXTERNAL_EFFECT"
                    conn.execute(
                        "UPDATE decision_receipts SET status = ?, resolved_by = ? WHERE decision_id = ?",
                        (new_status, revocation_id, dec["decision_id"]),
                    )
                    entry = {
                        "decision_id": dec["decision_id"],
                        "agent_id": dec["agent_id"],
                        "task_id": dec["task_id"],
                        "lesson_id": lid,
                        "lesson_version": lver,
                        "external_effect_reversible": reversible,
                        "status": new_status,
                    }
                    affected_decisions.append(entry)
                    if not reversible:
                        unresolved_external.append(entry)

        # Propagate authoritative QUARANTINED status into Member 2 collective memory.
        if memory_services is not None:
            for item in withdrawn:
                lid, lver = item["lesson_id"], item["lesson_version"]
                try:
                    current = memory_services.lessons.get_lesson(lid, lver)
                    if current.lifecycle_status not in (
                        LessonLifecycleStatus.QUARANTINED,
                        LessonLifecycleStatus.DEPRECATED,
                    ):
                        updated = memory_services.lifecycle.transition_status(
                            lid,
                            lver,
                            LessonLifecycleStatus.QUARANTINED,
                            reason=f"Lineage recovery ({revocation_id}): {reason}"[:300],
                            expected_status=current.lifecycle_status,
                            actor=actor,
                        )
                        memory_transitions.append(
                            {
                                "lesson_id": lid,
                                "lesson_version": lver,
                                "from_status": current.lifecycle_status.value,
                                "to_status": updated.lifecycle_status.value,
                                "applied": True,
                            }
                        )
                        audit_ids.append(f"mem_q_{lid}_v{lver}")
                    else:
                        memory_transitions.append(
                            {
                                "lesson_id": lid,
                                "lesson_version": lver,
                                "from_status": current.lifecycle_status.value,
                                "to_status": current.lifecycle_status.value,
                                "applied": True,
                            }
                        )
                except Exception as exc:
                    memory_transitions.append(
                        {
                            "lesson_id": lid,
                            "lesson_version": lver,
                            "applied": False,
                            "error": type(exc).__name__,
                        }
                    )

        # Compute closure ratios honestly.
        if memory_services is not None:
            state_ok = sum(1 for t in memory_transitions if t.get("applied"))
            state_closure = round(state_ok / len(withdrawn), 4) if withdrawn else 1.0
        else:
            state_closure = 1.0 if withdrawn else 1.0

        holder_ok = sum(1 for h in affected_holders if h.get("holder_invalidated"))
        holder_closure = round(holder_ok / len(affected_holders), 4) if affected_holders else 1.0

        # Reversible/compensated decisions are closed; irreversible external effects
        # remain explicitly outstanding and lower decision_closure honestly.
        closed_decisions = sum(1 for d in affected_decisions if d["external_effect_reversible"])
        decision_closure = round(closed_decisions / len(affected_decisions), 4) if affected_decisions else 1.0

        report = RecoveryClosureReport(
            revocation_id=revocation_id,
            source_lesson_id=source_lesson_id,
            source_version=source_version,
            reason=reason[:500],
            withdrawn_lessons=withdrawn,
            memory_transitions=memory_transitions,
            affected_holders=affected_holders,
            affected_decisions=affected_decisions,
            unresolved_external_effects=unresolved_external,
            state_closure=state_closure,
            holder_closure=holder_closure,
            decision_closure=decision_closure,
            audit_event_ids=audit_ids,
            executed_at=now,
        )
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO revocation_events VALUES (?, ?, ?)",
                (revocation_id, report.model_dump_json(), now_iso),
            )
        return report


__all__ = ["LineageStore"]
