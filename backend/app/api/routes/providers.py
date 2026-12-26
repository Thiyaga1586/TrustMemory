"""Non-secret availability for the server-configured local inference option."""
import os
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends

from backend.app.memory.api.security import Principal, get_principal

router = APIRouter(prefix="/api/v1/providers", tags=["providers"])


@router.get("/local")
def local_status(principal: Annotated[Principal, Depends(get_principal)]):
    model = os.environ.get("OLLAMA_MODEL", "qwen3.5:9b")
    base = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    try:
        with httpx.Client(timeout=2, trust_env=False) as client:
            data = client.get(base + "/api/tags").raise_for_status().json()
        ready = any(isinstance(item, dict) and model in (item.get("name"), item.get("model"))
                    for item in data.get("models", []))
        return {"provider": "ollama", "model": model, "available": ready,
                "reason": None if ready else "Configured model is not installed."}
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return {"provider": "ollama", "model": model, "available": False,
                "reason": "Local model server is unavailable."}
