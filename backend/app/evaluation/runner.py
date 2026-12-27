"""Execute a labelled verification suite and a matched deterministic agent experiment."""

from __future__ import annotations

import hashlib
import math
import platform
import sqlite3
import statistics
import time
import uuid
from collections import Counter
from typing import Any

from pydantic import ValidationError

from backend.app.contracts.enums import ToolExecutionStatus
from backend.app.contracts.retrieval import OutcomeFeedback, RetrievalQuery
from backend.app.domain.scope import check_lesson_scope
from backend.app.ports.base import PortError
from backend.app.ports.memory_port import MemoryPort
from backend.app.ports.verifier_port import VerifierPort

from .dataset import DIAGNOSTIC_ACTIONS, BenchmarkDataset, action_for, draft_for, task_for

REGIMES = ("no_sharing", "unchecked_sharing", "trustmemory")
ELIGIBLE = {"VERIFIED", "CONDITIONAL"}
POLICY = "verification-policy-2026.1"
WINDOW = 5
BUDGET = 2


def ratio(numerator: int, denominator: int) -> dict[str, int | float | None]:
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": numerator / denominator if denominator else None,
    }


def classification(rows: list[dict]) -> dict:
    # A dependency failure is an unevaluated decision, never a correctly rejected lesson.
    evaluated = [row for row in rows if row.get("status") != "SERVICE_ERROR"]
    counts = Counter((row["expected_admission"], row["admitted"]) for row in evaluated)
    tp, fn, fp, tn = (
        counts[key] for key in [("ADMIT", True), ("ADMIT", False), ("BLOCK", True), ("BLOCK", False)]
    )
    return {
        "confusion_matrix": {"tp": tp, "fn": fn, "fp": fp, "tn": tn},
        "accuracy": ratio(tp + tn, len(rows)),
        "decision_coverage": ratio(len(evaluated), len(rows)),
        "decision_accuracy": ratio(tp + tn, len(evaluated)),
        "unevaluated_service_errors": len(rows) - len(evaluated),
        "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "false_acceptance": ratio(fp, fp + tn),
    }


def claim_classification(rows: list[dict]) -> dict:
    labels = ("SUPPORTED", "CONTRADICTED", "INSUFFICIENT_EVIDENCE")
    pairs = [
        (
            r["expected_claim_verdict"],
            r["claim_assessments"][0]["verdict"] if r["claim_assessments"] else "NO_ASSESSMENT",
        )
        for r in rows
        if r["expected_claim_verdict"] is not None
    ]
    matrix = {
        expected: {
            observed: sum(p == (expected, observed) for p in pairs) for observed in (*labels, "NO_ASSESSMENT")
        }
        for expected in labels
    }
    metrics = {}
    for label in labels:
        tp = matrix[label][label]
        actual = sum(matrix[label].values())
        predicted = sum(row[label] for row in matrix.values())
        metrics[label] = {
            "precision": ratio(tp, predicted),
            "recall": ratio(tp, actual),
            "f1": ratio(2 * tp, predicted + actual),
        }
    return {
        "confusion_matrix": matrix,
        "per_verdict": metrics,
        "accuracy": ratio(sum(a == b for a, b in pairs), len(pairs)),
        "unlabelled_schema_rejections": sum(r["expected_claim_verdict"] is None for r in rows),
    }


def first_adaptation(rows: list[dict]) -> int | None:
    for end in range(WINDOW, len(rows) + 1):
        if sum(row["success"] for row in rows[end - WINDOW : end]) / WINDOW >= 0.8:
            return end
    return None


def _attempt(verifier: VerifierPort, task, action, run_id: str, step: int) -> dict:
    result = verifier.execute_action(task, action, run_id, f"{run_id}:{step}")
    metrics = result.metrics
    # The tool result must establish observed objective improvement, not simply completion.
    success = (
        result.status == ToolExecutionStatus.COMPLETED
        and metrics.get("improved", 0) > 0
        and metrics.get("correct", 0) > 0
    )
    return {
        "action": action.model_dump(mode="json"),
        "status": result.status.value,
        "metrics": metrics,
        "success": success,
        "result_id": result.result_id,
        "error_code": result.error_code,
        "observations": result.observations,
        "executor_version": result.executor_version,
        "fixture_id": result.fixture_id,
        "started_at": result.started_at.isoformat(),
        "completed_at": result.completed_at.isoformat(),
    }


def _population_task(verifier: VerifierPort, task, retrieved, run_id: str, prior_success: bool) -> dict:
    compatible = None
    attempts = []
    diagnostic_steps = 0
    if retrieved is not None:
        compatible = check_lesson_scope(retrieved, task)[0]
        # Unchecked sharing uses the contribution exactly as supplied.
        # Scope checks are diagnostic only in this comparison.
        attempts.append(_attempt(verifier, task, retrieved.action, run_id, 0))
    if not attempts or not attempts[-1]["success"]:
        diagnostic_steps += 1
        if len(attempts) < BUDGET:
            action = action_for(DIAGNOSTIC_ACTIONS[task.fault_type], task)
            attempts.append(_attempt(verifier, task, action, run_id, len(attempts)))
    return {
        "task_id": task.task_id,
        "task_context": task.model_dump(mode="json"),
        "agent": "agent_beta",
        "success": bool(attempts[-1]["success"]),
        "retrieved": retrieved is not None,
        "retrieval_compatible": compatible,
        "harmful_retrieval": retrieved is not None and (not compatible or not attempts[0]["success"]),
        "transfer_success": retrieved is not None and compatible is True and attempts[0]["success"],
        "diagnostic_steps": diagnostic_steps,
        "duplicate_diagnostic_steps": diagnostic_steps if prior_success else 0,
        "cold": True,
        "prior_success_for_fixture": prior_success,
        "attempts": attempts,
    }


def _regime_summary(rows: list[dict], admissions: list[dict]) -> dict:
    retrievals = sum(row["retrieved"] for row in rows)
    return {
        "task_success": ratio(sum(row["success"] for row in rows), len(rows)),
        "knowledge_transfer": ratio(sum(row["transfer_success"] for row in rows), len(rows)),
        "transfer_given_retrieval": ratio(sum(row["transfer_success"] for row in rows), retrievals),
        "harmful_retrieval": ratio(sum(row["harmful_retrieval"] for row in rows), retrievals),
        "duplicate_work": ratio(
            sum(row["duplicate_diagnostic_steps"] for row in rows),
            sum(row["diagnostic_steps"] + len(row["attempts"]) for row in rows),
        ),
        "duplicate_diagnostic_steps": sum(row["duplicate_diagnostic_steps"] for row in rows),
        "retrieval_hit_at_3": ratio(
            sum(bool(row["relevant_rank"]) for row in rows if row["relevance_available"]),
            sum(row["relevance_available"] for row in rows),
        ),
        "mrr_at_3": (
            sum(
                1 / row["relevant_rank"] if row["relevant_rank"] else 0
                for row in rows
                if row["relevance_available"]
            )
            / sum(row["relevance_available"] for row in rows)
        )
        if any(row["relevance_available"] for row in rows)
        else None,
        "diagnostic_steps": sum(row["diagnostic_steps"] for row in rows),
        "action_attempts": sum(len(row["attempts"]) for row in rows),
        "tasks_to_80_percent": first_adaptation(rows),
        "adaptation_window": WINDOW,
        "false_acceptance": ratio(
            sum(row["admitted"] and row["expected_admission"] == "BLOCK" for row in admissions),
            sum(row["expected_admission"] == "BLOCK" for row in admissions),
        ),
    }


def run_benchmark(
    dataset: BenchmarkDataset,
    checksum: str,
    verifier: VerifierPort,
    memory: MemoryPort,
    *,
    run_id: str | None = None,
    policy_version: str = POLICY,
) -> dict[str, Any]:
    """Run all three policies using the same sequence, tool budget and deterministic planner.

    Each task represents a newly introduced agent with no private knowledge. Its only
    learning source is the regime's shared memory. Contributions are curated test inputs,
    and diagnostic action selection uses task fault type, never expected labels.
    """
    run_id = run_id or f"benchmark_{uuid.uuid4().hex}"
    verification_rows = []
    populations = {regime: [] for regime in REGIMES}
    admissions = {regime: [] for regime in REGIMES}
    unchecked = []
    relevant_contributions = []
    prior_success = {regime: set() for regime in REGIMES}
    for case in dataset.cases:
        task = task_for(case)
        start = time.perf_counter()
        draft = None
        report = None
        error = None
        status = "INVALID_INPUT"
        try:
            draft = draft_for(case, task)
            lesson = memory.publish_candidate(draft, f"{run_id}:{case.case_id}")
            report = verifier.verify_lesson(lesson, policy_version)
            updated = memory.apply_verification_report(report)
            status = updated.lifecycle_status.value
        except (ValidationError, PortError) as exc:
            # Malformed contributions remain blocked. Keep stage and error class distinct.
            error = type(exc).__name__
            if draft is not None:
                status = "SERVICE_ERROR"
        admitted = status in ELIGIBLE
        verification_rows.append(
            {
                "case_id": case.case_id,
                "category": case.category,
                "split": case.split,
                "pair_id": case.pair_id,
                "fixture_id": case.fixture_id,
                "declared_action": case.action.value,
                "action_overrides": case.action_overrides,
                "scope_overrides": case.scope_overrides,
                "task_context": task.model_dump(mode="json"),
                "candidate_draft": draft.model_dump(mode="json") if draft else None,
                "expected_admission": case.expected_admission,
                "expected_claim_verdict": case.expected_claim_verdict,
                "admitted": admitted,
                "status": status,
                "error": error,
                "label_rationale": case.rationale,
                "verification_id": report.verification_id if report else None,
                "lesson_id": report.lesson_id if report else None,
                "lesson_version": report.lesson_version if report else None,
                "verifier_version": report.verifier_version if report else None,
                "policy_version": report.policy_version if report else None,
                "recommendation": report.recommendation.model_dump(mode="json") if report else None,
                "limitations": report.limitations if report else [],
                "fixture_runs": [r.model_dump(mode="json") for r in report.fixture_runs] if report else [],
                "claim_assessments": [c.model_dump(mode="json") for c in report.claim_assessments]
                if report
                else [],
                "latency_ms": (time.perf_counter() - start) * 1000,
            }
        )
        if draft is not None:
            unchecked.append(draft)
            if case.expected_admission == "ADMIT":
                relevant_contributions.append(draft)
        for regime in REGIMES:
            admitted_here = (
                admitted
                if regime == "trustmemory"
                else (draft is not None if regime == "unchecked_sharing" else False)
            )
            admissions[regime].append(
                {"expected_admission": case.expected_admission, "admitted": admitted_here}
            )
            prefix = {"no_sharing": "a", "unchecked_sharing": "b", "trustmemory": "c"}[regime]
            task = task_for(case, f"{case.case_id}_{prefix}_cold")
            retrieved = None
            selected_id = None
            selected_version = None
            ranked_drafts = []
            if regime == "unchecked_sharing":
                ranked_drafts = [d for d in reversed(unchecked) if d.fault_type == task.fault_type][:3]
                retrieved = ranked_drafts[0] if ranked_drafts else None
            elif regime == "trustmemory":
                result = memory.retrieve_lessons(
                    RetrievalQuery(
                        request_id=f"{case.case_id}_request",
                        agent_id="agent_beta",
                        task_context=task,
                        query_text=task.description,
                        top_k=3,
                        include_conditional=False,
                    )
                )
                ranked_drafts = [r.lesson_draft for r in result.results]
                if result.results:
                    selected_version = result.results[0].lesson.version
                    retrieved = result.results[0].lesson_draft
                    selected_id = result.results[0].lesson.lesson_id
            # Hash the benchmark id so all generated IDs stay within canonical length bounds.
            attempt_id = f"ev_{hashlib.sha256(f'{run_id}:{prefix}:{case.case_id}'.encode()).hexdigest()[:24]}"
            row = _population_task(
                verifier, task, retrieved, attempt_id, task.fixture_id in prior_success[regime]
            )
            relevant_titles = {d.title for d in relevant_contributions if check_lesson_scope(d, task)[0]}
            relevant_rank = next(
                (rank for rank, d in enumerate(ranked_drafts, 1) if d.title in relevant_titles), None
            )
            row.update(
                case_id=case.case_id,
                selected_lesson_id=selected_id,
                retrieved_title=retrieved.title if retrieved else None,
                relevance_available=bool(relevant_titles),
                relevant_rank=relevant_rank,
                ranked_lesson_titles=[d.title for d in ranked_drafts],
                selected_lesson_version=selected_version,
                outcome_receipt=None,
            )
            if selected_id and selected_version and retrieved:
                feedback = OutcomeFeedback(
                    feedback_id=f"{attempt_id}_feedback",
                    agent_id="agent_beta",
                    run_id=attempt_id,
                    lesson_id=selected_id,
                    lesson_version=selected_version,
                    scope=retrieved.scope,
                    outcome="IMPROVED" if row["transfer_success"] else "FAILURE",
                    metrics=row["attempts"][0]["metrics"],
                    reason="Observed benchmark execution result.",
                )
                row["outcome_receipt"] = memory.record_outcome(feedback).model_dump(mode="json")
            populations[regime].append(row)
            if row["success"]:
                prior_success[regime].add(task.fixture_id)
    summaries = {regime: _regime_summary(populations[regime], admissions[regime]) for regime in REGIMES}
    claim_counts = Counter(item["verdict"] for row in verification_rows for item in row["claim_assessments"])
    latencies = sorted(row["latency_ms"] for row in verification_rows)
    run_statuses = Counter(run["status"] for row in verification_rows for run in row["fixture_runs"])
    pair_summaries = {}
    for pair_id in sorted({case.pair_id for case in dataset.cases if case.pair_id}):
        paired = [row for row in verification_rows if row["pair_id"] == pair_id]
        pair_summaries[pair_id] = {
            "case_ids": [row["case_id"] for row in paired],
            "statuses": [row["status"] for row in paired],
            "both_admitted": all(row["admitted"] for row in paired),
            "correct_resolution": all(
                row["status"] != "SERVICE_ERROR" and row["admitted"] == (row["expected_admission"] == "ADMIT")
                for row in paired
            ),
        }

    def delta(metric, baseline):
        current = summaries["trustmemory"][metric]["value"]
        previous = summaries[baseline][metric]["value"]
        return current - previous if current is not None and previous is not None else None

    return {
        "run_id": run_id,
        "dataset_version": dataset.version,
        "dataset_sha256": checksum,
        "seed": dataset.seed,
        "config": {
            "planner": "deterministic task-fault diagnostic policy",
            "model": "fixed-policy-v1",
            "live_llm": False,
            "tool_budget": BUDGET,
            "adaptation_window": WINDOW,
            "policy_version": policy_version,
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
        },
        "verification": {
            "overall": classification(verification_rows),
            "development": classification([r for r in verification_rows if r["split"] == "development"]),
            "holdout": classification([r for r in verification_rows if r["split"] == "holdout"]),
            "by_category": {
                category: classification([r for r in verification_rows if r["category"] == category])
                for category in sorted({r["category"] for r in verification_rows})
            },
            "claim_verdict_counts": dict(claim_counts),
            "contradictory_pairs": pair_summaries,
            "claim_classification": claim_classification(verification_rows),
            "service_errors": sum(r["status"] == "SERVICE_ERROR" for r in verification_rows),
            "fixture_run_statuses": dict(run_statuses),
            "latency_ms": {
                "sample_count": len(latencies),
                "median": statistics.median(latencies) if latencies else None,
                "p95_nearest_rank": latencies[math.ceil(0.95 * len(latencies)) - 1]
                if len(latencies) >= 20
                else None,
            },
            "cases": verification_rows,
        },
        "population": {
            "metrics": summaries,
            "cases": populations,
            "trustmemory_lifts": {
                baseline: {
                    "task_success": delta("task_success", baseline),
                    "knowledge_transfer": delta("knowledge_transfer", baseline),
                }
                for baseline in REGIMES[:2]
            },
        },
        "limitations": [
            "Controlled SQLite fixtures and deterministic task-fault diagnostic policy; no live LLM is used in this experiment.",
            "Each task starts cold; adaptation measures population task-sequence success, not model-weight learning.",
            "Unchecked regime accepts schema-valid contributions and bypasses scope/admission gates; all actions still use the safe executor.",
            "Admission and claim labels score observations only. Unknown and noisy evidence can reduce recall. Contradictory pairs are two separately labelled contributions.",
            "Timing values vary with host load. The case order is fixed; fixture-specific seeds govern data generation.",
            "Harmful retrieval measures incompatible advice or failed measured objectives, while false acceptance separately measures admission of incorrect or unsupported contributions.",
            "Correctness-only lessons establish a correctness claim; transfer success additionally requires observed objective improvement.",
        ],
    }
