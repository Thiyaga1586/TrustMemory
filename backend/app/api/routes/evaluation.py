"""Run and retrieve persisted evaluation results using fixed benchmark inputs."""

from __future__ import annotations

import json
import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.app.api.dependencies import get_app_settings
from backend.app.core.config import Settings
from backend.app.core.errors import RunNotFoundError, ValidationProblem
from backend.app.evaluation.dataset import load_dataset
from backend.app.evaluation.service import execute_benchmark, root_directory, run_id_for
from backend.app.memory.api.security import Principal, Role, get_principal, require_roles

router = APIRouter(prefix="/evaluation", tags=["evaluation"], dependencies=[Depends(get_principal)])


class BenchmarkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


def _directory(run_id: str):
    if not re.fullmatch(r"benchmark_[a-f0-9]{32}", run_id):
        raise ValidationProblem("Invalid benchmark identifier.")
    directory = root_directory() / run_id
    if not (directory / "report.json").is_file():
        raise RunNotFoundError("Benchmark not found.")
    return directory


@router.get("/dataset")
def get_dataset():
    dataset, checksum = load_dataset()
    return {"dataset": dataset.model_dump(mode="json"), "sha256": checksum}


@router.post("/run")
def run(
    request: BenchmarkRequest,
    settings: Annotated[Settings, Depends(get_app_settings)],
    principal: Annotated[Principal, Depends(get_principal)],
):
    require_roles(principal, Role.VERIFIER, action="Execute benchmark")
    try:
        return execute_benchmark(
            root_directory(), run_id_for(request.idempotency_key), settings.verification_policy_version
        )
    except ValueError as exc:
        raise ValidationProblem(str(exc)) from exc


@router.get("/runs")
def list_reports():
    """Lightweight history for the evaluation workspace, newest first."""
    paths = sorted(
        root_directory().glob("benchmark_*/aggregate.json"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    rows = []
    for path in paths[:100]:
        item = json.loads(path.read_text())
        rows.append(
            {
                "run_id": item["run_id"],
                "dataset_version": item["dataset_version"],
                "expanded": "expanded_population" in item,
                "verification_accuracy": item["verification"]["overall"]["accuracy"],
                "modified_at": path.stat().st_mtime,
            }
        )
    return {"runs": rows}


@router.get("/{run_id}")
def get_report(run_id: str):
    return json.loads((_directory(run_id) / "report.json").read_text())


@router.get("/{run_id}/export/{filename}")
def get_export(
    run_id: str,
    filename: Literal[
        "report.json",
        "aggregate.json",
        "report.md",
        "verification.csv",
        "population.csv",
        "expanded_population.csv",
    ],
):
    path = _directory(run_id) / filename
    if not path.is_file():
        raise RunNotFoundError("Benchmark export not found.")
    return FileResponse(path, filename=filename)


@router.get("/{run_id}/evidence/{evidence_id}")
def get_evidence(run_id: str, evidence_id: str):
    from backend.app.verification.evidence import EvidenceStore

    _directory(run_id)
    path = root_directory() / "evidence" / f"{run_id}.sqlite3"
    if not path.is_file():
        raise RunNotFoundError("Benchmark evidence store not found.")
    record = EvidenceStore(path).get_evidence(evidence_id)
    if record is None:
        raise RunNotFoundError("Benchmark evidence not found.")
    return record
