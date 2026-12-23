"""Contract tests: every fixture must validate or be rejected as documented."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from backend.app.contracts import (
    ActionProposal,
    ActionSpec,
    AgentExecutionFailure,
    AgentProfile,
    AgentRun,
    AgentStage,
    ClaimAssessment,
    ClaimOutcomeView,
    ClaimVerdict,
    CONTRACT_PACKAGE_VERSION,
    CreateIndexAction,
    ErrorResponse,
    EvidenceRecord,
    EvidenceType,
    ExperienceRecord,
    ExternalTraceInput,
    ExternalTracePayload,
    FixtureRun,
    LessonClaim,
    LessonDraft,
    LessonRecord,
    LessonReference,
    LessonScope,
    Mode1Request,
    Mode2Request,
    Mode3Request,
    ModeResult,
    OutcomeFeedback,
    ProviderRequest,
    ProviderResponse,
    ReferenceEvidence,
    RelevanceComponents,
    RetrievalQuery,
    RetrievalResponse,
    RetrievalResult,
    RunbookClaimComparison,
    RunbookReference,
    RunbookVerificationResult,
    RunRequest,
    RunResponse,
    StarterPack,
    TaskContext,
    ToolExecutionResult,
    TraceEvent,
    TraceEventType,
    VerdictRecommendation,
    VerificationReport,
    Provenance,
    AgentReportedOutcome,
)

FIXTURES = Path(__file__).resolve().parents[2] / "app" / "contracts" / "fixtures"
VALID = FIXTURES / "valid"
INVALID = FIXTURES / "invalid"

ACTION_ADAPTER = TypeAdapter(ActionSpec)

VALID_MODEL_BY_FILE: dict[str, Any] = {
    "task_context.json": TaskContext,
    "task_context_beta.json": TaskContext,
    "agent_profile_alpha.json": AgentProfile,
    "agent_profile_beta.json": AgentProfile,
    "agent_profile_gamma.json": AgentProfile,
    "action_create_index.json": ACTION_ADAPTER,
    "action_analyze_table.json": ACTION_ADAPTER,
    "action_retry_with_backoff.json": ACTION_ADAPTER,
    "action_cache_read_query.json": ACTION_ADAPTER,
    "action_proposal.json": ActionProposal,
    "tool_execution_result.json": ToolExecutionResult,
    "trace_event.json": TraceEvent,
    "agent_run.json": AgentRun,
    "lesson_claim.json": LessonClaim,
    "lesson_scope.json": LessonScope,
    "lesson_draft.json": LessonDraft,
    "lesson_record.json": LessonRecord,
    "lesson_reference.json": LessonReference,
    "provenance.json": Provenance,
    "reference_evidence.json": ReferenceEvidence,
    "experience_record.json": ExperienceRecord,
    "evidence_record.json": EvidenceRecord,
    "claim_assessment.json": ClaimAssessment,
    "fixture_run.json": FixtureRun,
    "verdict_recommendation.json": VerdictRecommendation,
    "verification_report.json": VerificationReport,
    "runbook_reference.json": RunbookReference,
    "runbook_claim_comparison.json": RunbookClaimComparison,
    "runbook_verification_result.json": RunbookVerificationResult,
    "retrieval_query.json": RetrievalQuery,
    "relevance_components.json": RelevanceComponents,
    "retrieval_result.json": RetrievalResult,
    "retrieval_response.json": RetrievalResponse,
    "starter_pack.json": StarterPack,
    "outcome_feedback.json": OutcomeFeedback,
    "external_trace_input.json": ExternalTraceInput,
    "external_trace_payload.json": ExternalTracePayload,
    "mode1_request.json": Mode1Request,
    "mode2_request.json": Mode2Request,
    "mode3_request.json": Mode3Request,
    "mode_result.json": ModeResult,
    "run_request.json": RunRequest,
    "run_response.json": RunResponse,
    "provider_request.json": ProviderRequest,
    "provider_response.json": ProviderResponse,
    "agent_execution_failure.json": AgentExecutionFailure,
    "error_response.json": ErrorResponse,
}

INVALID_MODEL_BY_FILE: dict[str, Any] = {
    "invalid_task_naive_timestamp.json": TaskContext,
    "invalid_lesson_draft_with_status.json": LessonDraft,
    "invalid_action_unknown_id.json": ACTION_ADAPTER,
    "invalid_action_extra_param.json": ACTION_ADAPTER,
    "invalid_lesson_empty_claims.json": LessonDraft,
    "invalid_lesson_missing_provenance.json": LessonDraft,
    "invalid_agent_gamma_with_tools.json": AgentProfile,
    "invalid_agent_profile_secret_config.json": AgentProfile,
    "invalid_verification_fake_unlabeled.json": VerificationReport,
    "invalid_experience_visibility.json": ExperienceRecord,
    "invalid_provider_request_secret.json": ProviderRequest,
    "invalid_action_with_sql_field.json": ACTION_ADAPTER,
}


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _validate(model: Any, raw: Any) -> Any:
    if isinstance(model, TypeAdapter):
        return model.validate_python(raw)
    return model.model_validate(raw)


def test_fixture_registries_cover_every_file() -> None:
    valid_files = {p.name for p in VALID.glob("*.json")}
    invalid_files = {p.name for p in INVALID.glob("*.json")}
    assert valid_files == set(VALID_MODEL_BY_FILE)
    assert invalid_files == set(INVALID_MODEL_BY_FILE)


@pytest.mark.parametrize("filename", sorted(VALID_MODEL_BY_FILE))
def test_valid_fixture_round_trip(filename: str) -> None:
    registry = VALID_MODEL_BY_FILE
    model = registry[filename]
    raw = _load(VALID / filename)
    parsed = _validate(model, raw)
    dumped = parsed.model_dump(mode="json")
    reparsed = _validate(model, json.loads(json.dumps(dumped)))
    dumped_again = reparsed.model_dump(mode="json")
    assert dumped == dumped_again


@pytest.mark.parametrize("filename", sorted(INVALID_MODEL_BY_FILE))
def test_invalid_fixture_is_rejected(filename: str) -> None:
    registry = INVALID_MODEL_BY_FILE
    model = registry[filename]
    raw = _load(INVALID / filename)
    with pytest.raises(ValidationError):
        _validate(model, raw)


def test_contract_package_version() -> None:
    assert CONTRACT_PACKAGE_VERSION == "1.0.0"


def _task_payload() -> dict[str, Any]:
    return _load(VALID / "task_context.json")


def test_task_context_rejects_extra_fields() -> None:
    payload = _task_payload()
    payload["fixture_identity_override"] = "fixture_other"
    with pytest.raises(ValidationError):
        TaskContext.model_validate(payload)


def test_task_context_normalises_aware_timestamp_to_utc() -> None:
    payload = _task_payload()
    payload["created_at"] = "2026-12-24T15:30:00+05:30"
    task = TaskContext.model_validate(payload)
    assert task.created_at.tzinfo == timezone.utc
    assert task.created_at.hour == 10


def test_task_context_rejects_unknown_engine_and_empty_tables() -> None:
    payload = _task_payload()
    payload["database_engine"] = "UNKNOWN"
    with pytest.raises(ValidationError):
        TaskContext.model_validate(payload)
    payload = _task_payload()
    payload["table_ids"] = []
    with pytest.raises(ValidationError):
        TaskContext.model_validate(payload)


def test_action_spec_rejects_arbitrary_sql_and_code() -> None:
    for fake in (
        {"action_id": "execute_sql", "sql": "DROP TABLE orders;"},
        {"action_id": "run_shell", "command": "rm -rf /"},
        {"action_id": "create_index", "sql": "CREATE INDEX x ON orders(customer_id)"},
        {"action_id": "create_index", "fixture_id": "f", "database_engine": "POSTGRESQL", "table_id": "orders", "column_ids": ["c"], "expected_effects": ["x"], "extra": 1},
    ):
        with pytest.raises(ValidationError):
            ACTION_ADAPTER.validate_python(fake)


def test_action_parameter_constraints() -> None:
    base = _load(VALID / "action_retry_with_backoff.json")
    bad_attempts = {**base, "max_attempts": 6}
    with pytest.raises(ValidationError):
        ACTION_ADAPTER.validate_python(bad_attempts)
    bad_delays = {**base, "initial_delay_ms": 500, "maximum_delay_ms": 100}
    with pytest.raises(ValidationError):
        ACTION_ADAPTER.validate_python(bad_delays)
    cache = _load(VALID / "action_cache_read_query.json")
    with pytest.raises(ValidationError):
        ACTION_ADAPTER.validate_python({**cache, "ttl_seconds": 0})
    index = _load(VALID / "action_create_index.json")
    with pytest.raises(ValidationError):
        ACTION_ADAPTER.validate_python({**index, "column_ids": []})
    with pytest.raises(ValidationError):
        ACTION_ADAPTER.validate_python({**index, "database_engine": "UNKNOWN"})


def test_lesson_draft_has_no_authority_fields() -> None:
    forbidden = {
        "lifecycle_status",
        "status",
        "verdict",
        "verifier_verdict",
        "confidence",
        "trust_score",
        "promoted",
        "is_verified",
        "verification_status",
    }
    assert forbidden.isdisjoint(LessonDraft.model_fields.keys())
    payload = _load(VALID / "lesson_draft.json")
    for field in forbidden:
        with pytest.raises(ValidationError):
            LessonDraft.model_validate({**payload, field: "VERIFIED"})
    LessonDraft.model_validate(payload)


def test_lesson_draft_requires_atomic_claims_and_consistent_fault() -> None:
    payload = _load(VALID / "lesson_draft.json")
    with pytest.raises(ValidationError):
        LessonDraft.model_validate({**payload, "claims": []})
    with pytest.raises(ValidationError):
        LessonDraft.model_validate({**payload, "fault_type": "LOCK_CONTENTION"})
    duplicate = [payload["claims"][0], payload["claims"][0]]
    with pytest.raises(ValidationError):
        LessonDraft.model_validate({**payload, "claims": duplicate})


def test_lesson_scope_requires_explicit_values() -> None:
    scope = _load(VALID / "lesson_scope.json")
    for field in ("database_engine", "workload_profile", "table_size_band"):
        with pytest.raises(ValidationError):
            LessonScope.model_validate({**scope, field: "UNKNOWN"})
    with pytest.raises(ValidationError):
        LessonScope.model_validate({**scope, "minimum_database_version": "18.0", "maximum_database_version": "13.0"})


def test_lesson_claim_requires_evidence_types() -> None:
    claim = _load(VALID / "lesson_claim.json")
    with pytest.raises(ValidationError):
        LessonClaim.model_validate({**claim, "required_evidence_types": []})
    with pytest.raises(ValidationError):
        LessonClaim.model_validate({**claim, "statement": "short"})


def test_agent_profile_constraints() -> None:
    alpha = _load(VALID / "agent_profile_alpha.json")
    with pytest.raises(ValidationError):
        AgentProfile.model_validate({**alpha, "maximum_tool_steps": 4})
    with pytest.raises(ValidationError):
        AgentProfile.model_validate({**alpha, "permitted_action_ids": ["create_index", "create_index"]})
    with pytest.raises(ValidationError):
        AgentProfile.model_validate({**alpha, "permitted_action_ids": ["execute_sql"]})
    with pytest.raises(ValidationError):
        AgentProfile.model_validate({**alpha, "provider_config": {"api_key": "nope"}})
    gamma = _load(VALID / "agent_profile_gamma.json")
    gamma["permitted_action_ids"] = ["create_index"]
    with pytest.raises(ValidationError):
        AgentProfile.model_validate(gamma)


def test_agent_run_trace_and_failure_invariants() -> None:
    run = _load(VALID / "agent_run.json")
    AgentRun.model_validate(run)
    bad_seq = json.loads(json.dumps(run))
    bad_seq["trace_events"][0]["sequence_number"] = 2
    with pytest.raises(ValidationError):
        AgentRun.model_validate(bad_seq)
    bad_ids = json.loads(json.dumps(run))
    bad_ids["trace_events"][0]["run_id"] = "run_other"
    with pytest.raises(ValidationError):
        AgentRun.model_validate(bad_ids)
    failed = json.loads(json.dumps(run))
    failed["status"] = "FAILED"
    failed["failure"] = None
    with pytest.raises(ValidationError):
        AgentRun.model_validate(failed)
    too_many = json.loads(json.dumps(run))
    too_many["action_requests"] = [too_many["action_requests"][0]] * 4
    with pytest.raises(ValidationError):
        AgentRun.model_validate(too_many)


def test_trace_payload_rejects_secrets_and_non_json() -> None:
    event = _load(VALID / "trace_event.json")
    with pytest.raises(ValidationError):
        TraceEvent.model_validate({**event, "payload": {"authorization": "Bearer abc"}})
    with pytest.raises(ValidationError):
        TraceEvent.model_validate({**event, "payload": {"note": "api_key=sk-live-secret"}})
    with pytest.raises(ValidationError):
        TraceEvent.model_validate({**event, "payload": {"bad": object()}})


def test_verification_report_evidence_and_fake_label() -> None:
    report = _load(VALID / "verification_report.json")
    VerificationReport.model_validate(report)
    bad_assessment = json.loads(json.dumps(report))
    bad_assessment["claim_assessments"][0]["evidence_ids"] = []
    with pytest.raises(ValidationError):
        VerificationReport.model_validate(bad_assessment)
    unlabeled = json.loads(json.dumps(report))
    unlabeled["is_simulated"] = False
    with pytest.raises(ValidationError):
        VerificationReport.model_validate(unlabeled)
    lower = json.loads(json.dumps(report))
    lower["lesson_version"] = 0
    with pytest.raises(ValidationError):
        VerificationReport.model_validate(lower)


def test_experience_is_private_and_bound_to_provenance() -> None:
    experience = _load(VALID / "experience_record.json")
    record = ExperienceRecord.model_validate(experience)
    assert record.visibility.value == "PRIVATE"
    bad = json.loads(json.dumps(experience))
    bad["run_id"] = "run_other"
    with pytest.raises(ValidationError):
        ExperienceRecord.model_validate(bad)


def test_tool_result_fake_must_be_simulated() -> None:
    result = _load(VALID / "tool_execution_result.json")
    ToolExecutionResult.model_validate(result)
    with pytest.raises(ValidationError):
        ToolExecutionResult.model_validate({**result, "simulated": False})
    with pytest.raises(ValidationError):
        ToolExecutionResult.model_validate({**result, "status": "FAILED", "error_code": None})


def test_mode_requests_validate_input_combinations() -> None:
    mode1 = _load(VALID / "mode1_request.json")
    Mode1Request.model_validate(mode1)
    both = {**mode1, "lesson_text": "text lesson"}
    with pytest.raises(ValidationError):
        Mode1Request.model_validate(both)
    neither = {k: v for k, v in mode1.items() if k not in {"lesson_draft", "lesson_text", "external_trace"}}
    with pytest.raises(ValidationError):
        Mode1Request.model_validate(neither)
    mode3 = _load(VALID / "mode3_request.json")
    with pytest.raises(ValidationError):
        Mode3Request.model_validate({**mode3, "lesson_record": _load(VALID / "lesson_record.json")})
    with pytest.raises(ValidationError):
        Mode3Request.model_validate({k: v for k, v in mode3.items() if k != "runbook"})


def test_mode_result_lifecycle_must_match_memory_record() -> None:
    result = _load(VALID / "mode_result.json")
    ModeResult.model_validate(result)
    bad = json.loads(json.dumps(result))
    bad["lifecycle_status"] = "CONDITIONAL"
    with pytest.raises(ValidationError):
        ModeResult.model_validate(bad)
    bad2 = json.loads(json.dumps(result))
    bad2["verification_applied"] = True
    bad2["verification_report"] = None
    with pytest.raises(ValidationError):
        ModeResult.model_validate(bad2)


def test_provider_request_rejects_secret_like_payloads() -> None:
    payload = _load(VALID / "provider_request.json")
    with pytest.raises(ValidationError):
        ProviderRequest.model_validate({**payload, "user_payload": {"authorization_header": "Bearer x"}})
    response = _load(VALID / "provider_response.json")
    ProviderResponse.model_validate(response)
    with pytest.raises(ValidationError):
        ProviderResponse.model_validate({**response, "output": None, "parse_error": None})


def test_provider_example_output_matches_documented_shape() -> None:
    response = _load(VALID / "provider_response.json")
    assert response["provider_mode"] == "FAKE"
    output = response["output"]
    assert set(output) == {
        "diagnosis",
        "fault_type",
        "reasoning_summary",
        "proposed_action",
        "preconditions",
        "expected_effects",
        "uncertainties",
        "claims",
        "abstain",
    }
    ACTION_ADAPTER.validate_python(output["proposed_action"])


def test_every_exported_contract_builds_json_schema() -> None:
    import backend.app.contracts as contracts

    model_names = [
        name
        for name in contracts.__all__
        if isinstance(getattr(contracts, name), type) and issubclass(getattr(contracts, name), BaseModel)
    ]
    assert len(model_names) >= 40
    for name in model_names:
        model = getattr(contracts, name)
        schema = model.model_json_schema()
        assert schema.get("type") == "object"
        assert schema.get("additionalProperties") is False


def test_model_validate_assignment_enforced() -> None:
    task = TaskContext.model_validate(_task_payload())
    with pytest.raises(ValidationError):
        task.database_version = "not-a-version"
    claim = LessonClaim.model_validate(_load(VALID / "lesson_claim.json"))
    with pytest.raises(ValidationError):
        claim.statement = "tiny"
