"""Evidence-Bounded Collective Intelligence HTTP endpoints (``/api/v1/transfer``)."""

from __future__ import annotations

import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field

from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.api.dependencies import get_container
from backend.app.contracts.base import Identifier, StrictModel
from backend.app.contracts.tasks import TaskContext
from backend.app.memory.api.security import Principal, Role, get_principal, require_roles
from backend.app.orchestration.dependency_container import DependencyContainer
from backend.app.ports.base import (
    PortConflictError,
    PortNotFoundError,
    PortUnavailableError,
    PortValidationError,
)
from backend.app.transfer.applicability import build_applicability_contract
from backend.app.transfer.contracts import (
    ApplicabilityContract,
    CounterfactualProbeResult,
    RecoveryClosureReport,
    TransferDecisionTrace,
)
from backend.app.transfer.gate import CounterfactualTransferGate
from backend.app.transfer.lineage import LineageStore
from backend.app.verification.service import RealVerifier

router = APIRouter(prefix="/transfer", tags=["evidence-bounded-transfer"])
ContainerDependency = Annotated[DependencyContainer, Depends(get_container)]
PrincipalDependency = Annotated[Principal, Depends(get_principal)]


def get_lineage_store(request: Request) -> LineageStore:
    store = getattr(request.app.state, "lineage_store", None)
    if isinstance(store, LineageStore):
        return store
    memory_services = getattr(request.app.state, "memory_services", None)
    if memory_services is None:
        container = getattr(request.app.state, "container", None)
        if container is not None and isinstance(container.memory, LiveMemoryAdapter):
            memory_services = container.memory.services
    if memory_services is not None and hasattr(memory_services, "db"):
        memory_path = str(memory_services.db.path)
    else:
        memory_path = os.environ.get("MEMORY_DB_PATH", "data/memory/trustmemory_memory.sqlite3")
    store = LineageStore(f"{memory_path}.transfer.sqlite3")
    request.app.state.lineage_store = store
    return store


def _raise_for_port_error(exc: Exception) -> None:
    if isinstance(exc, PortNotFoundError):
        raise HTTPException(status_code=404, detail="Requested lesson was not found.") from exc
    if isinstance(exc, PortConflictError):
        raise HTTPException(status_code=409, detail="Request conflicts with current memory state.") from exc
    if isinstance(exc, PortValidationError):
        raise HTTPException(status_code=422, detail="Invalid request for memory service.") from exc
    if isinstance(exc, PortUnavailableError):
        raise HTTPException(status_code=503, detail="Memory service dependency unavailable.") from exc
    raise exc


class EvaluateTransferRequest(StrictModel):
    lesson_id: Identifier
    lesson_version: int | None = Field(default=None, ge=1)
    receiving_agent_id: Identifier = "agent_beta"
    task: TaskContext
    run_probe: bool = True
    require_performance_claim: bool = False


class EvaluateTransferResponse(StrictModel):
    trace: TransferDecisionTrace
    probe: CounterfactualProbeResult | None = None
    contract: ApplicabilityContract | None = None


class RevokeLessonRequest(StrictModel):
    lesson_id: Identifier
    lesson_version: int = Field(ge=1)
    reason: str = Field(min_length=5, max_length=500)


@router.post("/evaluate", response_model=EvaluateTransferResponse)
def evaluate_transfer(
    body: EvaluateTransferRequest,
    request: Request,
    container: ContainerDependency,
    principal: PrincipalDependency,
) -> EvaluateTransferResponse:
    require_roles(principal, Role.AGENT, Role.VERIFIER, Role.CURATOR, Role.AUDITOR, action="Evaluate transfer gate")
    store = get_lineage_store(request)
    try:
        lesson = container.memory.get_lesson(body.lesson_id, body.lesson_version)
    except (PortNotFoundError, PortConflictError, PortValidationError, PortUnavailableError) as exc:
        _raise_for_port_error(exc)
    contract = store.get_contract(lesson.lesson_id, lesson.version)
    if contract is None and lesson.verification_id and isinstance(container.verifier, RealVerifier):
        report = container.verifier.store.get_report(lesson.verification_id)
        if report is not None:
            ev_rows = container.verifier.store.list_evidence(report.verification_id)
            contract = build_applicability_contract(lesson, report, ev_rows)
            store.save_contract(contract)
    if contract is not None and (
        contract.lesson_id != lesson.lesson_id or contract.lesson_version != lesson.version
    ):
        contract = None
    sandbox = container.verifier.action_executor if isinstance(container.verifier, RealVerifier) else None
    gate = CounterfactualTransferGate(lineage_store=store)
    trace, probe = gate.evaluate(
        lesson=lesson,
        contract=contract,
        task=body.task,
        receiving_agent_id=body.receiving_agent_id,
        sandbox=sandbox,
        run_probe=body.run_probe,
        require_performance_claim=body.require_performance_claim,
    )
    return EvaluateTransferResponse(trace=trace, probe=probe, contract=contract)


@router.get("/contracts/{lesson_id}", response_model=ApplicabilityContract)
def get_contract(
    lesson_id: Identifier,
    request: Request,
    principal: PrincipalDependency,
    version: int | None = Query(default=None, ge=1),
) -> ApplicabilityContract:
    require_roles(principal, Role.AGENT, Role.VERIFIER, Role.CURATOR, Role.AUDITOR, action="Read applicability contract")
    store = get_lineage_store(request)
    contract = store.get_contract(lesson_id, version)
    if contract is None:
        raise HTTPException(status_code=404, detail="Applicability contract not found.")
    return contract


@router.get("/lineage/{lesson_id}")
def get_lineage(
    lesson_id: Identifier,
    request: Request,
    principal: PrincipalDependency,
):
    require_roles(principal, Role.AGENT, Role.VERIFIER, Role.CURATOR, Role.AUDITOR, action="Read lesson lineage")
    return get_lineage_store(request).get_lineage(lesson_id)


@router.post("/revoke", response_model=RecoveryClosureReport)
def revoke_lesson(
    body: RevokeLessonRequest,
    request: Request,
    container: ContainerDependency,
    principal: PrincipalDependency,
) -> RecoveryClosureReport:
    require_roles(principal, Role.VERIFIER, Role.CURATOR, action="Revoke lesson and execute recovery")
    store = get_lineage_store(request)
    memory_services = container.memory.services if isinstance(container.memory, LiveMemoryAdapter) else None
    return store.revoke_and_recover(
        source_lesson_id=body.lesson_id,
        source_version=body.lesson_version,
        reason=body.reason,
        memory_services=memory_services,
        actor=principal.principal_id,
    )


@router.get("/decisions", response_model=list[TransferDecisionTrace])
def list_decisions(
    request: Request,
    principal: PrincipalDependency,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[TransferDecisionTrace]:
    require_roles(principal, Role.AGENT, Role.VERIFIER, Role.CURATOR, Role.AUDITOR, action="List transfer decisions")
    return get_lineage_store(request).list_decision_traces(limit=limit)


__all__ = ["router"]


@router.get("/probes/{probe_id}", response_model=CounterfactualProbeResult,
            response_model_exclude={"evidence_payload"})
def read_probe(probe_id: Identifier, request: Request, principal: PrincipalDependency):
    require_roles(principal, Role.AGENT, Role.VERIFIER, Role.CURATOR, Role.AUDITOR, action="Read transfer probe")
    probe = get_lineage_store(request).get_probe(probe_id)
    if probe is None:
        raise HTTPException(status_code=404, detail="Probe not found.")
    return probe
