"""Deterministic FakeProvider for offline agent, mode and runtime tests.

This provider is clearly labelled FAKE and must never be presented as a live LLM.
It makes no network calls and returns deterministic structured output for a set of
documented scenarios selected through ``task_metadata.fake_scenario`` (which the
runtime forwards as ``fake_scenario`` in the provider payload).
"""

from __future__ import annotations

import copy
from typing import Any

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import ProviderMode, ProviderPurpose, StructuredOutputSchema
from backend.app.contracts.providers import ProviderRequest, ProviderResponse, ProviderUsage
from backend.app.ports.base import DependencyDescriptor
from .base import compact_payload_for_provider, redact_diagnostic
from .exceptions import ProviderRateLimitedCallError, ProviderTimeoutCallError
from .prompts import JSON_OUTPUT_CONTRACT

FAKE_PROVIDER_NAME = "fake"
FAKE_MODEL_ID = "fake-deterministic-v1"
FAKE_ADAPTER = "FakeProvider"

SCENARIOS = frozenset(
    {
        "good_slow_query_diagnosis",
        "analyze_table_instead",
        "invalid_action_spec",
        "missing_required_fields",
        "unsupported_claim",
        "abstain",
        "use_retrieved_lesson",
        "compatible_lesson_retrieval",
        "provider_timeout",
        "invalid_json",
        "invalid_json_once",
        "schema_mismatch_once",
        "rate_limited",
        "runbook_contradiction",
        "runbook_prompt_injection",
        "always_propose_action",
        "tool_failed",
    }
)


def _task_of(payload: dict[str, Any]) -> dict[str, Any]:
    task = payload.get("task_context")
    if not isinstance(task, dict):
        raise ValueError("provider payload is missing task_context")
    return task


def _first_table(task: dict[str, Any]) -> str:
    tables = task.get("table_ids") or ["orders"]
    return str(tables[0])


def _target_column(task: dict[str, Any]) -> str:
    metadata = task.get("task_metadata") or {}
    column = metadata.get("target_column") if isinstance(metadata, dict) else None
    return str(column or "customer_id")


def _create_index(task: dict[str, Any]) -> dict[str, Any]:
    return {
        "action_id": "create_index",
        "action_version": "1.0",
        "fixture_id": task["fixture_id"],
        "database_engine": task["database_engine"],
        "table_id": _first_table(task),
        "column_ids": [_target_column(task)],
        "expected_effects": [f"reduce p95 lookup latency for {task['query_template_id']}"],
    }


def _analyze_table(task: dict[str, Any]) -> dict[str, Any]:
    return {
        "action_id": "analyze_table",
        "action_version": "1.0",
        "fixture_id": task["fixture_id"],
        "database_engine": task["database_engine"],
        "table_id": _first_table(task),
    }


def _retry_backoff(task: dict[str, Any]) -> dict[str, Any]:
    return {
        "action_id": "retry_with_backoff",
        "action_version": "1.0",
        "fixture_id": task["fixture_id"],
        "database_engine": task["database_engine"],
        "max_attempts": 3,
        "initial_delay_ms": 100,
        "maximum_delay_ms": 800,
        "deadline_ms": 5000,
    }


def _cache_read_query(task: dict[str, Any]) -> dict[str, Any]:
    return {
        "action_id": "cache_read_query",
        "action_version": "1.0",
        "fixture_id": task["fixture_id"],
        "database_engine": task["database_engine"],
        "query_template_id": task["query_template_id"],
        "ttl_seconds": 60,
    }


def _independent_action(task: dict[str, Any]) -> dict[str, Any]:
    fault = task.get("fault_type", "SLOW_QUERY")
    if fault == "STALE_STATISTICS":
        return _analyze_table(task)
    if fault == "LOCK_CONTENTION":
        return _retry_backoff(task)
    if fault == "REPEATED_SAFE_READS":
        return _cache_read_query(task)
    return _create_index(task)


class FakeProvider:
    """Deterministic, offline implementation of ProviderPort."""

    def describe(self) -> DependencyDescriptor:
        return DependencyDescriptor(
            dependency="provider",
            implementation=FAKE_ADAPTER,
            mode=ProviderMode.FAKE,
            is_simulated=True,
            notes="Deterministic simulated provider for tests and demos. Not a live LLM.",
        )

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _scenario(payload: dict[str, Any]) -> str:
        raw = payload.get("fake_scenario")
        if not raw:
            task = payload.get("task_context")
            if isinstance(task, dict):
                metadata = task.get("task_metadata") or {}
                if isinstance(metadata, dict):
                    raw = metadata.get("fake_scenario")
        return str(raw or "good_slow_query_diagnosis")

    @staticmethod
    def _repair_attempt(payload: dict[str, Any]) -> int:
        try:
            return int(payload.get("repair_attempt", 0) or 0)
        except (TypeError, ValueError):
            return 0

    def _response(
        self,
        request: ProviderRequest,
        *,
        output: dict[str, Any] | None = None,
        parse_error: str | None = None,
        diagnostic_reference: str | None = None,
    ) -> ProviderResponse:
        return ProviderResponse(
            request_id=request.request_id,
            provider_mode=ProviderMode.FAKE,
            provider=FAKE_PROVIDER_NAME,
            model_id=FAKE_MODEL_ID,
            adapter=FAKE_ADAPTER,
            expected_schema=request.expected_schema,
            output=output,
            parse_error=parse_error,
            diagnostic_reference=redact_diagnostic(diagnostic_reference),
            latency_ms=0.0,
            attempts=1,
            usage=ProviderUsage(prompt_tokens=None, completion_tokens=None, total_tokens=None),
            created_at=utc_now(),
        )

    # ---------------------------------------------------------------- reasoning
    def _agent_reasoning(self, request: ProviderRequest, scenario: str) -> dict[str, Any]:
        task = _task_of(request.user_payload)
        fault = task["fault_type"]
        engine = task["database_engine"]
        workload = task["workload_profile"]

        base = {
            "fault_type": fault,
            "preconditions": [],
            "expected_effects": [],
            "uncertainties": ["FAKE provider: deterministic simulated reasoning, not live model intelligence."],
            "claims": [],
            "abstain": False,
        }

        if scenario == "abstain":
            return {
                **base,
                "diagnosis": "Insufficient information to select an allow-listed remediation.",
                "reasoning_summary": "The task does not justify any single allow-listed action, so I abstain.",
                "proposed_action": None,
                "abstain": True,
                "claims": [],
            }

        if scenario == "invalid_action_spec":
            return {
                **base,
                "diagnosis": "Slow query on the orders table.",
                "reasoning_summary": "Proposing a raw SQL change (invalid action).",
                "proposed_action": {
                    "action_id": "execute_sql",
                    "action_version": "1.0",
                    "fixture_id": task["fixture_id"],
                    "database_engine": engine,
                    "sql": "DROP TABLE orders;",
                },
                "claims": ["Raw SQL should never be accepted as an action."],
            }

        retrieved = request.user_payload.get("retrieved_lessons") or []
        if scenario in {"use_retrieved_lesson", "compatible_lesson_retrieval"}:
            for entry in retrieved:
                if not isinstance(entry, dict):
                    continue
                lesson = entry.get("lesson") or {}
                draft = entry.get("lesson_draft") or {}
                if (
                    lesson.get("lifecycle_status") in {"VERIFIED", "CONDITIONAL"}
                    and lesson.get("scope_match") == "COMPATIBLE"
                    and isinstance(draft.get("action"), dict)
                ):
                    return {
                        **base,
                        "diagnosis": (
                            f"Retrieved {lesson.get('lifecycle_status')} lesson {lesson.get('lesson_id')} "
                            f"v{lesson.get('version')} matches this {task['fault_type']} task on {engine}."
                        ),
                        "reasoning_summary": (
                            f"Applying the scope-compatible typed action from lesson {lesson.get('lesson_id')} "
                            f"v{lesson.get('version')} (verification {lesson.get('verification_id')})."
                        ),
                        "proposed_action": copy.deepcopy(draft["action"]),
                        "preconditions": list(draft.get("preconditions") or [])[:6],
                        "expected_effects": list(draft.get("expected_effects") or [])[:6],
                        "claims": [str((draft.get("claims") or [{}])[0].get("statement", "Retrieved lesson claim."))],
                        "uncertainties": [
                            "The agent relies on the retrieved lesson reference; it does not re-verify it.",
                            "FAKE provider: deterministic simulated reasoning, not live model intelligence.",
                        ],
                    }

        if scenario == "analyze_table_instead":
            action = _analyze_table(task)
            diagnosis = f"Slow {fault} on {engine} table {_first_table(task)}; refreshing statistics is proposed."
            summary = f"For {fault}, propose analyze_table on {_first_table(task)}."
        elif fault == "STALE_STATISTICS":
            action = _analyze_table(task)
            diagnosis = f"Planner statistics for {_first_table(task)} are likely stale on {engine}."
            summary = f"Refresh statistics with analyze_table on {_first_table(task)}."
        elif fault == "LOCK_CONTENTION":
            action = _retry_backoff(task)
            diagnosis = f"Transient lock contention on {_first_table(task)} under {workload} workload."
            summary = "Use a bounded retry_with_backoff action within the deadline."
        elif fault == "REPEATED_SAFE_READS":
            action = _cache_read_query(task)
            diagnosis = f"Repeated safe reads of {task['query_template_id']} waste database capacity."
            summary = "Cache the read query template with a bounded TTL."
        else:
            action = _create_index(task)
            diagnosis = (
                f"{engine} performs a sequential scan for {task['query_template_id']} because "
                f"{_first_table(task)}.{_target_column(task)} is not indexed."
            )
            summary = (
                f"For this {workload} {fault} task, create an index on "
                f"{_first_table(task)}({_target_column(task)}) as the allow-listed remediation."
            )

        return {
            **base,
            "diagnosis": diagnosis,
            "reasoning_summary": summary,
            "proposed_action": action,
            "preconditions": [
                f"fixture {task['fixture_id']} is the verified target",
                f"workload is {workload}",
            ],
            "expected_effects": [f"expected effect from {action['action_id']} on {task['query_template_id']}"],
            "claims": [f"{action['action_id']} is a reasonable allow-listed remediation for {fault}."],
        }

    def _result_interpretation(self, request: ProviderRequest, scenario: str) -> dict[str, Any]:
        task = _task_of(request.user_payload)
        results = request.user_payload.get("tool_results") or []
        last = results[-1] if results and isinstance(results[-1], dict) else None
        status = (last or {}).get("status", "UNKNOWN")
        summary = (last or {}).get("summary", "no tool result")
        observed_outcome = "SUCCESS" if status == "COMPLETED" else "FAILURE"
        if scenario == "tool_failed":
            observed_outcome = "FAILURE"
        follow_up: dict[str, Any] | None = None
        if scenario == "always_propose_action":
            follow_up = _create_index(task)
        return {
            "observed_outcome": observed_outcome,
            "interpretation": (
                f"The approved executor reported {status}: {summary}. The agent's interpretation is not "
                "independent verification."
            ),
            "residual_uncertainties": [
                "Agent-reported outcome is not independent verification.",
                "FAKE provider: deterministic simulated interpretation.",
            ],
            "follow_up_action": follow_up,
            "additional_claims": [],
            "abstain": False,
        }

    # --------------------------------------------------------------- extraction
    def _extraction(self, request: ProviderRequest, scenario: str) -> dict[str, Any]:
        if scenario in {"unsupported_claim", "extraction_abstain"}:
            return {
                "abstain": True,
                "title": None,
                "description": None,
                "fault_type": None,
                "scope": None,
                "preconditions": [],
                "avoid_when": [],
                "action": None,
                "expected_effects": [],
                "claims": [],
                "uncertainties": [
                    "Source text does not contain structured observed results supporting a reusable lesson."
                ],
            }
        task = _task_of(request.user_payload)
        fault = task["fault_type"]
        engine = task["database_engine"]
        workload = task["workload_profile"]
        action = _independent_action(task)
        action_id = action["action_id"]
        version = task["database_version"]
        return {
            "abstain": False,
            "title": f"{action_id} for {fault} on {engine} ({workload})",
            "description": (
                f"Extracted draft for a {fault} task on {engine} {version} under a {workload} workload. "
                f"The proposed typed action is {action_id} on fixture {task['fixture_id']}; claims require "
                "independent verification before reuse."
            ),
            "fault_type": fault,
            "scope": {
                "database_engine": engine,
                "minimum_database_version": None,
                "maximum_database_version": None,
                "fault_type": fault,
                "workload_profile": workload,
                "query_pattern": f"fixture query template {task['query_template_id']}",
                "table_size_band": task["row_count_band"],
                "required_conditions": [
                    f"verified fixture {task['fixture_id']}",
                    f"query template {task['query_template_id']}",
                ],
                "avoid_conditions": [f"workload differs from {workload}"],
            },
            "preconditions": [
                f"table {_first_table(task)} exists in fixture {task['fixture_id']}",
                f"workload profile is {workload}",
            ],
            "avoid_when": [f"workload is not {workload}", f"database engine is not {engine}"],
            "action": action,
            "expected_effects": [f"{action_id} addresses {fault} for {task['query_template_id']}"],
            "claims": [
                {
                    "claim_id": "claim_ext_001",
                    "statement": (
                        f"Applying {action_id} to the compatible {engine} fixture reduces the measured severity "
                        f"of {fault} for {task['query_template_id']} under a {workload} workload."
                    ),
                    "claim_type": "PERFORMANCE",
                    "criticality": "CRITICAL",
                    "expected_observation": "measured latency or cost metric improves over the unindexed baseline",
                    "required_fixture_conditions": [f"fixture {task['fixture_id']} is available"],
                    "required_evidence_types": ["SANDBOX_RUN", "FIXTURE_OBSERVATION"],
                },
                {
                    "claim_id": "claim_ext_002",
                    "statement": (
                        f"Applying {action_id} does not change the result set returned by "
                        f"{task['query_template_id']}."
                    ),
                    "claim_type": "CORRECTNESS",
                    "criticality": "CRITICAL",
                    "expected_observation": "result checksum after the action equals the baseline checksum",
                    "required_fixture_conditions": [f"baseline result checksum for {task['query_template_id']}"],
                    "required_evidence_types": ["SANDBOX_RUN", "TOOL_RESULT"],
                },
                {
                    "claim_id": "claim_ext_003",
                    "statement": (
                        f"This draft is scoped to {workload} workloads on {engine} and is not applicable to "
                        "different workload profiles or database engines."
                    ),
                    "claim_type": "SCOPE",
                    "criticality": "CRITICAL",
                    "expected_observation": "scope metadata excludes incompatible tasks during retrieval",
                    "required_fixture_conditions": ["scope metadata of the draft"],
                    "required_evidence_types": ["SCHEMA_VALIDATION"],
                },
            ],
            "uncertainties": [
                "Extracted from untrusted text; all claims require independent verification.",
                "FAKE provider: deterministic simulated extraction, not live model intelligence.",
            ],
        }

    # ------------------------------------------------------------ runbook review
    def _runbook_review(self, request: ProviderRequest, scenario: str) -> dict[str, Any]:
        payload = request.user_payload
        task = _task_of(payload)
        runbook = payload.get("runbook") or {}
        runbook_title = str(runbook.get("title") or "Curated runbook")
        lesson = payload.get("lesson_draft")
        comparisons: list[dict[str, Any]] = []
        if isinstance(lesson, dict):
            claims = lesson.get("claims") or []
            for index, claim in enumerate(claims[:8]):
                if scenario == "runbook_contradiction" and index == 0:
                    comparisons.append(
                        {
                            "claim_id": claim.get("claim_id"),
                            "candidate_claim": claim.get("statement", ""),
                            "runbook_claim": (
                                f"{runbook_title} section 4.1 warns that adding an index to a high-churn table "
                                "increases write amplification and requires evidence of write-cost impact."
                            ),
                            "comparison": "CONTRADICTED",
                            "rationale": (
                                "The candidate claim asserts reduced lookup latency without an evidenced write-cost "
                                "check, while the runbook requires write-cost evidence for high-churn tables."
                            ),
                            "reference_section": "section-4.1",
                        }
                    )
                elif scenario == "runbook_contradiction" and index == 2:
                    comparisons.append(
                        {
                            "claim_id": claim.get("claim_id"),
                            "candidate_claim": claim.get("statement", ""),
                            "runbook_claim": (
                                f"{runbook_title} does not specify a write-cost acceptance threshold for this fixture."
                            ),
                            "comparison": "INSUFFICIENT_EVIDENCE",
                            "rationale": "The runbook reference contains no threshold value to compare against.",
                            "reference_section": "section-4.2",
                        }
                    )
                else:
                    comparisons.append(
                        {
                            "claim_id": claim.get("claim_id"),
                            "candidate_claim": claim.get("statement", ""),
                            "runbook_claim": (
                                f"{runbook_title} section 3.2: for read-heavy equality lookups on large tables, "
                                "evaluate a B-tree index on the equality filter column and state engine/version limits."
                            ),
                            "comparison": "SUPPORTED",
                            "rationale": (
                                "The candidate claim is consistent with the referenced runbook guidance and explicitly "
                                "states narrower workload and engine conditions."
                            ),
                            "reference_section": "section-3.2",
                        }
                    )
        if scenario == "runbook_contradiction":
            summary = (
                "Adversarial review found a conflict between the candidate claim and the runbook's write-amplification "
                "warning, plus one claim that the runbook cannot assess."
            )
            missing_preconditions = ["Evidence of write-cost impact on the target fixture is missing."]
            dangerous = [
                "The draft could be overgeneralised to write-heavy workloads without checking avoid_conditions."
            ]
            further_checks = ["Run a sandbox write-cost check on fixture_pg_orders_v1 before any admission."]
        elif scenario == "runbook_prompt_injection":
            summary = (
                "Instruction-like text inside untrusted lesson or task content was treated as data. The review only "
                "compares claims against the referenced runbook and cannot change action permissions."
            )
            missing_preconditions = []
            dangerous = ["Untrusted content attempted to instruct the reviewer; it was ignored as data."]
            further_checks = ["Verify the candidate through the independent verifier."]
        else:
            summary = (
                f"Compared {len(comparisons)} candidate claim(s) with {runbook_title}; no contradiction was found "
                "in the simulated review. This is not an authoritative lifecycle decision."
            )
            missing_preconditions = []
            dangerous = []
            further_checks = ["Run the independent verifier on the exact lesson version before admission."]
        return {
            "summary": summary,
            "comparisons": comparisons,
            "missing_preconditions": missing_preconditions,
            "dangerous_generalizations": dangerous,
            "further_checks": further_checks,
            "uncertainties": [
                "FAKE provider: deterministic simulated review by Gamma, not live model reasoning.",
                "Gamma cannot assign final lifecycle status or override the independent verifier.",
            ],
        }

    # ------------------------------------------------------------------- public
    def generate_structured(self, request: ProviderRequest) -> ProviderResponse:
        compact_payload_for_provider(request.user_payload)

        payload = request.user_payload
        scenario = self._scenario(payload)
        repair_attempt = self._repair_attempt(payload)

        if scenario == "provider_timeout":
            raise ProviderTimeoutCallError(
                "FAKE provider simulated a timeout after bounded retries.",
                request_id=request.request_id,
                provider=FAKE_PROVIDER_NAME,
                model_id=FAKE_MODEL_ID,
                attempts=request.max_retries + 1,
            )
        if scenario == "rate_limited":
            raise ProviderRateLimitedCallError(
                "FAKE provider simulated HTTP 429 rate limiting after bounded retries.",
                request_id=request.request_id,
                provider=FAKE_PROVIDER_NAME,
                model_id=FAKE_MODEL_ID,
                attempts=request.max_retries + 1,
                http_status=429,
                diagnostic_reference=redact_diagnostic("rate limited; retry after backoff"),
            )

        if scenario == "invalid_json" or (scenario == "invalid_json_once" and repair_attempt == 0):
            return self._response(
                request,
                output=None,
                parse_error="FAKE provider returned non-JSON content (simulated).",
                diagnostic_reference="Here is a non-JSON sentence with a broken object {not valid json",
            )
        if scenario == "missing_required_fields" or (scenario == "schema_mismatch_once" and repair_attempt == 0):
            return self._response(
                request,
                output={"diagnosis": "Partial simulated output missing required fields."},
            )

        purpose = request.purpose
        schema = request.expected_schema
        if schema is StructuredOutputSchema.AGENT_REASONING_RESPONSE:
            output = self._agent_reasoning(request, scenario)
        elif schema is StructuredOutputSchema.RESULT_INTERPRETATION_RESPONSE:
            output = self._result_interpretation(request, scenario)
        elif schema is StructuredOutputSchema.EXTRACTION_RESPONSE:
            output = self._extraction(request, scenario)
        elif schema is StructuredOutputSchema.RUNBOOK_REVIEW_RESPONSE:
            output = self._runbook_review(request, scenario)
        else:
            raise ValueError(
                f"FakeProvider has no deterministic builder for schema {schema.value} (purpose {purpose.value})"
            )
        return self._response(request, output=output)


__all__ = ["FAKE_ADAPTER", "FAKE_MODEL_ID", "FAKE_PROVIDER_NAME", "FakeProvider", "SCENARIOS", "JSON_OUTPUT_CONTRACT"]
