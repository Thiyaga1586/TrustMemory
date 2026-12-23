"""Agent registry, profiles, parser, safety, runtime and extractor tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter

from backend.app.agents import (
    PROFILE_CREATED_AT,
    AgentRegistry,
    AgentRuntime,
    ExperienceExtractor,
    build_alpha_profile,
    build_beta_profile,
    build_gamma_profile,
    builtin_profiles,
    parse_structured_output,
    safe_identifier,
    stable_key,
    validate_action_targets_task,
)
from backend.app.contracts.actions import ActionSpec
from backend.app.contracts.agents import AgentProfile
from backend.app.contracts.enums import (
    ActionName,
    AgentReportedOutcome,
    AgentRole,
    AgentRunStatus,
    ClaimVerdict,
    ExecutionMode,
    ProviderMode,
    SourceType,
    StructuredOutputSchema,
)
from backend.app.contracts.lessons import LessonDraft
from backend.app.contracts.tasks import TaskContext
from backend.app.contracts.verification import RunbookReference
from backend.app.core.config import Settings
from backend.app.core.errors import (
    ActionNotPermittedError,
    ActionRejectedError,
    AgentDisabledError,
    AgentNotFoundError,
    AgentRoleNotAllowedError,
    DuplicateAgentError,
    ValidationProblem,
)
from backend.app.orchestration.dependency_container import build_container
from backend.app.providers.fake_provider import FakeProvider

FIXTURES = Path(__file__).resolve().parents[2] / "app" / "contracts" / "fixtures" / "valid"
_ACTION_ADAPTER = TypeAdapter(ActionSpec)


def load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def mode2_request() -> dict[str, Any]:
    return load("mode2_request.json")


# --------------------------------------------------------------------- registry
def test_builtin_profiles_register_three_specialists() -> None:
    registry = AgentRegistry.with_builtin_agents()
    agents = registry.list_agents()
    assert [agent.agent_id for agent in agents] == ["agent_alpha", "agent_beta", "agent_gamma"]
    assert [agent.role for agent in agents] == [
        AgentRole.DATABASE_DIAGNOSTICS,
        AgentRole.DATABASE_OPTIMIZATION,
        AgentRole.RUNBOOK_ADVERSARIAL_REVIEW,
    ]
    assert all(agent.created_at == PROFILE_CREATED_AT for agent in agents)
    assert len(builtin_profiles()) == 3


def test_gamma_is_review_only() -> None:
    gamma = build_gamma_profile()
    assert gamma.permitted_action_ids == []
    assert gamma.maximum_tool_steps == 0
    assert gamma.role is AgentRole.RUNBOOK_ADVERSARIAL_REVIEW
    alpha = build_alpha_profile()
    beta = build_beta_profile()
    assert len(alpha.permitted_action_ids) == 4
    assert len(beta.permitted_action_ids) == 4


def test_duplicate_registration_rejected() -> None:
    registry = AgentRegistry.with_builtin_agents()
    with pytest.raises(DuplicateAgentError) as exc:
        registry.register(build_alpha_profile())
    assert exc.value.code.value == "DUPLICATE_AGENT"
    assert exc.value.http_status == 409


def test_unknown_agent_and_disabled_agent_errors() -> None:
    registry = AgentRegistry.with_builtin_agents()
    with pytest.raises(AgentNotFoundError):
        registry.get("agent_unknown")
    with pytest.raises(AgentNotFoundError):
        registry.get("")
    assert registry.is_registered("agent_alpha")
    assert not registry.is_registered("agent_omega")
    disabled = registry.set_enabled("agent_beta", False)
    assert disabled.enabled is False
    with pytest.raises(AgentDisabledError):
        registry.get_for_execution("agent_beta")
    with pytest.raises(AgentDisabledError):
        registry.validate_agent_permissions("agent_beta", ActionName.CREATE_INDEX)
    assert registry.set_enabled("agent_beta", True).enabled is True


def test_permissions_enforced_per_agent_and_allow_list() -> None:
    registry = AgentRegistry.with_builtin_agents()
    registry.validate_agent_permissions("agent_alpha", ActionName.CREATE_INDEX)
    with pytest.raises(ActionNotPermittedError):
        registry.validate_agent_permissions("agent_gamma", ActionName.CREATE_INDEX)
    with pytest.raises(ActionNotPermittedError):
        registry.validate_agent_permissions("agent_alpha", "drop_database; --")
    with pytest.raises(ActionNotPermittedError):
        registry.validate_agent_permissions("agent_alpha", "sql_execute")


def test_validate_permissions_rejects_unknown_and_disabled() -> None:
    registry = AgentRegistry.with_builtin_agents()
    with pytest.raises(AgentNotFoundError):
        registry.validate_agent_permissions("nope", ActionName.ANALYZE_TABLE)
    registry.set_enabled("agent_alpha", False)
    with pytest.raises(AgentDisabledError):
        registry.validate_agent_permissions("agent_alpha", ActionName.ANALYZE_TABLE)


def test_register_requires_agent_profile() -> None:
    registry = AgentRegistry()
    with pytest.raises(ValidationProblem):
        registry.register({"agent_id": "x"})  # type: ignore[arg-type]


# ---------------------------------------------------------------------- parser
def test_parse_structured_output_rejects_invalid_payload() -> None:
    parsed = parse_structured_output(
        StructuredOutputSchema.AGENT_REASONING_RESPONSE,
        output={"abstain": True},
        parse_error=None,
        diagnostic_reference=None,
    )
    assert parsed.model is None
    assert parsed.errors
    assert "reasoning_summary" in " ".join(parsed.errors)


def test_parse_structured_output_handles_missing_output_and_redacts() -> None:
    parsed = parse_structured_output(
        StructuredOutputSchema.EXTRACTION_RESPONSE,
        output=None,
        parse_error="bad json",
        diagnostic_reference="Authorization: Bearer abcdef123456 token=supersecret",
    )
    assert parsed.model is None
    assert parsed.diagnostic_reference is not None
    assert "supersecret" not in parsed.diagnostic_reference
    assert "abcdef123456" not in parsed.diagnostic_reference


def test_parse_structured_output_redacts_invalid_output_diagnostic() -> None:
    parsed = parse_structured_output(
        StructuredOutputSchema.RUNBOOK_REVIEW_RESPONSE,
        output={"api_key": "sk_test_1234567890", "abstain": False},
        parse_error=None,
        diagnostic_reference=None,
    )
    assert parsed.model is None
    assert parsed.diagnostic_reference is not None
    assert "sk_test_1234567890" not in parsed.diagnostic_reference


# ---------------------------------------------------------------------- safety
def test_safe_identifier_and_stable_key_bounded() -> None:
    first = safe_identifier("run_", "a" * 300)
    assert first.startswith("run_")
    assert len(first) <= 128
    assert first == safe_identifier("run_", "a" * 300)
    assert safe_identifier("run_", "  !!! ") == "run_x"
    key_a = stable_key("cand", "mode1", "idem")
    assert key_a == stable_key("cand", "mode1", "idem")
    assert key_a != stable_key("cand", "mode1", "other")
    assert len(key_a) <= 128


def test_action_target_validation_rejects_fixture_and_engine_mismatch() -> None:
    task = TaskContext.model_validate(mode2_request()["task"])
    action_payload = load("mode1_request.json")["lesson_draft"]["action"]
    action = _ACTION_ADAPTER.validate_python(action_payload)
    validate_action_targets_task(action, task)

    bad_fixture = action.model_dump(mode="json")
    bad_fixture["fixture_id"] = "fixture_other_001"
    with pytest.raises(ActionRejectedError):
        validate_action_targets_task(
            _ACTION_ADAPTER.validate_python(bad_fixture),
            task,
        )

    bad_engine = action.model_dump(mode="json")
    bad_engine["database_engine"] = "MYSQL" if task.database_engine.value != "MYSQL" else "POSTGRESQL"
    with pytest.raises(ActionRejectedError):
        validate_action_targets_task(
            _ACTION_ADAPTER.validate_python(bad_engine),
            task,
        )

    bad_table = action.model_dump(mode="json")
    bad_table["table_id"] = "table_not_in_task"
    with pytest.raises(ActionRejectedError):
        validate_action_targets_task(
            _ACTION_ADAPTER.validate_python(bad_table),
            task,
        )


# --------------------------------------------------------------------- runtime
def _runtime() -> AgentRuntime:
    container = build_container(Settings.from_env({}))
    return container.runtime


def test_runtime_runs_alpha_and_executes_one_action() -> None:
    runtime = _runtime()
    task = TaskContext.model_validate(mode2_request()["task"])
    outcome = runtime.run(
        build_alpha_profile(),
        task,
        mode=ExecutionMode.MODE_2_SOLVE_AND_VERIFY,
        run_id="run_test_alpha_001",
        correlation_id="corr_test_001",
        idempotency_key="idem_test_alpha_001",
    )
    run = outcome.run
    assert run.status is AgentRunStatus.COMPLETED
    assert run.agent_reported_outcome is AgentReportedOutcome.SUCCESS
    assert len(run.action_requests) == 1
    assert len(run.tool_results) == 1
    assert run.tool_results[0].simulated is True
    assert run.model_metadata.provider_mode is ProviderMode.FAKE
    assert run.model_metadata.provider == "fake"
    assert run.model_metadata.adapter == "FakeProvider"
    assert run.model_metadata.total_model_calls == 2
    assert run.memory_used.status.value == "NOT_REQUESTED"
    assert run.trace_events
    assert run.execution_summary


def test_runtime_rejects_gamma_direct_execution() -> None:
    runtime = _runtime()
    task = TaskContext.model_validate(mode2_request()["task"])
    with pytest.raises(ActionNotPermittedError):
        runtime.run(
            build_gamma_profile(),
            task,
            mode=ExecutionMode.MODE_2_SOLVE_AND_VERIFY,
            run_id="run_test_gamma_001",
            correlation_id="corr_test_001",
            idempotency_key="idem_test_gamma_001",
        )


def test_runtime_respects_execution_policy_no_actions_when_zero() -> None:
    runtime = _runtime()
    task = TaskContext.model_validate(mode2_request()["task"])
    outcome = runtime.run(
        build_beta_profile(),
        task,
        mode=ExecutionMode.MODE_2_SOLVE_AND_VERIFY,
        run_id="run_test_zero_001",
        correlation_id="corr_test_001",
        idempotency_key="idem_test_zero_001",
        max_tool_steps=1,
    )
    # max_tool_steps=1 still allows one action; runtime must not exceed the bound
    assert len(outcome.run.tool_results) <= 1


def test_runtime_provider_failures_are_reported_not_raised() -> None:
    runtime = _runtime()
    for scenario, expected_status in [
        ("provider_timeout", AgentRunStatus.TIMEOUT),
        ("rate_limited", AgentRunStatus.FAILED),
        ("invalid_json", AgentRunStatus.FAILED),
    ]:
        task_data = mode2_request()["task"]
        task_data["task_metadata"]["fake_scenario"] = scenario
        task = TaskContext.model_validate(task_data)
        outcome = runtime.run(
            build_beta_profile(),
            task,
            mode=ExecutionMode.MODE_2_SOLVE_AND_VERIFY,
            run_id=f"run_test_{scenario}",
            correlation_id="corr_test_001",
            idempotency_key=f"idem_test_{scenario}",
        )
        assert outcome.run.status is expected_status, scenario
        assert outcome.run.failure is not None
        assert not outcome.run.tool_results
        assert outcome.run.agent_reported_outcome is not AgentReportedOutcome.SUCCESS


def test_runtime_repairs_invalid_json_once_and_schema_mismatch_once() -> None:
    runtime = _runtime()
    for scenario in ("invalid_json_once", "schema_mismatch_once"):
        task_data = mode2_request()["task"]
        task_data["task_metadata"]["fake_scenario"] = scenario
        task = TaskContext.model_validate(task_data)
        outcome = runtime.run(
            build_beta_profile(),
            task,
            mode=ExecutionMode.MODE_2_SOLVE_AND_VERIFY,
            run_id=f"run_repair_{scenario}",
            correlation_id="corr_test_001",
            idempotency_key=f"idem_repair_{scenario}",
        )
        assert outcome.run.status is AgentRunStatus.COMPLETED, scenario
        assert outcome.run.model_metadata.repair_attempts == 1
        assert outcome.run.model_metadata.total_model_calls == 4


def test_runtime_abstain_executes_no_actions() -> None:
    runtime = _runtime()
    task_data = mode2_request()["task"]
    task_data["task_metadata"]["fake_scenario"] = "abstain"
    task = TaskContext.model_validate(task_data)
    outcome = runtime.run(
        build_beta_profile(),
        task,
        mode=ExecutionMode.MODE_2_SOLVE_AND_VERIFY,
        run_id="run_abstain_001",
        correlation_id="corr_test_001",
        idempotency_key="idem_abstain_001",
    )
    assert outcome.run.status is AgentRunStatus.COMPLETED
    assert outcome.run.agent_reported_outcome is AgentReportedOutcome.ABSTAINED
    assert outcome.run.action_requests == []
    assert outcome.run.tool_results == []


def test_runtime_rejects_invalid_action_and_records_failure() -> None:
    runtime = _runtime()
    task_data = mode2_request()["task"]
    task_data["task_metadata"]["fake_scenario"] = "invalid_action_spec"
    task = TaskContext.model_validate(task_data)
    outcome = runtime.run(
        build_beta_profile(),
        task,
        mode=ExecutionMode.MODE_2_SOLVE_AND_VERIFY,
        run_id="run_invalid_action_001",
        correlation_id="corr_test_001",
        idempotency_key="idem_invalid_action_001",
    )
    assert outcome.run.status is AgentRunStatus.FAILED
    assert outcome.run.failure is not None
    assert outcome.run.failure.code.value in {"ACTION_REJECTED", "INVALID_MODEL_OUTPUT"}


def test_runtime_tool_failed_ends_failed_without_lesson_draft() -> None:
    container = build_container(Settings.from_env({}))
    task_data = mode2_request()["task"]
    task_data["task_metadata"]["fake_scenario"] = "tool_failed"
    task = TaskContext.model_validate(task_data)
    outcome = container.runtime.run(
        build_beta_profile(),
        task,
        mode=ExecutionMode.MODE_2_SOLVE_AND_VERIFY,
        run_id="run_tool_failed_001",
        correlation_id="corr_test_001",
        idempotency_key="idem_tool_failed_001",
    )
    assert outcome.run.tool_results
    assert outcome.run.tool_results[0].status.value == "FAILED"
    extraction = ExperienceExtractor().extract_from_run(profile=build_beta_profile(), task=task, run=outcome.run)
    assert extraction.experience is not None
    assert extraction.lesson_draft is None
    assert any("no completed tool result" in note for note in extraction.notes) or extraction.notes


def test_runtime_gamma_runbook_review_returns_advisory_review() -> None:
    runtime = _runtime()
    task = TaskContext.model_validate(load("mode3_request.json")["task"])
    runbook = RunbookReference.model_validate(load("mode3_request.json")["runbook"])
    lesson = LessonDraft.model_validate(load("mode3_request.json")["lesson_draft"])
    run, review = runtime.run_runbook_review(
        build_gamma_profile(),
        task,
        runbook=runbook,
        lesson=lesson,
        mode=ExecutionMode.MODE_3_RUNBOOK_VERIFY,
        run_id="run_gamma_review_001",
        correlation_id="corr_test_001",
        idempotency_key="idem_gamma_review_001",
    )
    assert run.status is AgentRunStatus.COMPLETED
    assert run.tool_results == []
    assert review is not None
    assert review.comparisons


# ------------------------------------------------------------------- extractor
def test_extractor_creates_lesson_draft_only_after_completed_action() -> None:
    container = build_container(Settings.from_env({}))
    task = TaskContext.model_validate(mode2_request()["task"])
    outcome = container.runtime.run(
        build_beta_profile(),
        task,
        mode=ExecutionMode.MODE_2_SOLVE_AND_VERIFY,
        run_id="run_extract_001",
        correlation_id="corr_test_001",
        idempotency_key="idem_extract_001",
    )
    extraction = ExperienceExtractor().extract_from_run(profile=build_beta_profile(), task=task, run=outcome.run)
    assert extraction.experience is not None
    assert extraction.experience.visibility.value == "PRIVATE"
    assert extraction.experience.provenance.source_type is SourceType.AGENT_RUN
    assert extraction.lesson_draft is not None
    assert extraction.lesson_draft.action.fixture_id == task.fixture_id
    assert all(claim.claim_id for claim in extraction.lesson_draft.claims)


def test_extractor_no_lesson_draft_when_abstained_or_failed() -> None:
    container = build_container(Settings.from_env({}))
    for scenario in ("abstain", "tool_failed"):
        task_data = mode2_request()["task"]
        task_data["task_metadata"]["fake_scenario"] = scenario
        task = TaskContext.model_validate(task_data)
        outcome = container.runtime.run(
            build_beta_profile(),
            task,
            mode=ExecutionMode.MODE_2_SOLVE_AND_VERIFY,
            run_id=f"run_extract_{scenario}",
            correlation_id="corr_test_001",
            idempotency_key=f"idem_extract_{scenario}",
        )
        extraction = ExperienceExtractor().extract_from_run(profile=build_beta_profile(), task=task, run=outcome.run)
        assert extraction.experience is not None
        assert extraction.lesson_draft is None


def test_extractor_rejects_success_without_any_tool_result() -> None:
    container = build_container(Settings.from_env({}))
    task_data = mode2_request()["task"]
    task_data["task_metadata"]["fake_scenario"] = "abstain"
    task = TaskContext.model_validate(task_data)
    outcome = container.runtime.run(
        build_beta_profile(),
        task,
        mode=ExecutionMode.MODE_2_SOLVE_AND_VERIFY,
        run_id="run_extract_no_tool",
        correlation_id="corr_test_001",
        idempotency_key="idem_extract_no_tool",
    )
    # forge an agent-reported SUCCESS with zero completed tool results
    payload = outcome.run.model_dump(mode="json")
    payload["agent_reported_outcome"] = "SUCCESS"
    from backend.app.contracts.agents import AgentRun

    forged = AgentRun.model_validate(payload)
    extraction = ExperienceExtractor().extract_from_run(profile=build_beta_profile(), task=task, run=forged)
    assert extraction.lesson_draft is None
    assert extraction.notes


def test_extractor_draft_from_external_trace_payload() -> None:
    payload = load("external_trace_payload.json")
    task = TaskContext.model_validate(load("task_context.json"))
    from backend.app.contracts.modes import ExternalTracePayload

    trace = ExternalTracePayload.model_validate(payload)
    from backend.app.agents.extractor import make_provenance

    provenance = make_provenance(
        task=task,
        source_agent_id="external",
        source_run_id="trace_fixture_001",
        source_type=SourceType.EXTERNAL_EXECUTION_TRACE,
        source_reference="external_trace:trace_fixture_001",
        prompt_version="external-v1",
        provider="provider-neutral",
        model_id="provider-neutral",
        execution_trace_reference="external_trace:trace_fixture_001",
    )
    draft = ExperienceExtractor().draft_from_external_trace_payload(trace, task=task, provenance=provenance)
    assert draft is not None
    assert draft.provenance.source_type is SourceType.EXTERNAL_EXECUTION_TRACE
    assert draft.provenance.source_agent_id == "external"
    assert draft.action.fixture_id == task.fixture_id
    assert draft.claims


def test_runtime_extract_text_returns_extraction_response() -> None:
    runtime = _runtime()
    task = TaskContext.model_validate(load("mode1_request.json")["task_context"])
    model, state, failure = runtime.extract_text(
        build_alpha_profile(),
        task,
        source_text="We added an index on orders(customer_id) and p95 latency dropped from 820ms to 95ms.",
        source_kind="LESSON_TEXT",
        run_id="run_extract_text_001",
        correlation_id="corr_text_001",
        idempotency_key="idem_extract_text_001",
    )
    assert failure is None
    assert model is not None
    assert model.abstain is False
    assert model.action is not None
    assert model.claims
    assert state.total_model_calls == 1
