"""Authenticated report, evidence and curated-reference endpoints."""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.api.dependencies import get_container
from backend.app.contracts.base import Identifier, StrictModel
from backend.app.contracts.lessons import LessonRecord
from backend.app.contracts.verification import VerificationReport
from backend.app.core.errors import TrustMemoryError, VerificationDependencyUnavailableError
from backend.app.memory.api.security import Principal, Role, get_principal, require_roles
from backend.app.memory.lifecycle.reverify import reverify
from backend.app.orchestration.dependency_container import DependencyContainer
from backend.app.ports.base import (
    PortConflictError,
    PortError,
    PortNotFoundError,
    PortTimeoutError,
    PortUnavailableError,
)
from backend.app.verification.service import RealVerifier

router = APIRouter(prefix="/api/v1/verification", tags=["verification"])
ContainerDependency = Annotated[DependencyContainer, Depends(get_container)]
PrincipalDependency = Annotated[Principal, Depends(get_principal)]


class VerificationRequest(StrictModel):
    lesson_id: Identifier
    version: int | None = Field(default=None, ge=1)


def _live(container: DependencyContainer) -> RealVerifier:
    if not isinstance(container.verifier, RealVerifier):
        raise VerificationDependencyUnavailableError("Real verification is not configured.")
    return container.verifier


@router.post("/run", response_model=VerificationReport)
def verify(
    request: VerificationRequest,
    container: ContainerDependency,
    principal: PrincipalDependency,
):
    require_roles(principal, Role.VERIFIER, action="Run independent verification")
    verifier = _live(container)
    try:
        lesson = container.memory.get_lesson(request.lesson_id, request.version)
        return verifier.verify_lesson(lesson, container.settings.verification_policy_version)
    except PortError as exc:
        status = (
            404
            if isinstance(exc, PortNotFoundError)
            else 503
            if isinstance(exc, PortUnavailableError)
            else 504
            if isinstance(exc, PortTimeoutError)
            else 409
            if isinstance(exc, PortConflictError)
            else 422
        )
        raise TrustMemoryError(
            exc.message, code=exc.code, http_status=status, retryable=exc.retryable, stage=exc.stage
        ) from None


class ReverificationRequest(StrictModel):
    lesson_id: Identifier
    version: int = Field(ge=1)
    idempotency_key: Identifier


@router.post("/reverify", response_model=LessonRecord)
def reverify_lesson(
    request: ReverificationRequest, container: ContainerDependency, principal: PrincipalDependency
):
    require_roles(principal, Role.VERIFIER, action="Reverify existing lesson")
    verifier = _live(container)
    if not isinstance(container.memory, LiveMemoryAdapter):
        raise VerificationDependencyUnavailableError("Live memory is required.")
    try:
        return reverify(
            container.memory.services,
            verifier,
            request.lesson_id,
            request.version,
            request.idempotency_key,
            container.settings.verification_policy_version,
        )
    except PortError as exc:
        raise TrustMemoryError(
            exc.message, code=exc.code, http_status=409 if isinstance(exc, PortConflictError) else 422
        ) from None


def _read(method, identifier: str):
    try:
        return method(identifier)
    except (sqlite3.Error, OSError, ValueError) as exc:
        raise VerificationDependencyUnavailableError("Verification evidence storage is unavailable.") from exc


@router.get("/fixtures")
def fixtures(principal: PrincipalDependency):
    from backend.app.verification.fixtures import FIXTURES

    require_roles(principal, Role.AGENT, Role.VERIFIER, Role.CURATOR, Role.AUDITOR,
                  action="Read registered fixtures")
    return [fixture.metadata for fixture in FIXTURES.values()]


@router.get("/runbooks")
def runbooks(container: ContainerDependency, principal: PrincipalDependency):
    require_roles(
        principal, Role.AGENT, Role.VERIFIER, Role.CURATOR, Role.AUDITOR, action="Read curated runbooks"
    )
    return _live(container).runbooks.list()


@router.get("/evidence/{evidence_id}")
def evidence(
    evidence_id: Identifier,
    container: ContainerDependency,
    principal: PrincipalDependency,
):
    require_roles(principal, Role.VERIFIER, Role.AUDITOR, Role.CURATOR, action="Read verification evidence")
    result = _read(_live(container).store.get_evidence, evidence_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Evidence not found.")
    return result


@router.get("/{verification_id}", response_model=VerificationReport)
def report(
    verification_id: Identifier,
    container: ContainerDependency,
    principal: PrincipalDependency,
):
    require_roles(principal, Role.VERIFIER, Role.AUDITOR, Role.CURATOR, action="Read verification report")
    result = _read(_live(container).store.get_report, verification_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Verification report not found.")
    return result


@router.get("/{verification_id}/evidence")
def report_evidence(
    verification_id: Identifier,
    container: ContainerDependency,
    principal: PrincipalDependency,
):
    require_roles(principal, Role.VERIFIER, Role.AUDITOR, Role.CURATOR, action="Read verification evidence")
    store = _live(container).store
    if _read(store.get_report, verification_id) is None:
        raise HTTPException(status_code=404, detail="Verification report not found.")
    return _read(store.list_evidence, verification_id)
