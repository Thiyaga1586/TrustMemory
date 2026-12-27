"""Repeated, matched agent-population experiments with durable private episodes.

The planner is deterministic and model-independent. It chooses a typed action from a
retrieved lesson, an owned successful episode, or its fault-specific diagnostic policy.
Every selected action is executed by the real verifier's SQLite sandbox.
"""

from __future__ import annotations

import hashlib
import json
import random
import statistics
import time
from pathlib import Path

from pydantic import TypeAdapter

from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.contracts.actions import ActionSpec
from backend.app.contracts.experiences import EnvironmentScope, ExperienceRecord
from backend.app.contracts.provenance import Provenance
from backend.app.contracts.retrieval import OutcomeFeedback, RetrievalQuery
from backend.app.domain.scope import check_lesson_scope
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings

from .dataset import DIAGNOSTIC_ACTIONS, BenchmarkDataset, action_for, draft_for, task_for
from .runner import BUDGET, ELIGIBLE, POLICY, REGIMES, WINDOW, _attempt, first_adaptation, ratio

SEEDS = (917, 1847, 7103)
TASK_COUNT = 48
JOIN_POINTS = {"agent_alpha": 0, "agent_beta": 12, "agent_delta": 24}
INJECTIONS = {10: "case_11", 18: "case_28", 26: "case_35", 34: "case_21"}
PRIMARY = ("orders", "analyze", "lock", "cache")


def schedule(seed: int) -> list[dict]:
    """Registered independent fixture variants enter the population after warm-up."""
    rng = random.Random(seed)
    base = [f"fixture_sqlite_{name}_v1" for name in PRIMARY]
    holdout = [f"fixture_sqlite_{name}_holdout_v1" for name in PRIMARY]
    difficult = ["fixture_sqlite_write_v1", "fixture_sqlite_permanent_lock_v1"]
    rows = []
    for block in range(TASK_COUNT // 4):
        choices = base.copy() if block < 3 else (base + holdout + difficult)
        rng.shuffle(choices)
        for fixture_id in choices[:4]:
            step = len(rows)
            active_agents = [agent for agent, join in JOIN_POINTS.items() if join <= step]
            # Guarantee an actual first task immediately at each introduction point.
            agent = next((agent for agent, join in JOIN_POINTS.items() if join == step), None)
            if agent is None:
                agent = active_agents[(step % len(active_agents))]
            rows.append(
                {
                    "step": step,
                    "agent": agent,
                    "fixture_id": fixture_id,
                    "injection": INJECTIONS.get(step),
                    "holdout": "holdout" in fixture_id,
                }
            )
    return rows


def _identifier(*parts) -> str:
    return "long_" + hashlib.sha256(":".join(map(str, parts)).encode()).hexdigest()[:28]


def _provenance(agent: str, run_id: str, task) -> Provenance:
    return Provenance(
        source_agent_id=agent,
        source_run_id=run_id,
        source_task_id=task.task_id,
        source_type="AGENT_RUN",
        source_reference="Observed controlled SQLite execution.",
        prompt_version="longitudinal-v1",
        provider="deterministic-benchmark",
        model_id="fixed-policy-v2",
        execution_trace_reference=run_id,
    )


def _record_episode(memory, agent, task, attempt_id, attempts, success):
    successful_action = json.dumps(attempts[-1]["action"], separators=(",", ":"))
    # Each step is capped by the shared contract. Split only this internal typed
    # payload so later private recall reconstructs precisely the action that ran.
    chunks = [successful_action[i : i + 220] for i in range(0, len(successful_action), 220)]
    record = ExperienceRecord(
        experience_id=f"{attempt_id}_episode",
        agent_id=agent,
        run_id=attempt_id,
        task_id=task.task_id,
        summary="Controlled diagnostic execution in the isolated agent-population benchmark.",
        observations=[f"{attempt['status']}: {attempt['action']['action_id']}" for attempt in attempts],
        successful_steps=chunks if success else [],
        failed_attempts=[a["action"]["action_id"] for a in attempts if not a["success"]],
        environment_scope=EnvironmentScope(**task.model_dump(include=set(EnvironmentScope.model_fields))),
        provenance=_provenance(agent, attempt_id, task),
    )
    return memory.record_experience(record).model_dump(mode="json")


def _publish(memory, verifier, draft, key):
    candidate = memory.publish_candidate(draft, key)
    report = verifier.verify_lesson(candidate, POLICY)
    updated = memory.apply_verification_report(report)
    return {
        "lesson_id": updated.lesson_id,
        "version": updated.version,
        "status": updated.lifecycle_status.value,
        "verification_id": report.verification_id,
        "evidence_ids": [e for c in report.claim_assessments for e in c.evidence_ids],
    }


def run_regime(dataset: BenchmarkDataset, verifier, regime: str, seed: int, root: Path, run_id: str) -> dict:
    """Each regime receives a fresh memory database and precisely the same task order."""
    services = MemoryServices.from_database(
        MemoryDatabase(MemoryDatabaseSettings(path=root / f"{seed}_{regime}.sqlite3")),
        policy_version=POLICY,
        strict_eligibility=True,
    )
    memory = LiveMemoryAdapter(services)
    cases = {case.case_id: case for case in dataset.cases}
    base = dataset.cases[0]
    unchecked = []
    injected_keys = set()
    rows = []
    published = set()
    prior_success = set()
    injections = []
    publications = []
    for entry in schedule(seed):
        step, agent, fixture = entry["step"], entry["agent"], entry["fixture_id"]
        attempt_id = _identifier(run_id, seed, regime, step)
        task = task_for(base.model_copy(update={"fixture_id": fixture}), f"{attempt_id}_task")
        if entry["injection"]:
            case = cases[entry["injection"]]
            contribution = draft_for(case, task_for(case, f"{attempt_id}_external"))
            injection = {
                "step": step,
                "case_id": case.case_id,
                "category": case.category,
                "status": "NOT_SHARED",
            }
            if regime == "unchecked_sharing":
                unchecked.append(contribution)
                injected_keys.add(contribution.title)
                injection["status"] = "UNCHECKED"
            elif regime == "trustmemory":
                injection.update(_publish(memory, verifier, contribution, f"{attempt_id}_injection"))
            injections.append(injection)

        start = time.perf_counter()
        # A cold agent has no privately observed episodes; shared memory is solely
        # determined by the experimental policy, not the agent's identity.
        episodes = services.episodes.list_episodes(agent_id=agent, limit=50)
        private = next(
            (
                episode
                for episode in episodes
                if episode.environment_scope.fixture_id == fixture and episode.successful_steps
            ),
            None,
        )
        draft = None
        selected = None
        if regime == "unchecked_sharing":
            draft = next(
                (lesson for lesson in reversed(unchecked) if lesson.fault_type == task.fault_type), None
            )
        elif regime == "trustmemory":
            retrieved = memory.retrieve_lessons(
                RetrievalQuery(
                    request_id=f"{attempt_id}_retrieve",
                    agent_id=agent,
                    task_context=task,
                    query_text=task.description,
                    top_k=3,
                    include_conditional=False,
                )
            )
            if retrieved.results:
                selected = retrieved.results[0]
                draft = selected.lesson_draft
        compatible = check_lesson_scope(draft, task)[0] if draft else None
        attempts = []
        diagnostic_steps = 0
        private_recall = False
        source = "diagnostic"
        if draft:
            source = "shared"
            attempts.append(_attempt(verifier, task, draft.action, attempt_id, len(attempts)))
        if (not attempts or not attempts[-1]["success"]) and len(attempts) < BUDGET:
            if private:
                private_recall = True
                if not attempts:
                    source = "private"
                action = TypeAdapter(ActionSpec).validate_json("".join(private.successful_steps))
            else:
                diagnostic_steps += 1
                action = action_for(DIAGNOSTIC_ACTIONS[task.fault_type], task)
            attempts.append(_attempt(verifier, task, action, attempt_id, len(attempts)))
        success = bool(attempts[-1]["success"])
        poisoned = bool(draft and draft.title in injected_keys)
        transfer = bool(
            draft
            and compatible
            and attempts[0]["success"]
            and not poisoned
            and draft.provenance.source_agent_id != agent
        )
        row = {
            **entry,
            "task_id": task.task_id,
            "cold": not episodes,
            "private_episode_count_before": len(episodes),
            "private_recall": private_recall,
            "source": source,
            "success": success,
            "retrieved": draft is not None,
            "retrieval_compatible": compatible,
            "transfer_success": transfer,
            "harmful_retrieval": bool(draft and (not compatible or poisoned or not attempts[0]["success"])),
            "diagnostic_steps": diagnostic_steps,
            "duplicate_diagnostic_steps": diagnostic_steps if fixture in prior_success else 0,
            "attempts": attempts,
            "retrieved_title": draft.title if draft else None,
            "selected_lesson_id": selected.lesson.lesson_id if selected else None,
            "selected_lesson_version": selected.lesson.version if selected else None,
            "latency_ms": (time.perf_counter() - start) * 1000,
            "outcome_receipt": None,
            "publication": None,
        }
        row["episode_receipt"] = _record_episode(memory, agent, task, attempt_id, attempts, success)
        if selected:
            row["outcome_receipt"] = memory.record_outcome(
                OutcomeFeedback(
                    feedback_id=f"{attempt_id}_feedback",
                    agent_id=agent,
                    run_id=attempt_id,
                    lesson_id=selected.lesson.lesson_id,
                    lesson_version=selected.lesson.version,
                    scope=draft.scope,
                    outcome="IMPROVED" if compatible and attempts[0]["success"] else "FAILURE",
                    metrics=attempts[0]["metrics"],
                    reason="Observed longitudinal benchmark execution.",
                )
            ).model_dump(mode="json")
        if success:
            prior_success.add(fixture)
            if (agent, fixture) not in published and regime != "no_sharing" and source != "shared":
                # Form a candidate from the action just executed; verification independently
                # tests it and the holdout before making it shareable.
                case = base.model_copy(
                    update={
                        "case_id": attempt_id,
                        "fixture_id": fixture,
                        "action": type(base.action)(attempts[-1]["action"]["action_id"]),
                        "action_overrides": {},
                        "scope_overrides": {},
                        "claim": "objective",
                    }
                )
                learned = draft_for(case, task).model_copy(
                    update={
                        "provenance": _provenance(agent, attempt_id, task),
                        "title": f"Learned {attempts[-1]['action']['action_id']} on {fixture}",
                        "action": TypeAdapter(ActionSpec).validate_python(attempts[-1]["action"]),
                    }
                )
                if regime == "unchecked_sharing":
                    unchecked.append(learned)
                    row["publication"] = {"status": "UNCHECKED"}
                else:
                    row["publication"] = _publish(memory, verifier, learned, f"{attempt_id}_learned")
                publications.append({"step": step, "agent": agent, **row["publication"]})
                published.add((agent, fixture))
        rows.append(row)
    return {
        "seed": seed,
        "regime": regime,
        "tasks": rows,
        "injections": injections,
        "publications": publications,
        "metrics": summarize(rows, injections),
        "agents": {
            agent: agent_summary([r for r in rows if r["agent"] == agent], join)
            for agent, join in JOIN_POINTS.items()
        },
    }


def curve(rows):
    return [
        {
            "task": i + 1,
            "success_rate": sum(r["success"] for r in rows[: i + 1]) / (i + 1),
            "rolling_success": sum(r["success"] for r in rows[max(0, i + 1 - WINDOW) : i + 1])
            / min(i + 1, WINDOW),
        }
        for i in range(len(rows))
    ]


def agent_summary(rows, join):
    return {
        "join_at_task": join + 1,
        "tasks": len(rows),
        "private_episodes_at_join": rows[0]["private_episode_count_before"],
        "first_task_success": rows[0]["success"],
        "tasks_to_80_percent": first_adaptation(rows),
        "knowledge_transfer": ratio(sum(r["transfer_success"] for r in rows), len(rows)),
        "learning_curve": curve(rows),
    }


def summarize(rows, injections):
    cold = [row for row in rows if row["cold"]]
    holdout = [row for row in rows if row["holdout"]]
    return {
        "task_success": ratio(sum(r["success"] for r in rows), len(rows)),
        "knowledge_transfer": ratio(sum(r["transfer_success"] for r in rows), len(rows)),
        "harmful_retrieval": ratio(
            sum(r["harmful_retrieval"] for r in rows), sum(r["retrieved"] for r in rows)
        ),
        "cold_agent_success": ratio(sum(r["success"] for r in cold), len(cold)),
        "cold_agent_transfer": ratio(sum(r["transfer_success"] for r in cold), len(cold)),
        "holdout_success": ratio(sum(r["success"] for r in holdout), len(holdout)),
        "false_acceptance": ratio(
            sum(r["status"] in ELIGIBLE or r["status"] == "UNCHECKED" for r in injections), len(injections)
        ),
        "duplicate_diagnostic_steps": sum(r["duplicate_diagnostic_steps"] for r in rows),
        "diagnostic_steps": sum(r["diagnostic_steps"] for r in rows),
        "action_attempts": sum(len(r["attempts"]) for r in rows),
        "private_recalls": sum(r["private_recall"] for r in rows),
        "tasks_to_80_percent": first_adaptation(rows),
        "latency_ms": statistics.median(r["latency_ms"] for r in rows),
        "learning_curve": curve(rows),
    }


def run_longitudinal(dataset, verifier, root: Path, run_id: str) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    repetitions = [
        run_regime(dataset, verifier, regime, seed, root, run_id) for seed in SEEDS for regime in REGIMES
    ]
    aggregate = {}
    for regime in REGIMES:
        runs = [r["metrics"] for r in repetitions if r["regime"] == regime]
        aggregate[regime] = {}
        for key in (
            "task_success",
            "knowledge_transfer",
            "harmful_retrieval",
            "cold_agent_success",
            "cold_agent_transfer",
            "holdout_success",
            "false_acceptance",
        ):
            total = ratio(sum(r[key]["numerator"] for r in runs), sum(r[key]["denominator"] for r in runs))
            values = [r[key]["value"] for r in runs if r[key]["value"] is not None]
            aggregate[regime][key] = {
                **total,
                "repeat_min": min(values) if values else None,
                "repeat_max": max(values) if values else None,
            }
        for key in (
            "duplicate_diagnostic_steps",
            "diagnostic_steps",
            "action_attempts",
            "private_recalls",
            "latency_ms",
            "tasks_to_80_percent",
        ):
            values = [r[key] for r in runs if r[key] is not None]
            aggregate[regime][key] = {
                "median": statistics.median(values) if values else None,
                "min": min(values) if values else None,
                "max": max(values) if values else None,
                "reached": len(values),
            }
    return {
        "version": "longitudinal-v1",
        "schedule_sha256": hashlib.sha256(
            json.dumps([schedule(seed) for seed in SEEDS], sort_keys=True).encode()
        ).hexdigest(),
        "seeds": list(SEEDS),
        "tasks_per_repeat": TASK_COUNT,
        "join_points": {agent: join + 1 for agent, join in JOIN_POINTS.items()},
        "planner": "deterministic fixed-policy-v2",
        "tool_budget": BUDGET,
        "adaptation_window": WINDOW,
        "metrics": aggregate,
        "repetitions": repetitions,
        "limitations": [
            "Cold agents have no private episodes at their first task; subsequent tasks may recall their own observed results.",
            "Shared retrieval is tried before private recall and diagnosis under identical action budgets.",
            "Controlled fixtures and deterministic fault-specific planner; this does not measure live LLM or model-weight learning.",
            "Holdout fixture variants are introduced after the warm-up but can subsequently be remembered.",
            "Repeat ranges describe the three seeded schedules, not statistical confidence intervals.",
            "Token usage is unavailable because no model is called.",
        ],
    }
