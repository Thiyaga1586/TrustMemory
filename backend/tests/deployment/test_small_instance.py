"""Release-config invariants and unsafe production dotenv inputs."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("production_env", ROOT / "deploy/aws/validate_env.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def configured_file(tmp_path):
    text = (ROOT / "deploy/aws/.env.production.example").read_text()
    text = text.replace("replace-with-your-domain.duckdns.org", "tm.example.org")
    text = text.replace("replace-with-your-email@example.com", "ops@example.org")
    text = text.replace("LLM_API_KEY=\n", "LLM_API_KEY=synthetic-test-value\n")
    entries = [{"principal": "curator_ops", "roles": ["curator", "auditor"], "token_sha256": "a" * 64}]
    text = text.replace("MEMORY_API_KEYS=\n", "MEMORY_API_KEYS='" + json.dumps(entries) + "'\n")
    path = tmp_path / "production.env"
    path.write_text(text)
    path.chmod(0o600)
    return path


def test_accepted_config_matches_actual_application_schemas(tmp_path):
    from backend.app.core.config import Settings
    from backend.app.memory.api.security import MemoryApiSecurity
    values = MODULE.validate(configured_file(tmp_path))
    assert Settings.from_env(values).is_production
    assert MemoryApiSecurity.from_env(values).principal_count == 1


@pytest.mark.parametrize("old,new", [
    ("APP_ENV=production", "APP_ENV=development"),
    ("DEPENDENCY_MODE=live", "DEPENDENCY_MODE=fake"),
    ("MEMORY_API_AUTH_MODE=required", "MEMORY_API_AUTH_MODE=disabled"),
    ("ALLOW_SIMULATED_DEPENDENCIES=false", "ALLOW_SIMULATED_DEPENDENCIES=true"),
    ("MEMORY_API_ACCEPT_SIMULATED_REPORTS=false", "MEMORY_API_ACCEPT_SIMULATED_REPORTS=true"),
    ("LLM_API_KEY=synthetic-test-value", "LLM_API_KEY="),
    ("LLM_API_KEY=synthetic-test-value", "LLM_API_KEY=$(touch /tmp/should-not-run)"),
    ("LLM_API_KEY=synthetic-test-value", "LLM_API_KEY=`echo unsafe`"),
    ("https://tm.example.org", "http://tm.example.org"),
    ("LLM_PROVIDER=openai_compatible", "LLM_PROVIDER=fake"),
    ('"token_sha256"', '"token"'),
    ("a" * 64, "invalid-digest"),
    ("DOMAIN=tm.example.org", "DOMAIN=tm.example.org;echo unsafe"),
])
def test_refuses_unsafe_configuration_without_echoing_values(tmp_path, old, new):
    path = configured_file(tmp_path)
    path.write_text(path.read_text().replace(old, new))
    result = subprocess.run([sys.executable, str(ROOT / "deploy/aws/validate_env.py"), str(path)], capture_output=True, text=True)
    assert result.returncode == 1
    assert "synthetic-test-value" not in result.stdout + result.stderr
    assert "invalid-digest" not in result.stdout + result.stderr


def test_private_permissions_and_duplicate_keys(tmp_path):
    path = configured_file(tmp_path)
    path.chmod(0o644)
    with pytest.raises(ValueError):
        MODULE.validate(path)
    path.chmod(0o600)
    path.write_text(path.read_text() + "DOMAIN=tm.example.org\n")
    with pytest.raises(ValueError):
        MODULE.validate(path)


def test_literal_secret_is_never_executed(tmp_path):
    path = configured_file(tmp_path)
    marker = tmp_path / "executed"
    path.write_text(path.read_text().replace("LLM_API_KEY=synthetic-test-value", f"LLM_API_KEY='$(touch {marker})'"))
    values = MODULE.validate(path)
    assert values["LLM_API_KEY"].startswith("$(touch")
    assert not marker.exists()


def test_deploy_and_rollback_do_not_source_secret_file():
    for name in ("deploy.sh", "rollback.sh"):
        script = (ROOT / "deploy/aws" / name).read_text()
        assert 'source "${ENV_FILE}"' not in script
        assert "validate_env.py" in script


def test_deploy_runs_sequential_builds_and_preserves_release_tag(tmp_path):
    """Run the actual script with host/cloud commands replaced by local fakes."""
    import shutil
    env_file = configured_file(tmp_path)
    app = tmp_path / "app"
    scripts = app / "deploy/aws"
    scripts.mkdir(parents=True)
    (app / ".git").mkdir()
    for name in ("deploy.sh", "validate_env.py"):
        shutil.copy(ROOT / "deploy/aws" / name, scripts / name)
    logs = tmp_path / "logs"
    logs.mkdir()
    bins = tmp_path / "bin"
    bins.mkdir()
    command_log = tmp_path / "commands"
    commands = {
        "stat": "echo 600",
        "git": 'if [ "$1" = rev-parse ]; then echo abc123release; elif [ "$1" = show-ref ]; then exit 1; fi',
        "sudo": 'if [ "$1" = tee ]; then shift; exec tee "$@"; fi; exit 0',
        "docker": 'echo "$*" >> "$COMMAND_LOG"; if [ "$1" = inspect ]; then echo healthy; fi',
    }
    for name, body in commands.items():
        f = bins / name
        f.write_text("#!/bin/sh\n" + body + "\n")
        f.chmod(0o700)
    env = dict(os.environ, PATH=str(bins) + os.pathsep + os.environ["PATH"],
               TRUSTMEMORY_APP_DIR=str(app), TRUSTMEMORY_ENV_FILE=str(env_file),
               TRUSTMEMORY_DATA_DIR=str(tmp_path / "data"), TRUSTMEMORY_LOG_DIR=str(logs),
               COMMAND_LOG=str(command_log))
    result = subprocess.run(["bash", str(scripts / "deploy.sh"), "approved-ref"], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert (logs / "current_tag").read_text().strip() == "abc123release"
    calls = command_log.read_text().splitlines()
    builds = [x for x in calls if " build" in x]
    assert len(builds) == 2 and builds[0].endswith("build backend") and builds[1].endswith("build web")
    assert "synthetic-test-value" not in result.stdout + result.stderr + command_log.read_text()
