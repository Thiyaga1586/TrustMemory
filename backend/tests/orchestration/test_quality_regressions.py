"""Regression tests from the Member 1 quality-hardening & safety audit."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

from backend.app.adapters.memory.fake_memory_client import FakeMemoryAdapter
from backend.app.adapters.verification.fake_verifier_client import FakeVerifierClient
from backend.app.contracts.enums import (
    AgentRunStatus,
    ExecutionMode,
    LessonLifecycleStatus,
    ModeResultStatus,
    ProviderMode,
    Visibility,
)
from backend.app.contracts.errors import ErrorCode
from backend.app.contracts.lessons import LessonDraft
from backend.app.contracts.modes import Mode1Request, Mode2Request, Mode3Request
from backend.app.contracts.retrieval import RetrievalQuery
from backend.app.contracts.tasks import TaskContext
from backend.app.core.config import Settings
from backend.app.orchestration import build_container
from backend.app.ports.base import DependencyDescriptor
from backend.app.providers.exceptions import ProviderUnavailableCallError

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "backend" / "app" / "contracts" / "fixtures" / "valid"


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_policies_does_not_import_fake_memory_adapter() -> None:
    policies_path = REPO_ROOT / "backend" / "app" / "orchestration" / "policies.py"
    tree = ast.parse(policies_path.read_text(encoding="utf-8"))
    imported_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.add(alias.name)
    assert all("fake_memory_client" not in mod for mod in imported_modules)
    assert "backend.app.domain.scope" in imported_modules


def test_mode1_records_private_experience_in_memory() -> None:
    c = build_container(Settings.from_env({}))
    request = Mode1Request.model_validate(_load("mode1_request.json"))
    result = c.mode_service.verify_lesson(request)
    assert result.status is ModeResultStatus.COMPLETED
    assert result.experience is not None
    assert result.experience.visibility is Visibility.PRIVATE
    stored = c.memory.experiences()
    assert len(stored) == 1
    assert stored[0].experience_id == result.experience.experience_id


def test_mode1_production_refuses_simulated_supplementary_runbook_output() -> None:
    prod_settings = Settings.from_env(
        {
            "APP_ENV": "production",
            "DEPENDENCY_MODE": "fake",
            "ALLOW_SIMULATED_DEPENDENCIES": "true",
            "LLM_PROVIDER": "fake",
        }
    )

    class _LivePrimaryFakeRunbookVerifier(FakeVerifierClient):
        def verify_lesson(self, lesson, policy_version):
            report = super().verify_lesson(lesson, policy_version)
            return report.model_copy(
                update={"verifier_mode": ProviderMode.LIVE, "is_simulated": False}
            )

    c = build_container(
        prod_settings,
        verifier=_LivePrimaryFakeRunbookVerifier(
            policy_version=prod_settings.verification_policy_version
        ),
    )
    result = c.mode_service.verify_lesson(Mode1Request.model_validate(_load("mode1_request.json")))
    assert result.status is ModeResultStatus.COMPLETED
    assert result.verification_applied is True
    assert result.runbook_comparisons == []
    assert any("simulated runbook comparison was refused" in note.lower() for note in result.limitations)


def test_mode2_provider_unavailable_surfaces_dependency_unavailable() -> None:
    class _UnavailableProvider:
        def describe(self) -> DependencyDescriptor:
            return DependencyDescriptor(
                dependency="provider",
                implementation="UnavailableStub",
                mode=ProviderMode.LIVE,
                is_simulated=False,
                notes="Stub simulating provider outage.",
            )

        def generate_structured(self, request):
            raise ProviderUnavailableCallError(
                "Simulated upstream outage.",
                request_id=request.request_id,
                provider="stub",
                model_id="stub",
            )

    c = build_container(Settings.from_env({}), provider=_UnavailableProvider())
    result = c.mode_service.solve_and_verify(Mode2Request.model_validate(_load("mode2_request.json")))
    assert result.status is ModeResultStatus.DEPENDENCY_UNAVAILABLE
    assert result.failure is not None
    assert result.failure.code is ErrorCode.PROVIDER_UNAVAILABLE
    assert result.agent_run is not None
    assert result.agent_run.status is AgentRunStatus.FAILED
    assert result.agent_run.trace_events
    assert result.candidate is None


def test_mode3_rejects_lesson_draft_targeting_wrong_fixture_before_publish() -> None:
    c = build_container(Settings.from_env({}))
    payload = _load("mode3_request.json")
    payload["lesson_draft"]["action"]["fixture_id"] = "fixture_wrong_999"
    result = c.mode_service.runbook_verify(Mode3Request.model_validate(payload))
    assert result.status is ModeResultStatus.FAILED
    assert result.failure is not None
    assert result.failure.code is ErrorCode.ACTION_REJECTED
    assert result.candidate is None
    assert c.memory.all_lessons() == []


def test_runtime_checks_timeout_before_executing_next_action(monkeypatch) -> None:
    c = build_container(Settings.from_env({}))
    profile = c.registry.get("agent_alpha")
    task = TaskContext.model_validate(_load("task_context.json"))
    calls = {"count": 0}
    orig_monotonic = __import__("time").monotonic

    # Jump clock past the 1s timeout right after the first call returns.
    def _fake_monotonic() -> float:
        calls["count"] += 1
        base = orig_monotonic()
        return base + (10.0 if calls["count"] >= 3 else 0.0)

    monkeypatch.setattr("backend.app.agents.runtime.time.monotonic", _fake_monotonic)
    outcome = c.runtime.run(
        profile,
        task,
        mode=ExecutionMode.MODE_2_SOLVE_AND_VERIFY,
        run_id="run_timeout_guard_001",
        correlation_id="corr_timeout_guard_001",
        idempotency_key="idem_timeout_guard_001",
        timeout_seconds=1.0,
    )
    assert outcome.run.status is AgentRunStatus.TIMEOUT
    assert outcome.run.tool_results == []
    assert outcome.run.failure is not None
    assert outcome.run.failure.code is ErrorCode.RUN_TIMEOUT
    assert outcome.run.trace_events


def test_stale_version_and_failed_verification_never_enter_trusted_retrieval() -> None:
    memory = FakeMemoryAdapter()
    draft = LessonDraft.model_validate(_load("lesson_draft.json"))
    candidate = memory.publish_candidate(draft, "idem_stale_001")
    verifier = FakeVerifierClient()
    verifier.set_scenario("verifier_stale_version")
    stale_report = verifier.verify_lesson(candidate, "verification-policy-2026.1")
    try:
        memory.apply_verification_report(stale_report)
        raise AssertionError("stale version report must be rejected")
    except Exception as exc:
        assert "version" in str(exc).lower()
    assert memory.get_lesson(candidate.lesson_id).lifecycle_status is LessonLifecycleStatus.CANDIDATE

    # Contradicted report moves lesson to NEEDS_REVIEW, which retrieval must exclude.
    verifier.set_scenario("contradicted_claims")
    bad_report = verifier.verify_lesson(candidate, "verification-policy-2026.1")
    updated = memory.apply_verification_report(bad_report)
    assert updated.lifecycle_status is LessonLifecycleStatus.NEEDS_REVIEW

    task = TaskContext.model_validate(_load("task_context.json"))
    resp = memory.retrieve_lessons(
        RetrievalQuery(
            request_id="req_ret_excl_001",
            agent_id="agent_beta",
            task_context=task,
            query_text="SLOW_QUERY POSTGRESQL",
            top_k=5,
            include_conditional=True,
        )
    )
    assert resp.results == []
    assert resp.excluded_count == 1
