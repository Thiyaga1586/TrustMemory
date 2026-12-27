"""Persistent atomic verification reports and their evidence payloads."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from backend.app.contracts.verification import EvidenceRecord, VerificationReport


class EvidenceStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS reports (
                    verification_id TEXT PRIMARY KEY,
                    report_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS evidence (
                    evidence_id TEXT PRIMARY KEY,
                    verification_id TEXT NOT NULL REFERENCES reports(verification_id),
                    evidence_json TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS evidence_report
                    ON evidence(verification_id);
            """)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def save(self, report: VerificationReport, evidence: list[tuple[EvidenceRecord, dict]]) -> None:
        report = VerificationReport.model_validate(report.model_dump())
        evidence = [
            (EvidenceRecord.model_validate(record.model_dump()), payload) for record, payload in evidence
        ]
        by_id = {record.evidence_id: record for record, _ in evidence}
        if len(by_id) != len(evidence):
            raise ValueError("Evidence IDs must be unique")
        claim_ids = {assessment.claim_id for assessment in report.claim_assessments}
        fixture_ids = {run.fixture_run_id for run in report.fixture_runs}
        for assessment in report.claim_assessments:
            for ref in assessment.evidence_ids:
                if ref not in by_id:
                    raise ValueError("Report references missing evidence")
                if by_id[ref].claim_id != assessment.claim_id:
                    raise ValueError("Evidence reference belongs to a different claim")
        for record, _ in evidence:
            if record.lesson_id != report.lesson_id or record.lesson_version != report.lesson_version:
                raise ValueError("Evidence belongs to a different lesson version")
            if record.claim_id is not None and record.claim_id not in claim_ids:
                raise ValueError("Evidence belongs to an unknown claim")
            if record.fixture_run_id is not None and record.fixture_run_id not in fixture_ids:
                raise ValueError("Evidence belongs to an unknown fixture run")
            if record.is_simulated != report.is_simulated or record.verifier_mode != report.verifier_mode:
                raise ValueError("Evidence simulation mode does not match report")
        # Serialize before opening the write transaction. Nonfinite or malformed
        # payloads cannot claim a successful report or hold a write lock.
        rows = [
            (
                record.evidence_id,
                report.verification_id,
                record.model_dump_json(),
                json.dumps(payload, allow_nan=False, sort_keys=True),
            )
            for record, payload in evidence
        ]
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO reports VALUES (?, ?)", (report.verification_id, report.model_dump_json())
            )
            conn.executemany("INSERT INTO evidence VALUES (?, ?, ?, ?)", rows)

    def get_report(self, verification_id: str) -> VerificationReport | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT report_json FROM reports WHERE verification_id = ?", (verification_id,)
            ).fetchone()
        return VerificationReport.model_validate_json(row[0]) if row else None

    def get_evidence(self, evidence_id: str) -> dict | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT evidence_json, payload_json FROM evidence WHERE evidence_id = ?", (evidence_id,)
            ).fetchone()
        return {"record": json.loads(row[0]), "payload": json.loads(row[1])} if row else None

    def list_evidence(self, verification_id: str) -> list[dict]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT evidence_json, payload_json FROM evidence WHERE verification_id = ? ORDER BY evidence_id",
                (verification_id,),
            ).fetchall()
        return [{"record": json.loads(row[0]), "payload": json.loads(row[1])} for row in rows]
