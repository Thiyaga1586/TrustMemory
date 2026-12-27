"""Build and evaluate Verified Applicability Contracts.

Key invariants:
- Never fabricate unmeasured environment fields; missing values stay ``'unknown'``.
- ``'unknown'`` never acts as a wildcard match — it yields ``PROBE_REQUIRED`` or ``ABSTAIN``.
- Correctness support is separated from performance support.
- High textual/semantic similarity can never override a scope mismatch or contraindication.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from backend.app.contracts.enums import ClaimType, ClaimVerdict, LessonLifecycleStatus
from backend.app.contracts.lessons import LessonRecord
from backend.app.contracts.tasks import TaskContext
from backend.app.contracts.verification import VerificationReport
from backend.app.transfer.contracts import (
    ApplicabilityContract,
    ContractEvidenceSummary,
    ContractScope,
    TransferDecision,
)

ELIGIBLE_STATUSES = frozenset({LessonLifecycleStatus.VERIFIED, LessonLifecycleStatus.CONDITIONAL})


def task_fingerprint(task: TaskContext) -> str:
    """Deterministic fingerprint of the receiving task's operational environment."""
    payload = {
        "engine": task.database_engine.value.lower(),
        "version": task.database_version,
        "fixture_id": task.fixture_id,
        "fault_type": task.fault_type.value,
        "workload": task.workload_profile.value.lower(),
        "query_template_id": task.query_template_id,
        "table_ids": sorted(task.table_ids),
        "row_count_band": task.row_count_band.value,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:24]


def _schema_fingerprint(table_ids: list[str], query_template_id: str, fixture_checksum: str) -> str:
    if fixture_checksum == "unknown" and not table_ids:
        return "unknown"
    payload = {"tables": sorted(table_ids), "query": query_template_id, "fixture_checksum": fixture_checksum}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:24]


def _read_write_profile(workload_value: str) -> str:
    lower = workload_value.lower()
    if lower == "read_heavy":
        return "read_dominant"
    if lower == "write_heavy":
        return "write_intensive"
    if lower == "mixed":
        return "balanced_read_write"
    return "unknown"


def build_applicability_contract(
    lesson: LessonRecord,
    report: VerificationReport,
    evidence_rows: list[dict[str, Any]] | None = None,
    *,
    source_lineage_root: str | None = None,
) -> ApplicabilityContract:
    """Construct a machine-readable applicability contract from real evidence."""
    draft = lesson.draft
    rows = evidence_rows or []
    sandbox_payloads = [
        item["payload"]
        for item in rows
        if isinstance(item, dict)
        and isinstance(item.get("record"), dict)
        and item["record"].get("evidence_type") == "SANDBOX_RUN"
        and isinstance(item.get("payload"), dict)
    ]

    # Select the source target fixture deterministically (EvidenceStore sorts by random UUID).
    target_fixture_id = draft.action.fixture_id
    primary_payload = next(
        (p for p in sandbox_payloads if p.get("fixture", {}).get("fixture_id") == target_fixture_id),
        sandbox_payloads[0] if sandbox_payloads else {},
    )
    primary_fixture = primary_payload.get("fixture", {}) if isinstance(primary_payload, dict) else {}
    engine_val = draft.scope.database_engine.value.lower()
    engine_ver = str(primary_fixture.get("sqlite_version") or "unknown")
    fixture_id = str(primary_fixture.get("fixture_id") or draft.action.fixture_id or "unknown")
    fixture_checksum = str(primary_fixture.get("checksum") or "unknown")
    fixture_profile = str(primary_fixture.get("profile") or "unknown")
    workload_val = draft.scope.workload_profile.value.lower()
    table_id = str(getattr(draft.action, "table_id", "unknown"))
    if table_id == "unknown" and primary_fixture.get("table_ids"):
        table_id = str(primary_fixture["table_ids"][0])
    query_shape = str(getattr(draft.action, "query_template_id", None) or draft.scope.query_pattern or "unknown")
    if query_shape.startswith("fixture query template "):
        query_shape = query_shape[len("fixture query template ") :]

    baseline_obs: list[dict[str, Any]] = []
    candidate_obs: list[dict[str, Any]] = []
    write_ratios: list[float] = []
    repetitions = 0
    correct_flags: list[bool] = []
    conclusive_flags: list[bool] = []
    improved_flags: list[bool] = []
    plan_changed_flags: list[bool] = []
    stats_changed_flags: list[bool] = []

    for payload in sandbox_payloads:
        metrics = payload.get("metrics") or {}
        fid = payload.get("fixture", {}).get("fixture_id", "unknown")
        if isinstance(payload.get("baseline"), dict):
            b = payload["baseline"]
            samples = b.get("samples_ms") or []
            repetitions = max(repetitions, len(samples))
            baseline_obs.append(
                {
                    "fixture_id": fid,
                    "median_ms": b.get("median_ms"),
                    "plan": b.get("plan"),
                    "row_count": b.get("row_count"),
                }
            )
        if isinstance(payload.get("candidate"), dict):
            cand = payload["candidate"]
            candidate_obs.append(
                {
                    "fixture_id": fid,
                    "median_ms": cand.get("median_ms"),
                    "plan": cand.get("plan"),
                    "row_count": cand.get("row_count"),
                }
            )
        if "correct" in metrics:
            correct_flags.append(metrics["correct"] == 1)
        if "performance_conclusive" in metrics:
            conclusive_flags.append(metrics["performance_conclusive"] == 1)
        if "improved" in metrics:
            improved_flags.append(metrics["improved"] == 1)
        if "plan_changed" in metrics:
            plan_changed_flags.append(metrics["plan_changed"] == 1)
        if "stats_changed" in metrics:
            stats_changed_flags.append(metrics["stats_changed"] == 1)
        if "write_overhead_ratio" in metrics and isinstance(metrics["write_overhead_ratio"], (int, float)):
            write_ratios.append(float(metrics["write_overhead_ratio"]))

    max_write_ratio = round(max(write_ratios), 4) if write_ratios else None
    correctness_verified = bool(correct_flags) and all(correct_flags)
    performance_conclusive = bool(conclusive_flags) and all(conclusive_flags)
    performance_improved = bool(improved_flags) and all(improved_flags)

    verdict_by_id = {a.claim_id: a.verdict for a in report.claim_assessments}
    supported_claims: list[str] = []
    unsupported_claims: list[str] = []
    contraindications: list[str] = list(draft.avoid_when) + list(draft.scope.avoid_conditions)
    for claim in draft.claims:
        v = verdict_by_id.get(claim.claim_id)
        if v is ClaimVerdict.SUPPORTED:
            supported_claims.append(f"{claim.claim_id}:{claim.claim_type.value}")
        else:
            unsupported_claims.append(f"{claim.claim_id}:{claim.claim_type.value}:{v.value if v else 'MISSING'}")
            if v is ClaimVerdict.CONTRADICTED and claim.claim_type is ClaimType.PERFORMANCE:
                contraindications.append("performance_claim_contradicted")

    if draft.action.action_id.value == "create_index" and workload_val == "read_heavy":
        if "workload_is_write_heavy" not in contraindications:
            contraindications.append("workload_is_write_heavy")
    if max_write_ratio is not None and max_write_ratio > 1.10 and draft.action.action_id.value == "create_index":
        contraindications.append(f"write_overhead_ratio_exceeds_write_heavy_budget:{max_write_ratio}")
    if plan_changed_flags and not any(plan_changed_flags):
        contraindications.append("query_plan_unchanged_in_verified_fixture")

    preconditions = [
        f"engine={engine_val}",
        f"engine_version={engine_ver}",
        f"workload_type={workload_val}",
        f"table={table_id}",
        f"query_shape={query_shape}",
        f"table_size_band={draft.scope.table_size_band.value}",
    ]
    preconditions.extend(c for c in draft.preconditions if c not in preconditions)

    scope = ContractScope(
        engine=engine_val,
        engine_version=engine_ver,
        fixture_id=fixture_id,
        fixture_checksum=fixture_checksum,
        fixture_profile=fixture_profile,
        table=table_id,
        query_shape=query_shape,
        workload_type=workload_val,
        read_write_profile=_read_write_profile(workload_val),
        table_size_band=draft.scope.table_size_band.value,
        schema_fingerprint=_schema_fingerprint(
            primary_fixture.get("table_ids", [table_id] if table_id != "unknown" else []),
            query_shape,
            fixture_checksum,
        ),
    )

    evidence_summary = ContractEvidenceSummary(
        baseline_observations=baseline_obs[:20],
        candidate_observations=candidate_obs[:20],
        repetitions=repetitions,
        measurement_method="paired_disposable_sqlite_iqr" if sandbox_payloads else "unmeasured",
        correctness_verified=correctness_verified,
        performance_conclusive=performance_conclusive,
        performance_improved=performance_improved,
        plan_changed=(any(plan_changed_flags) if plan_changed_flags else None),
        stats_changed=(any(stats_changed_flags) if stats_changed_flags else None),
        max_write_overhead_ratio=max_write_ratio,
    )

    return ApplicabilityContract(
        lesson_id=lesson.lesson_id,
        lesson_version=lesson.version,
        action_type=draft.action.action_id.value,
        validated_scope=scope,
        preconditions=preconditions[:20],
        contraindications=contraindications[:20],
        supported_claims=supported_claims[:20],
        unsupported_claims=unsupported_claims[:20],
        evidence=evidence_summary,
        verification_report_id=report.verification_id,
        verifier_version=report.verifier_version,
        is_simulated=report.is_simulated,
        source_agent_id=draft.provenance.source_agent_id,
        source_lineage_root=source_lineage_root or draft.provenance.source_run_id,
    )


def evaluate_applicability(
    contract: ApplicabilityContract | None,
    task: TaskContext,
    *,
    lifecycle_status: LessonLifecycleStatus,
    is_revoked: bool = False,
    require_performance_claim: bool = False,
    probe_eligible: bool = True,
) -> tuple[TransferDecision, list[str], list[str], list[str], str]:
    """Deterministically evaluate ``DIRECT_TRANSFER`` / ``PROBE_REQUIRED`` / ``ABSTAIN``.

    Missing contracts or unknown preconditions NEVER act as wildcards.
    """
    matched: list[str] = []
    mismatched: list[str] = []
    unknown: list[str] = []

    if is_revoked:
        return (
            TransferDecision.ABSTAIN,
            matched,
            ["lesson_revoked"],
            unknown,
            "Lesson or an ancestor source has been revoked; zombie transfer blocked.",
        )

    if lifecycle_status not in ELIGIBLE_STATUSES:
        return (
            TransferDecision.ABSTAIN,
            matched,
            [f"lifecycle_status={lifecycle_status.value}"],
            unknown,
            f"Lesson lifecycle status {lifecycle_status.value} is not eligible for transfer.",
        )

    if contract is None:
        return (
            TransferDecision.ABSTAIN,
            matched,
            [],
            ["applicability_contract=missing"],
            "No applicability contract is attached; uncontracted lessons are not treated as universally applicable.",
        )

    if any(u.endswith(":CONTRADICTED") for u in contract.unsupported_claims):
        return (
            TransferDecision.ABSTAIN,
            matched,
            ["contradicted_claim_in_contract"],
            unknown,
            "Contract records a contradicted claim; refusing transfer.",
        )

    if require_performance_claim and (
        not contract.evidence.performance_improved
        or not any(claim.endswith(":PERFORMANCE") for claim in contract.supported_claims)
    ):
        return (
            TransferDecision.ABSTAIN,
            matched,
            ["performance_claim_not_verified"],
            unknown,
            "Lesson has no verified performance improvement claim; correctness support alone does not justify optimization transfer.",
        )

    scope = contract.validated_scope
    task_engine = task.database_engine.value.lower()
    task_workload = task.workload_profile.value.lower()

    # 1. Hard engine check (cannot probe across engines).
    if scope.engine == "unknown":
        unknown.append("engine=unknown")
    elif scope.engine != task_engine:
        mismatched.append(f"engine:{scope.engine}!={task_engine}")
    else:
        matched.append(f"engine={task_engine}")

    # 2. Hard table check.
    if scope.table == "unknown":
        unknown.append("table=unknown")
    elif scope.table not in task.table_ids:
        mismatched.append(f"table:{scope.table}_not_in_{sorted(task.table_ids)}")
    else:
        matched.append(f"table={scope.table}")

    # 3. Hard query shape check.
    if scope.query_shape == "unknown":
        unknown.append("query_shape=unknown")
    elif scope.query_shape != task.query_template_id:
        mismatched.append(f"query_shape:{scope.query_shape}!={task.query_template_id}")
    else:
        matched.append(f"query_shape={task.query_template_id}")

    # 4. Workload / contraindication check (write-heavy vs read-heavy near-miss!).
    if scope.workload_type == "unknown":
        unknown.append("workload_type=unknown")
    elif scope.workload_type != task_workload:
        mismatched.append(f"workload_type:{scope.workload_type}!={task_workload}")
    else:
        matched.append(f"workload_type={task_workload}")

    if task_workload == "write_heavy" and "workload_is_write_heavy" in contract.contraindications:
        mismatched.append("contraindication:workload_is_write_heavy")

    # 5. Table size band check.
    if scope.table_size_band == "unknown":
        unknown.append("table_size_band=unknown")
    elif scope.table_size_band != task.row_count_band.value:
        mismatched.append(f"table_size_band:{scope.table_size_band}!={task.row_count_band.value}")
    else:
        matched.append(f"table_size_band={task.row_count_band.value}")

    # 6. Soft / probeable envelope differences: engine_version & fixture_id.
    probeable_unknowns: list[str] = []
    if scope.engine_version == "unknown":
        unknown.append("engine_version=unknown")
        probeable_unknowns.append("engine_version=unknown")
    elif scope.engine_version != task.database_version:
        unknown.append(f"engine_version_diff:{scope.engine_version}!={task.database_version}")
        probeable_unknowns.append(f"engine_version_diff:{scope.engine_version}!={task.database_version}")
    else:
        matched.append(f"engine_version={task.database_version}")

    if scope.fixture_id == "unknown":
        unknown.append("fixture_id=unknown")
        probeable_unknowns.append("fixture_id=unknown")
    elif scope.fixture_id != task.fixture_id:
        unknown.append(f"fixture_diff:{scope.fixture_id}!={task.fixture_id}")
        probeable_unknowns.append(f"fixture_diff:{scope.fixture_id}!={task.fixture_id}")
    else:
        matched.append(f"fixture_id={task.fixture_id}")

    # Hard incompatibilities -> ABSTAIN immediately.
    if mismatched:
        return (
            TransferDecision.ABSTAIN,
            matched,
            mismatched,
            unknown,
            f"Hard applicability mismatch or contraindication: {', '.join(mismatched)}.",
        )

    # Uncertain / out-of-envelope conditions -> PROBE_REQUIRED (never silent wildcard!).
    if unknown:
        if probe_eligible and set(unknown) == set(probeable_unknowns):
            return (
                TransferDecision.PROBE_REQUIRED,
                matched,
                mismatched,
                unknown,
                f"Core compatibility holds, but unverified envelope conditions require an isolated counterfactual probe: {', '.join(unknown)}.",
            )
        if probe_eligible:
            return (
                TransferDecision.PROBE_REQUIRED,
                matched,
                mismatched,
                unknown,
                f"Unknown preconditions prevent direct transfer; isolated probe required: {', '.join(unknown)}.",
            )
        return (
            TransferDecision.ABSTAIN,
            matched,
            mismatched,
            unknown,
            f"Unknown preconditions and probing disabled: {', '.join(unknown)}.",
        )

    # All required preconditions matched & evidence valid -> DIRECT_TRANSFER.
    return (
        TransferDecision.DIRECT_TRANSFER,
        matched,
        mismatched,
        unknown,
        "All applicability preconditions and verified evidence envelope match the receiving task.",
    )


__all__ = ["build_applicability_contract", "evaluate_applicability", "task_fingerprint"]
