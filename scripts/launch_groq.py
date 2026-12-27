#!/usr/bin/env python3
"""Start TrustMemory with Groq. Prompt privately when no key is in the environment."""

import argparse
import getpass
import importlib.util
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def provider_environment(environ, *, interactive, prompt=getpass.getpass):
    """Build a child environment without writing credentials to disk."""
    env = dict(environ)
    key = env.get("LLM_API_KEY", "").strip()
    if not key:
        if not interactive:
            raise ValueError("No LLM_API_KEY is configured. Run this launcher in an interactive terminal.")
        key = prompt("Enter your Groq API key (hidden): ").strip()
    if not key:
        raise ValueError("No API key entered. Backend was not started.")
    env.update({
        "LLM_PROVIDER": "openai_compatible",
        "LLM_API_KEY": key,
        "LLM_BASE_URL": "https://api.groq.com/openai/v1",
        "LLM_MODEL": "openai/gpt-oss-120b",
        "DEPENDENCY_MODE": "live",
        "LLM_FALLBACK_ENABLED": "true",
    })
    env.setdefault("AGENT_TIMEOUT_SECONDS", "120")
    # This launcher binds only to loopback for local development.
    # Explicit authentication settings always take precedence.
    if env.get("APP_ENV", "development").lower() != "production":
        env.setdefault("MEMORY_API_AUTH_MODE", "disabled")
    return env


def ensure_project_python():
    """Use the project's virtual environment even when invoked with system Python."""
    venv = ROOT / ".venv"
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if python.is_file() and Path(sys.prefix).resolve() != venv.resolve():
        os.execv(str(python), [str(python), str(Path(__file__).resolve()), *sys.argv[1:]])
    if sys.version_info < (3, 11) or importlib.util.find_spec("uvicorn") is None:
        print("Install project dependencies first. From TrustMemory run:", file=sys.stderr)
        print("  python3.13 -m venv .venv", file=sys.stderr)
        print("  .venv/bin/python -m pip install -e .", file=sys.stderr)
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true", help="Reload backend code during local development")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if not ensure_project_python():
        return 1
    try:
        env = provider_environment(os.environ, interactive=sys.stdin.isatty())
    except (ValueError, EOFError, KeyboardInterrupt):
        print("\nCredential entry cancelled or unavailable. Backend was not started.", file=sys.stderr)
        return 1
    os.chdir(ROOT)
    print(f"Starting TrustMemory with Groq on http://127.0.0.1:{args.port}", flush=True)
    os.execve(sys.executable, [
        sys.executable, "-m", "uvicorn", "backend.app.main:app",
        "--host", "127.0.0.1", "--port", str(args.port),
        *(["--reload"] if args.reload else []),
    ], env)


if __name__ == "__main__":
    sys.exit(main())
