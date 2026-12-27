#!/usr/bin/env python3
"""Launch local inference without a cloud API key. Use the project Python."""
import argparse
import os
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8012)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    root = Path(__file__).resolve().parents[1]
    python = root / ".venv/bin/python"
    env = dict(os.environ)
    env.update(LLM_PROVIDER="openai_compatible", LLM_API_KEY="ollama",
               LLM_BASE_URL=env.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")+"/v1",
               LLM_MODEL=env.get("OLLAMA_MODEL", "qwen3.5:9b"),
               LLM_LOCAL_OLLAMA="true", LLM_FALLBACK_ENABLED="false",
               DEPENDENCY_MODE="live", LLM_TIMEOUT_SECONDS="120",
               AGENT_TIMEOUT_SECONDS="180", LLM_MAX_OUTPUT_TOKENS="2400")
    if env.get("APP_ENV", "development") != "production":
        env.setdefault("MEMORY_API_AUTH_MODE", "disabled")
    os.chdir(root)
    os.execve(str(python), [str(python), "-m", "uvicorn", "backend.app.main:app",
                           "--host", "127.0.0.1", "--port", str(args.port),
                           *(["--reload"] if args.reload else [])], env)


if __name__ == "__main__":
    main()
