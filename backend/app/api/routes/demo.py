"""Isolated demonstration endpoints: ADMIN-gated deterministic demo + rate-limited public live demo."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
import time
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.api.dependencies import get_container
from backend.app.api.rate_limit import client_ip_of, get_public_demo_limits
from backend.app.contracts.base import Identifier, StrictModel
from backend.app.contracts.enums import LessonLifecycleStatus, ProviderMode
from backend.app.contracts.errors import ErrorCode
from backend.app.contracts.lessons import LessonDraft
from backend.app.contracts.modes import ExecutionPolicy, Mode1Request, Mode2Request, Mode3Request
from backend.app.contracts.tasks import TaskContext
from backend.app.core.config import Settings
from backend.app.core.errors import TrustMemoryError
from backend.app.evaluation.dataset import draft_for, load_dataset, task_for
from backend.app.memory.api.security import Principal, Role, get_principal, require_roles
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
from backend.app.orchestration.dependency_container import DependencyContainer, build_container
from backend.app.transfer.lineage import LineageStore
from backend.app.verification.fixtures import FIXTURES, get_fixture
from backend.app.verification.runbooks import RunbookRegistry
from backend.app.verification.service import RealVerifier

router = APIRouter(prefix="/api/v1/demo", tags=["isolated demonstration"])
_slots = BoundedSemaphore(2)

PUBLIC_FIXTURE_ACTIONS: dict[str, tuple[str, dict[str, Any]]] = {
    "fixture_sqlite_orders_v1": (
        "index",
        {
            "action_id": "create_index",
            "table_id": "orders",
            "column_ids": ["customer_id"],
            "expected_effects": ["Improve selective customer lookup"],
        },
    ),
    "fixture_sqlite_analyze_v1": (
        "statistics",
        {
            "action_id": "analyze_table",
            "table_id": "orders",
        },
    ),
    "fixture_sqlite_lock_v1": (
        "locking",
        {
            "action_id": "retry_with_backoff",
            "max_attempts": 5,
            "initial_delay_ms": 20,
            "maximum_delay_ms": 100,
            "deadline_ms": 1000,
        },
    ),
    "fixture_sqlite_cache_v1": (
        "cache",
        {
            "action_id": "cache_read_query",
            "query_template_id": "query_template_orders_lookup",
            "ttl_seconds": 30,
        },
    ),
}

PublicFixtureId = Literal[
    "fixture_sqlite_orders_v1",
    "fixture_sqlite_analyze_v1",
    "fixture_sqlite_lock_v1",
    "fixture_sqlite_cache_v1",
]


class DemoRequest(StrictModel):
    pass


class PublicDemoExperimentRequest(StrictModel):
    """Strictly bounded public demo request restricted to predefined SQLite fixtures."""

    fixture_id: PublicFixtureId = "fixture_sqlite_orders_v1"
    mode: Literal["mode1", "mode2", "mode3"] = "mode2"
    description: str = Field(
        default="Speed up a customer lookup on orders without changing the returned rows.",
        min_length=10,
        max_length=400,
    )
    include_beta_transfer: bool = True
    lesson_kind: Literal["draft", "text"] = "draft"
    lesson_text: str | None = Field(default=None, min_length=10, max_length=1000)
    runbook_id: Identifier | None = None


def _require_public_demo_enabled(container: DependencyContainer) -> None:
    if not container.settings.demo_mode:
        raise TrustMemoryError(
            "Public demo endpoints are disabled on this server.",
            code=ErrorCode.ACTION_NOT_PERMITTED,
            http_status=403,
            stage="AUTHORIZATION",
        )


def _public_task_and_draft(fixture_id: str, description: str, run_tag: str) -> tuple[TaskContext, LessonDraft, str]:
    fixture = get_fixture(fixture_id)
    meta = fixture.metadata
    runbook_suffix, action_fields = PUBLIC_FIXTURE_ACTIONS[fixture_id]
    task_id = f"demo_{run_tag}"
    task = TaskContext(
        task_id=task_id,
        description=description.strip(),
        fault_type=fixture.fault,
        database_engine="SQLITE",
        database_version=meta["sqlite_version"],
        workload_profile=fixture.workload,
        fixture_id=fixture.fixture_id,
        query_template_id=meta["query_template_id"],
        table_ids=meta["table_ids"],
        row_count_band=fixture.row_count_band,
    )
    draft = LessonDraft.model_validate(
        {
            "title": f"{action_fields['action_id']} for {fixture.fixture_id}",
            "description": description.strip(),
            "fault_type": fixture.fault,
            "scope": {
                "database_engine": "SQLITE",
                "fault_type": fixture.fault,
                "workload_profile": fixture.workload,
                "query_pattern": meta["query_template_id"],
                "table_size_band": fixture.row_count_band,
            },
            "preconditions": [],
            "avoid_when": [],
            "action": {
                "fixture_id": fixture.fixture_id,
                "database_engine": "SQLITE",
                **action_fields,
            },
            "expected_effects": ["Improve the measured objective", "Preserve correct results"],
            "claims": [
                {
                    "claim_id": "correctness",
                    "statement": "The action preserves correct results in the registered fixture.",
                    "claim_type": "CORRECTNESS",
                    "criticality": "CRITICAL",
                    "expected_observation": "result correctness",
                    "required_evidence_types": ["SANDBOX_RUN"],
                },
                {
                    "claim_id": "performance",
                    "statement": "The action improves the measured objective in the registered fixture.",
                    "claim_type": "PERFORMANCE",
                    "criticality": "CRITICAL",
                    "expected_observation": "objective improves",
                    "required_evidence_types": ["SANDBOX_RUN"],
                },
            ],
            "provenance": {
                "source_agent_id": "agent_alpha",
                "source_run_id": f"demo_run_{run_tag}",
                "source_task_id": task_id,
                "source_type": "STRUCTURED_LESSON",
                "source_reference": "Public TrustMemory interactive demo",
                "prompt_version": "public-demo-v1",
                "provider": "manual",
                "model_id": "manual",
                "execution_trace_reference": f"demo_trace_{run_tag}",
            },
        }
    )
    return task, draft, runbook_suffix


@router.get("/catalog")
def public_demo_catalog(
    http_request: Request,
    container: DependencyContainer = Depends(get_container),
) -> dict[str, Any]:
    """Read-only predefined fixtures, curated runbooks, provider mode, and public budget status."""
    _require_public_demo_enabled(container)
    provider_desc = container.provider.describe()
    limits = get_public_demo_limits(http_request)
    runbooks = (
        container.verifier.runbooks.list()
        if isinstance(container.verifier, RealVerifier)
        else RunbookRegistry().list()
    )
    fixtures = [FIXTURES[fid].metadata for fid in PUBLIC_FIXTURE_ACTIONS]
    return {
        "fixtures": fixtures,
        "runbooks": [book.model_dump(mode="json") for book in runbooks],
        "provider": provider_desc.implementation,
        "provider_mode": provider_desc.mode.value,
        "simulated": provider_desc.mode is ProviderMode.FAKE,
        "limits": limits.snapshot(),
    }


@router.post("/experiment")
def run_public_demo_experiment(
    request: PublicDemoExperimentRequest,
    http_request: Request,
    container: DependencyContainer = Depends(get_container),
) -> dict[str, Any]:
    """Run a bounded live-model + real-SQLite experiment in an isolated ephemeral workspace.

    Never reads or mutates production SQLite databases and never silently falls back to FakeProvider.
    """
    _require_public_demo_enabled(container)
    limits = get_public_demo_limits(http_request)
    limits.acquire_or_raise(client_ip_of(http_request))
    try:
        run_tag = uuid4().hex[:12]
        task, draft, runbook_suffix = _public_task_and_draft(
            request.fixture_id, request.description, run_tag
        )
        provider_desc = container.provider.describe()
        policy_version = container.settings.verification_policy_version

        with TemporaryDirectory(prefix="trustmemory-public-demo-") as directory:
            root = Path(directory)
            memory_path = root / "memory.sqlite3"
            memory = MemoryServices.from_database(
                MemoryDatabase(MemoryDatabaseSettings(path=memory_path)),
                policy_version=policy_version,
                strict_eligibility=True,
            )
            verifier = RealVerifier(
                policy_version=policy_version,
                evidence_path=root / "evidence.sqlite3",
            )
            lineage_store = LineageStore(f"{memory_path}.transfer.sqlite3")
            demo_settings = replace(
                container.settings,
                dependency_mode="live",
                agent_max_tool_steps=1,
                agent_timeout_seconds=max(container.settings.agent_timeout_seconds, 90.0),
                llm_max_retries=max(container.settings.llm_max_retries, 2),
                run_store_max_entries=20,
            )
            demo_provider = (
                container.provider.with_retry_limit(2)
                if provider_desc.mode is ProviderMode.LIVE
                and hasattr(container.provider, "with_retry_limit")
                else container.provider
            )
            demo_container = build_container(
                demo_settings,
                provider=demo_provider,
                memory=LiveMemoryAdapter(memory),
                verifier=verifier,
                lineage_store=lineage_store,
            )

            if request.mode == "mode1":
                if request.lesson_kind == "text":
                    if not request.lesson_text:
                        raise TrustMemoryError(
                            "Enter lesson text (at least 10 characters) for free-text extraction.",
                            code=ErrorCode.VALIDATION_ERROR,
                            http_status=422,
                            stage="REQUEST_VALIDATION",
                        )
                    mode1_req = Mode1Request(
                        task_context=task,
                        lesson_text=request.lesson_text.strip(),
                        source_agent_id="agent_alpha",
                    )
                else:
                    mode1_req = Mode1Request(
                        task_context=task,
                        lesson_draft=draft,
                        source_agent_id="agent_alpha",
                    )
                primary = demo_container.mode_service.verify_lesson(mode1_req)
            elif request.mode == "mode3":
                books = verifier.runbooks.list()
                if request.runbook_id:
                    book = next((b for b in books if b.runbook_id == request.runbook_id), None)
                    if book is None:
                        raise TrustMemoryError(
                            "Unknown curated runbook_id.",
                            code=ErrorCode.VALIDATION_ERROR,
                            http_status=422,
                            stage="REQUEST_VALIDATION",
                        )
                else:
                    book = next(b for b in books if b.runbook_id.endswith(runbook_suffix))
                primary = demo_container.mode_service.runbook_verify(
                    Mode3Request(task=task, lesson_draft=draft, runbook=book)
                )
            else:
                alpha_req = Mode2Request(
                    task=task,
                    agent_id="agent_alpha",
                    execution_policy=ExecutionPolicy(
                        max_tool_steps=1,
                        publish_candidate=True,
                        request_verification=True,
                    ),
                )
                primary = demo_container.mode_service.solve_and_verify(alpha_req)

            beta = None
            beta_evidence: list[dict[str, Any]] = []
            if (
                request.mode == "mode2"
                and request.include_beta_transfer
                and primary.candidate is not None
                and primary.lifecycle_status is LessonLifecycleStatus.VERIFIED
            ):
                if provider_desc.mode is ProviderMode.LIVE:
                    time.sleep(2.0)
                fixture = get_fixture(request.fixture_id)
                beta_metadata = (
                    {"fake_scenario": "use_retrieved_lesson"}
                    if provider_desc.mode is ProviderMode.FAKE
                    else {}
                )
                beta_task = task.model_copy(
                    update={
                        "task_id": f"demo_beta_{run_tag}",
                        "description": (
                            f"Solve {fixture.fault.lower().replace('_', ' ')} on {fixture.fixture_id} "
                            "using eligible verified knowledge from shared memory if compatible."
                        ),
                        "task_metadata": beta_metadata,
                    }
                )
                beta = demo_container.mode_service.solve_and_verify(
                    Mode2Request(
                        task=beta_task,
                        agent_id="agent_beta",
                        execution_policy=ExecutionPolicy(
                            max_tool_steps=1,
                            publish_candidate=False,
                            request_verification=False,
                        ),
                    )
                )
                if beta.verification_report:
                    beta_evidence = verifier.store.list_evidence(
                        beta.verification_report.verification_id
                    )

            evidence = (
                verifier.store.list_evidence(primary.verification_report.verification_id)
                if primary.verification_report
                else []
            )
            transfer_decisions = [
                trace.model_dump(mode="json")
                for trace in lineage_store.list_decision_traces(limit=20)
            ]
            contract_obj = (
                lineage_store.get_contract(
                    primary.candidate.lesson_id, primary.candidate.version
                )
                if primary.candidate
                else None
            )
            lineage_obj = (
                lineage_store.get_lineage(primary.candidate.lesson_id)
                if primary.candidate
                else None
            )

            return {
                "isolated_workspace": True,
                "provider": provider_desc.implementation,
                "provider_mode": provider_desc.mode.value,
                "primary": primary.model_dump(mode="json"),
                "evidence": evidence,
                "beta": beta.model_dump(mode="json") if beta else None,
                "beta_evidence": beta_evidence,
                "transfer_decisions": transfer_decisions,
                "contract": contract_obj.model_dump(mode="json") if contract_obj else None,
                "lineage": lineage_obj,
                "budget": limits.snapshot(),
            }
    finally:
        limits.release()


@router.post("/run")
def run_demo(request: DemoRequest, principal: Principal = Depends(get_principal)):
    """Run a fixed scenario in a disposable workspace, never touching user memory."""
    require_roles(principal, Role.ADMIN, action="Run isolated demonstration")
    if not _slots.acquire(blocking=False):
        raise TrustMemoryError(
            "Demonstration capacity reached. Retry shortly.",
            code=ErrorCode.INVALID_REQUEST,
            http_status=429,
            retryable=True,
        )
    try:
        with TemporaryDirectory(prefix="trustmemory-demo-") as directory:
            root = Path(directory)
            settings = Settings.from_env(
                {"APP_ENV": "test", "DEPENDENCY_MODE": "live", "LLM_PROVIDER": "fake"}
            )
            memory = MemoryServices.from_database(
                MemoryDatabase(MemoryDatabaseSettings(path=root / "memory.sqlite3")),
                policy_version=settings.verification_policy_version,
                strict_eligibility=True,
            )
            verifier = RealVerifier(
                policy_version=settings.verification_policy_version,
                evidence_path=root / "evidence.sqlite3",
            )
            container = build_container(
                settings, memory=LiveMemoryAdapter(memory), verifier=verifier
            )
            dataset, _ = load_dataset()
            good = next(c for c in dataset.cases if c.case_id == "case_01")
            bad = next(
                c
                for c in dataset.cases
                if c.category == "contradictory" and c.claim == "negative_correctness"
            )
            run_id = uuid4().hex
            task = task_for(good, f"task_demo_{run_id}")
            draft = draft_for(good, task)
            alpha = container.mode_service.verify_lesson(
                Mode1Request(
                    task_context=task, lesson_draft=draft, source_agent_id="agent_alpha"
                )
            )
            beta_task = task.model_copy(
                update={
                    "task_id": f"task_beta_{run_id}",
                    "task_metadata": {"fake_scenario": "use_retrieved_lesson"},
                }
            )
            beta = container.mode_service.solve_and_verify(
                Mode2Request(task=beta_task, agent_id="agent_beta")
            )
            bad_task = task_for(bad, f"task_bad_{run_id}")
            challenge = container.mode_service.verify_lesson(
                Mode1Request(
                    task_context=bad_task,
                    lesson_draft=draft_for(bad, bad_task),
                    source_agent_id="agent_alpha",
                )
            )
            wrong_task = beta_task.model_copy(
                update={"workload_profile": get_fixture("fixture_sqlite_write_v1").workload}
            )
            pack = memory.retrieval.build_starter_pack("agent_beta", wrong_task)
            results = {"alpha": alpha, "beta": beta, "challenge": challenge}
            evidence = {}
            for name, result in results.items():
                if result.verification_report:
                    evidence[name] = verifier.store.list_evidence(
                        result.verification_report.verification_id
                    )
            return {
                **{name: result.model_dump(mode="json") for name, result in results.items()},
                "wrong_context": {
                    "blocked": not bool(pack.lessons),
                    "retrieved_count": len(pack.lessons),
                },
                "evidence": evidence,
                "mode": "isolated_deterministic_demo",
                "limitations": [
                    "The Alpha contribution is a curated structured example. Beta uses the deterministic provider.",
                    "Evidence is bundled here. This isolated workspace is removed after the response.",
                ],
            }
    finally:
        _slots.release()
