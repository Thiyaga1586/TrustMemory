"""Member 3 independent SQLite verification service."""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from pathlib import Path

from backend.app.adapters.verification.exceptions import verification_unavailable, verification_validation
from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import (
    ActionName,
    ClaimVerdict,
    DatabaseEngine,
    EvidenceType,
    FaultType,
    LessonLifecycleStatus,
    LifecycleRecommendation,
    ProviderMode,
    ToolExecutionStatus,
    WorkloadProfile,
)
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.tasks import TaskContext
from backend.app.contracts.verification import (
    ClaimAssessment,
    EvidenceRecord,
    FixtureRun,
    RunbookClaimComparison,
    RunbookReference,
    RunbookVerificationResult,
    VerdictRecommendation,
    VerificationReport,
)
from backend.app.domain.scope import check_lesson_scope, registered_conditions_match
from backend.app.ports.base import DependencyDescriptor

from .claims import claim_metric
from .evidence import EvidenceStore
from .fixtures import COLUMNS, QUERY_ID, TABLE, get_fixture, holdout_for
from .policy import POLICY_VERSION, recommend
from .runbooks import Runbook, RunbookRegistry
from .sandbox import Sandbox

VERIFIER_VERSION = "sqlite-verifier-1.0.0"
EMPIRICAL_EVIDENCE = {EvidenceType.SANDBOX_RUN, EvidenceType.FIXTURE_OBSERVATION, EvidenceType.TOOL_RESULT}
SCOPE_EVIDENCE = {EvidenceType.SCHEMA_VALIDATION, EvidenceType.EXECUTION_TRACE}
FAULT_ACTION = {
    FaultType.SLOW_QUERY: ActionName.CREATE_INDEX,
    FaultType.STALE_STATISTICS: ActionName.ANALYZE_TABLE,
    FaultType.LOCK_CONTENTION: ActionName.RETRY_WITH_BACKOFF,
    FaultType.REPEATED_SAFE_READS: ActionName.CACHE_READ_QUERY,
}


def _target_allowed(draft: LessonDraft) -> bool:
    action = draft.action
    return (
        action.database_engine is DatabaseEngine.SQLITE
        and getattr(action, "table_id", TABLE) == TABLE
        and set(getattr(action, "column_ids", [])).issubset(COLUMNS)
        and getattr(action, "query_template_id", QUERY_ID) == QUERY_ID
    )


def _measured_value(metric: str, experiment: dict, workload: WorkloadProfile) -> float | None:
    """Interpret only conclusive, complete observations from the real harness."""
    if experiment["status"] not in (ToolExecutionStatus.COMPLETED.value, ToolExecutionStatus.FAILED.value):
        return None
    metrics = experiment.get("metrics", {})
    if metric == "improved" and metrics.get("performance_conclusive") == 0:
        return None
    if metric == "worsened":
        if metrics.get("improved") == 1 and metrics.get("performance_conclusive", 1) == 1:
            return 0
        if metrics.get("performance_conclusive") == 1 and metrics.get("speedup", 1) < 0.85:
            return 1
        return None
    if metric == "incorrect":
        return 1 - metrics["correct"] if metrics.get("correct") in (0, 1) else None
    if metric == "safe":
        if metrics.get("correct") not in (0, 1) or metrics.get("action_success") not in (0, 1):
            return None
        if "write_overhead_ratio" in metrics:
            limit = 1.10 if workload is WorkloadProfile.WRITE_HEAVY else 1.5
            return float(
                metrics["correct"] == 1
                and metrics["action_success"] == 1
                and metrics["write_overhead_ratio"] <= limit
            )
        return float(metrics["action_success"] == 1 and metrics["correct"] == 1)
    value = metrics.get(metric)
    return value if value in (0, 1) else None


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _canonical_task(draft: LessonDraft, fixture_id: str) -> TaskContext:
    fixture = get_fixture(fixture_id)
    return TaskContext(
        task_id=_id("verification_task"),
        description="Independent verification of the registered SQLite fixture.",
        fixture_id=fixture_id,
        database_engine=DatabaseEngine.SQLITE,
        database_version=sqlite3.sqlite_version,
        fault_type=fixture.fault,
        workload_profile=fixture.workload,
        row_count_band=fixture.row_count_band,
        query_template_id=QUERY_ID,
        table_ids=["orders"],
    )


def _scope_checks(draft: LessonDraft, task: TaskContext) -> tuple[bool, dict]:
    compatible, reason = check_lesson_scope(draft, task)
    mutations = [
        {"database_engine": DatabaseEngine.POSTGRESQL},
        {
            "workload_profile": WorkloadProfile.WRITE_HEAVY
            if task.workload_profile != WorkloadProfile.WRITE_HEAVY
            else WorkloadProfile.READ_HEAVY
        },
        {"fixture_id": "fixture_unrelated"},
        {"query_template_id": "query_template_unrelated"},
        {"table_ids": ["unrelated_table"]}
        if hasattr(draft.action, "table_id")
        else {"fixture_id": "fixture_other"},
    ]
    rejected = [not check_lesson_scope(draft, task.model_copy(update=mutation))[0] for mutation in mutations]
    expected_query = f"fixture query template {task.query_template_id}"
    query_ok = draft.scope.query_pattern in (expected_query, task.query_template_id)
    return compatible and all(rejected) and query_ok, {
        "target_compatible": compatible,
        "reason": reason,
        "incompatible_scope_probes_rejected": rejected,
        "query_pattern_registered": query_ok,
    }


def _conditions_known(draft: LessonDraft, claim, task: TaskContext) -> bool:
    f, q, version = task.fixture_id, task.query_template_id, task.database_version
    workload = task.workload_profile.value
    allowed = {
        f"fixture {f}",
        f"fixture {f} is available",
        f"verified fixture {f}",
        f"fixture {f} at database version {version}",
        f"query template is {q}",
        f"query template {q}",
        f"workload profile is {workload}",
        f"database version is {version}",
        f"table orders exists in fixture {f}",
        f"baseline result checksum for {q}",
        f"scope metadata for fixture {f}",
        "scope metadata of the draft",
    }
    return registered_conditions_match(draft, task) and set(claim.required_fixture_conditions).issubset(
        allowed
    )


class RealVerifier:
    def __init__(
        self,
        *,
        policy_version: str = POLICY_VERSION,
        evidence_path: str | Path | None = None,
        sandbox: Sandbox | None = None,
    ):
        self.policy_version = policy_version
        self.store = EvidenceStore(
            evidence_path
            or os.environ.get("VERIFICATION_EVIDENCE_PATH", "data/verification/evidence.sqlite3")
        )
        self.runbooks = RunbookRegistry()
        self.action_executor = sandbox or Sandbox()

    def describe(self) -> DependencyDescriptor:
        return DependencyDescriptor(
            dependency="verification",
            implementation="RealVerifier",
            mode=ProviderMode.LIVE,
            is_simulated=False,
            notes="Independent SQLite experiments and durable evidence.",
        )

    def execute_action(self, task, action, run_id, idempotency_key):
        return self.action_executor.execute_action(task, action, run_id, idempotency_key)

    def verify_lesson(self, lesson: LessonRecord, policy_version: str) -> VerificationReport:
        return self._verify(LessonRecord.model_validate(lesson.model_dump()), policy_version)[0]

    def _verify(
        self, lesson: LessonRecord, policy_version: str, runbook: Runbook | None = None
    ) -> tuple[VerificationReport, list[RunbookClaimComparison]]:
        if policy_version != self.policy_version or policy_version != POLICY_VERSION:
            raise verification_validation("Unsupported verification policy version.")
        draft = lesson.draft
        evidence: list[tuple[EvidenceRecord, dict]] = []
        assessments: list[ClaimAssessment] = []
        comparisons: list[RunbookClaimComparison] = []
        runs: list[FixtureRun] = []
        experiments: list[dict] = []
        task = None
        scope_ok = False
        scope_payload: dict = {}
        unsafe = not _target_allowed(draft)
        coverage = False
        objective_met = False
        limitations = ["Controlled SQLite fixture experiments; timings depend on host conditions."]
        try:
            task = _canonical_task(draft, draft.action.fixture_id)
            scope_ok, scope_payload = _scope_checks(draft, task)
        except ValueError as exc:
            scope_payload = {"error_type": type(exc).__name__, "registered_fixture": False}
            limitations.append("Fixture is not registered for SQLite verification.")

        if task is not None and scope_ok and not unsafe:
            target = draft.action.fixture_id
            holdout = holdout_for(target)
            fixture_ids = [target] + ([holdout] if holdout and holdout != target else [])
            for fixture_id in fixture_ids:
                started = utc_now()
                experiment_id = _id("fixture_run")
                try:
                    result = self.action_executor.experiment(draft.action, fixture_id=fixture_id)
                    status = ToolExecutionStatus(result["status"])
                    if (
                        result["fixture"] != get_fixture(fixture_id).metadata
                        or result["action"] != draft.action.model_dump(mode="json")
                        or not isinstance(result["metrics"], dict)
                    ):
                        raise ValueError("Experiment does not bind to the requested fixture and action")
                    json.dumps(result, allow_nan=False)
                except Exception as exc:  # noqa: BLE001 - isolate arbitrary independent harness failure
                    # Retain any preceding successful run. An infrastructure error
                    # provides diagnostics but cannot count toward holdout coverage.
                    status = (
                        ToolExecutionStatus.TIMEOUT
                        if isinstance(exc, TimeoutError)
                        else ToolExecutionStatus.FAILED
                    )
                    result = {
                        "status": status.value,
                        "fixture": get_fixture(fixture_id).metadata,
                        "action": draft.action.model_dump(mode="json"),
                        "metrics": {},
                        "harness_error": type(exc).__name__,
                    }
                    limitations.append(
                        f"Verification harness failed ({type(exc).__name__}); independent review required."
                    )
                runs.append(
                    FixtureRun(
                        fixture_run_id=experiment_id,
                        fixture_id=fixture_id,
                        status=status,
                        simulated=False,
                        started_at=started,
                        completed_at=utc_now(),
                        notes=f"Independent baseline/candidate experiment. Fixture checksum: {get_fixture(fixture_id).checksum}",
                    )
                )
                experiments.append({**result, "fixture_run_id": experiment_id})
            coverage = len(experiments) >= 2 and all(
                item["status"] == ToolExecutionStatus.COMPLETED.value for item in experiments
            )
            action_matches_fault = draft.action.action_id == FAULT_ACTION[draft.fault_type]
            if not action_matches_fault:
                limitations.append(
                    "Action does not measure the declared database fault's registered objective."
                )
            objective_met = (
                coverage
                and action_matches_fault
                and all(
                    _measured_value("improved", item, draft.scope.workload_profile) == 1
                    and _measured_value("correct", item, draft.scope.workload_profile) == 1
                    and _measured_value("action_success", item, draft.scope.workload_profile) == 1
                    and (
                        draft.scope.workload_profile is not WorkloadProfile.WRITE_HEAVY
                        or _measured_value("safe", item, draft.scope.workload_profile) == 1
                    )
                    for item in experiments
                )
            )
            if any(
                _measured_value("correct", item, draft.scope.workload_profile) == 0 for item in experiments
            ):
                unsafe = True
        elif unsafe:
            limitations.append("Action targets an unregistered or unsupported database identifier.")
        elif task is not None:
            limitations.append("Declared lesson scope does not match registered fixture metadata.")

        def record(claim, evidence_type, payload, source="SANDBOX", fixture_run_id=None):
            item = EvidenceRecord(
                evidence_id=_id("evidence"),
                lesson_id=lesson.lesson_id,
                lesson_version=lesson.version,
                claim_id=claim.claim_id,
                evidence_type=evidence_type,
                source=source,
                fixture_run_id=fixture_run_id,
                description=f"Measured {evidence_type.value} for {claim.claim_id} in registered verification.",
                is_simulated=False,
                verifier_mode=ProviderMode.LIVE,
            )
            evidence.append((item, payload))
            return item.evidence_id

        # Persist raw experiment data even if every supplied claim is unsupported.
        for experiment in experiments:
            item = EvidenceRecord(
                evidence_id=_id("evidence"),
                lesson_id=lesson.lesson_id,
                lesson_version=lesson.version,
                evidence_type=EvidenceType.SANDBOX_RUN,
                source="SANDBOX",
                description="Registered baseline/candidate observations or bounded harness diagnostics.",
                fixture_run_id=experiment["fixture_run_id"],
                is_simulated=False,
                verifier_mode=ProviderMode.LIVE,
            )
            evidence.append((item, experiment))

        for claim in draft.claims:
            metric = claim_metric(draft, claim, task.query_template_id) if task else None
            verdict = ClaimVerdict.INSUFFICIENT_EVIDENCE
            rationale = (
                "Claim statement, conditions or requested evidence cannot be established by this policy."
            )
            ids = []
            required = set(claim.required_evidence_types)
            conditions_ok = task is not None and _conditions_known(draft, claim, task)
            if metric == "scope" and conditions_ok and required.issubset(SCOPE_EVIDENCE):
                ids = [
                    record(claim, kind, scope_payload, source="TRACE")
                    for kind in sorted(required, key=lambda value: value.value)
                ]
                verdict = ClaimVerdict.SUPPORTED if scope_ok else ClaimVerdict.CONTRADICTED
                rationale = (
                    "Canonical scope filter evaluated compatible and incompatible structured contexts."
                )
            elif (
                metric
                and metric != "scope"
                and scope_ok
                and conditions_ok
                and required.issubset(EMPIRICAL_EVIDENCE)
            ):
                values = []
                for experiment in experiments:
                    value = _measured_value(metric, experiment, draft.scope.workload_profile)
                    if (
                        metric in {"improved", "worsened"}
                        and draft.action.action_id != FAULT_ACTION[draft.fault_type]
                    ):
                        value = None
                    values.append(value)
                    for kind in sorted(required, key=lambda value: value.value):
                        ids.append(
                            record(claim, kind, experiment, fixture_run_id=experiment["fixture_run_id"])
                        )
                if any(value == 0 for value in values):
                    verdict = ClaimVerdict.CONTRADICTED
                    rationale = f"Measured predicate {metric} failed in a controlled experiment."
                elif coverage and values and all(value == 1 for value in values):
                    verdict = ClaimVerdict.SUPPORTED
                    rationale = f"Measured predicate {metric} passed on target and holdout fixture copies."
                else:
                    rationale = f"Measured predicate {metric} lacks decisive target and holdout evidence."
            if runbook:
                comparison = ClaimVerdict.INSUFFICIENT_EVIDENCE
                reason = "Reference guidance describes possible remediation; this empirical claim needs measured evidence."
                if runbook.fault != draft.fault_type:
                    reason = "Runbook addresses a different database fault."
                elif runbook.action != draft.action.action_id:
                    comparison = ClaimVerdict.CONTRADICTED
                    reason = (
                        "Candidate action differs from the registered remediation guidance for this fault."
                    )
                elif metric == "scope" and scope_ok:
                    comparison = ClaimVerdict.SUPPORTED
                    reason = "The scoped action is consistent with the registered runbook's bounded guidance."
                ref_id = record(
                    claim,
                    EvidenceType.RUNBOOK_REFERENCE,
                    {
                        "reference": runbook.reference.model_dump(mode="json"),
                        "guidance": runbook.guidance,
                        "cautions": runbook.cautions,
                    },
                    source="RUNBOOK",
                )
                comparisons.append(
                    RunbookClaimComparison(
                        claim_id=claim.claim_id,
                        runbook_claim=runbook.guidance,
                        comparison=comparison,
                        rationale=reason,
                        reference_section="guidance-and-cautions",
                        evidence_ids=[ref_id],
                    )
                )
            assessments.append(
                ClaimAssessment(
                    assessment_id=_id("assessment"),
                    claim_id=claim.claim_id,
                    verdict=verdict,
                    rationale=rationale,
                    evidence_ids=ids,
                )
            )
        recommendation = recommend(draft, assessments, coverage, unsafe, objective_met=objective_met)
        if (
            runbook
            and recommendation.recommended_status != LifecycleRecommendation.QUARANTINED
            and (
                runbook.fault != draft.fault_type
                or any(item.comparison == ClaimVerdict.CONTRADICTED for item in comparisons)
            )
        ):
            recommendation = VerdictRecommendation(
                recommended_status=LifecycleRecommendation.NEEDS_REVIEW,
                rationale="Reference guidance is irrelevant or disagrees with the candidate remediation; review is required.",
            )
        report = VerificationReport(
            verification_id=_id("verification"),
            lesson_id=lesson.lesson_id,
            lesson_version=lesson.version,
            verifier_version=VERIFIER_VERSION,
            policy_version=policy_version,
            fixture_runs=runs,
            claim_assessments=assessments,
            recommendation=recommendation,
            limitations=limitations,
            verifier_mode=ProviderMode.LIVE,
            is_simulated=False,
        )
        try:
            self.store.save(report, evidence)
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise verification_unavailable(
                "Verification evidence could not be persisted atomically."
            ) from exc
        return report, comparisons

    def verify_with_runbook(
        self, task: TaskContext, lesson: LessonDraft | LessonRecord | None, runbook: RunbookReference
    ) -> RunbookVerificationResult:
        book = self.runbooks.resolve(RunbookReference.model_validate(runbook.model_dump()))
        task = TaskContext.model_validate(task.model_dump())
        try:
            fixture = get_fixture(task.fixture_id)
        except ValueError:
            raise verification_validation("Runbook task is not a registered SQLite fixture.") from None
        if (
            task.database_engine != DatabaseEngine.SQLITE
            or task.database_version != sqlite3.sqlite_version
            or task.fault_type != fixture.fault
            or task.workload_profile != fixture.workload
            or task.row_count_band != fixture.row_count_band
            or task.query_template_id != QUERY_ID
            or set(task.table_ids) != {TABLE}
        ):
            raise verification_validation("Runbook task metadata conflicts with the fixture catalogue.")
        if task.operation_deadline is not None and task.operation_deadline <= utc_now():
            raise verification_validation("Runbook task deadline has expired.")
        if lesson is None:
            return RunbookVerificationResult(
                runbook=book.reference,
                verifier_mode=ProviderMode.LIVE,
                is_simulated=False,
                limitations=[book.guidance, book.cautions]
                + (
                    ["Runbook addresses a different database fault."] if book.fault != task.fault_type else []
                ),
            )
        if isinstance(lesson, LessonDraft):
            now = utc_now()
            lesson = LessonRecord(
                lesson_id=_id("unpublished"),
                version=1,
                lifecycle_status=LessonLifecycleStatus.CANDIDATE,
                draft=lesson,
                created_at=now,
                updated_at=now,
            )
        lesson = LessonRecord.model_validate(lesson.model_dump())
        compatible, _ = check_lesson_scope(lesson.draft, task)
        if not compatible:
            raise verification_validation("Runbook task conflicts with the candidate lesson scope.")
        report, comparisons = self._verify(lesson, self.policy_version, book)
        return RunbookVerificationResult(
            runbook=book.reference,
            lesson_id=lesson.lesson_id,
            lesson_version=lesson.version,
            comparisons=comparisons,
            report=report,
            verifier_mode=ProviderMode.LIVE,
            is_simulated=False,
            limitations=[
                book.cautions,
                "Reference guidance cannot override the independent SQLite evidence.",
            ],
        )
