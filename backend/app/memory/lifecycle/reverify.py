"""Serialized explicit re-verification with durable request replay."""

from __future__ import annotations

import sqlite3
from contextlib import closing

from backend.app.contracts.enums import LessonLifecycleStatus
from backend.app.contracts.lessons import LessonRecord
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.db.errors import MemoryConflictError
from backend.app.ports.verifier_port import VerifierPort


def reverify(
    services: MemoryServices,
    verifier: VerifierPort,
    lesson_id: str,
    version: int,
    request_key: str,
    policy_version: str,
) -> LessonRecord:
    """Mark current lesson under review before testing; replay requests by key.

    Dedicated sidecar transaction serializes concurrent requests and records completed
    actions. A crash leaves a noneligible review status; a retry can resume safely.
    """
    with closing(sqlite3.connect(services.db.path + ".reverification.sqlite3", timeout=30)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS rechecks (request_key TEXT PRIMARY KEY, lesson_id TEXT, version INTEGER, policy TEXT, response TEXT)"
        )
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute(
            "SELECT lesson_id,version,policy,response FROM rechecks WHERE request_key=?", (request_key,)
        ).fetchone()
        if prior:
            if tuple(prior[:3]) != (lesson_id, version, policy_version):
                raise MemoryConflictError("Reverification key already used for a different request")
            return LessonRecord.model_validate_json(prior[3])
        lesson = services.lessons.get_lesson(lesson_id)
        if lesson.version != version:
            raise MemoryConflictError("Reverification requires the current lesson version")
        if lesson.lifecycle_status in (LessonLifecycleStatus.DEPRECATED, LessonLifecycleStatus.QUARANTINED):
            raise MemoryConflictError("Deprecated or quarantined lessons require explicit curator action")
        if lesson.lifecycle_status is not LessonLifecycleStatus.NEEDS_REVIEW:
            lesson = services.lifecycle.transition_status(
                lesson_id,
                version,
                LessonLifecycleStatus.NEEDS_REVIEW,
                reason="Independent re-verification requested",
                expected_status=lesson.lifecycle_status,
            )
        report = verifier.verify_lesson(lesson, policy_version)
        result = services.lifecycle.apply_verification_report(report)
        db.execute(
            "INSERT INTO rechecks VALUES (?,?,?,?,?)",
            (request_key, lesson_id, version, policy_version, result.model_dump_json()),
        )
        return result
