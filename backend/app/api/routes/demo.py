"""Isolated, deterministic guided demonstration using real SQLite services."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from uuid import uuid4

from fastapi import APIRouter, Depends

from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.contracts.base import StrictModel
from backend.app.contracts.modes import Mode1Request, Mode2Request
from backend.app.core.config import Settings
from backend.app.core.errors import TrustMemoryError
from backend.app.contracts.errors import ErrorCode
from backend.app.evaluation.dataset import draft_for, load_dataset, task_for
from backend.app.memory.api.security import Principal, Role, get_principal, require_roles
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
from backend.app.orchestration.dependency_container import build_container
from backend.app.verification.fixtures import get_fixture
from backend.app.verification.service import RealVerifier

router = APIRouter(prefix="/api/v1/demo", tags=["isolated demonstration"])
_slots = BoundedSemaphore(2)


class DemoRequest(StrictModel):
    pass


@router.post("/run")
def run_demo(request: DemoRequest, principal: Principal = Depends(get_principal)):
    """Run a fixed scenario in a disposable workspace, never touching user memory."""
    require_roles(principal, Role.ADMIN, action="Run isolated demonstration")
    if not _slots.acquire(blocking=False):
        raise TrustMemoryError("Demonstration capacity reached. Retry shortly.", code=ErrorCode.INVALID_REQUEST,
                               http_status=429, retryable=True)
    try:
        with TemporaryDirectory(prefix="trustmemory-demo-") as directory:
            root = Path(directory)
            settings = Settings.from_env({"APP_ENV": "test", "DEPENDENCY_MODE": "live", "LLM_PROVIDER": "fake"})
            memory = MemoryServices.from_database(
                MemoryDatabase(MemoryDatabaseSettings(path=root / "memory.sqlite3")),
                policy_version=settings.verification_policy_version, strict_eligibility=True,
            )
            verifier = RealVerifier(policy_version=settings.verification_policy_version,
                                    evidence_path=root / "evidence.sqlite3")
            container = build_container(settings, memory=LiveMemoryAdapter(memory), verifier=verifier)
            dataset, _ = load_dataset()
            good = next(c for c in dataset.cases if c.case_id == "case_01")
            bad = next(c for c in dataset.cases if c.category == "contradictory" and c.claim == "negative_correctness")
            run_id = uuid4().hex
            task = task_for(good, f"task_demo_{run_id}")
            draft = draft_for(good, task)
            alpha = container.mode_service.verify_lesson(Mode1Request(task_context=task, lesson_draft=draft,
                                                                       source_agent_id="agent_alpha"))
            beta_task = task.model_copy(update={"task_id": f"task_beta_{run_id}",
                                                "task_metadata": {"fake_scenario": "use_retrieved_lesson"}})
            beta = container.mode_service.solve_and_verify(Mode2Request(task=beta_task, agent_id="agent_beta"))
            bad_task = task_for(bad, f"task_bad_{run_id}")
            challenge = container.mode_service.verify_lesson(
                Mode1Request(task_context=bad_task, lesson_draft=draft_for(bad, bad_task), source_agent_id="agent_alpha")
            )
            wrong_task = beta_task.model_copy(update={"workload_profile": get_fixture("fixture_sqlite_write_v1").workload})
            pack = memory.retrieval.build_starter_pack("agent_beta", wrong_task)
            results = {"alpha": alpha, "beta": beta, "challenge": challenge}
            evidence = {}
            for name, result in results.items():
                if result.verification_report:
                    evidence[name] = verifier.store.list_evidence(result.verification_report.verification_id)
            return {
                **{name: result.model_dump(mode="json") for name, result in results.items()},
                "wrong_context": {"blocked": not bool(pack.lessons), "retrieved_count": len(pack.lessons)},
                "evidence": evidence,
                "mode": "isolated_deterministic_demo",
                "limitations": ["The Alpha contribution is a curated structured example. Beta uses the deterministic provider.",
                                "Evidence is bundled here. This isolated workspace is removed after the response."],
            }
    finally:
        _slots.release()
