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
    text = text.replace("trustmemory.duckdns.org", "tm.example.org")
    text = text.replace("DUCKDNS_SUBDOMAIN=trustmemory", "DUCKDNS_SUBDOMAIN=")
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
    approved_sha = "b" * 40
    commands = {
        "stat": "echo 600",
        "git": f'if [ "$1" = rev-parse ]; then if [ "$2" = HEAD ]; then echo {approved_sha}; else echo {approved_sha[:12]}; fi; fi',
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
    result = subprocess.run(["bash", str(scripts / "deploy.sh"), approved_sha], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert (logs / "current_tag").read_text().strip() == approved_sha[:12]
    calls = command_log.read_text().splitlines()
    builds = [x for x in calls if " build" in x]
    assert len(builds) == 2 and builds[0].endswith("build backend") and builds[1].endswith("build web")
    assert "synthetic-test-value" not in result.stdout + result.stderr + command_log.read_text()


@pytest.mark.parametrize("ref", ["", "main", "fix/aws-cloudformation-release", "a" * 12, "G" * 40])
def test_deploy_refuses_missing_or_moving_release_ref(ref, tmp_path):
    result = subprocess.run(["bash", str(ROOT / "deploy/aws/deploy.sh"), ref],
                            env={**os.environ, "TRUSTMEMORY_ENV_FILE": str(tmp_path / "missing")},
                            capture_output=True, text=True)
    assert result.returncode == 1
    assert "full 40-character SHA" in result.stderr


def test_deploy_checkout_is_detached_and_has_no_branch_pull():
    script = (ROOT / "deploy/aws/deploy.sh").read_text()
    assert 'git checkout --detach "${REF}"' in script
    assert 'git rev-parse HEAD' in script
    assert "git pull" not in script


def test_duckdns_configuration_requires_matching_private_token(tmp_path):
    path = configured_file(tmp_path)
    source = path.read_text().replace("DOMAIN=tm.example.org", "DOMAIN=trustmemory.duckdns.org")
    source = source.replace("CORS_ORIGINS=https://tm.example.org", "CORS_ORIGINS=https://trustmemory.duckdns.org")
    source = source.replace("DUCKDNS_SUBDOMAIN=", "DUCKDNS_SUBDOMAIN=trustmemory")
    path.write_text(source)
    with pytest.raises(ValueError, match="DuckDNS hostname"):
        MODULE.validate(path)
    path.write_text(source.replace("DUCKDNS_TOKEN=", "DUCKDNS_TOKEN=synthetic-duck-token"))
    assert MODULE.validate(path)["DUCKDNS_SUBDOMAIN"] == "trustmemory"
    path.write_text(path.read_text().replace("DUCKDNS_SUBDOMAIN=trustmemory", "DUCKDNS_SUBDOMAIN=wrong"))
    with pytest.raises(ValueError, match="DuckDNS hostname"):
        MODULE.validate(path)


def test_duckdns_updater_accepts_only_ok_and_waits_for_matching_dns(monkeypatch):
    import importlib.util
    import io
    import urllib.error
    from contextlib import redirect_stdout

    sys.path.insert(0, str(ROOT / "deploy/aws"))
    try:
        spec = importlib.util.spec_from_file_location("duckdns_updater", ROOT / "deploy/aws/update_duckdns.py")
        updater = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(updater)
    finally:
        sys.path.pop(0)

    values = {"DOMAIN": "trustmemory.duckdns.org", "DUCKDNS_SUBDOMAIN": "trustmemory", "DUCKDNS_TOKEN": "private-synthetic-token"}
    requested = []

    class Response:
        def __init__(self, body):
            self.body = body
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def read(self, _limit):
            return self.body

    monkeypatch.setattr(updater, "urlopen", lambda url, timeout: requested.append((url, timeout)) or Response(b"OK\n198.51.100.12\n\nUPDATED\n"))
    answers = iter([[(None, None, None, None, ("198.51.100.11", 443))], [(None, None, None, None, ("198.51.100.12", 443))]])
    monkeypatch.setattr(updater.socket, "getaddrinfo", lambda *_args: next(answers))
    monkeypatch.setattr(updater.time, "sleep", lambda *_args: None)
    output = io.StringIO()
    with redirect_stdout(output):
        updater.update(values)
    assert "domains=trustmemory" in requested[0][0]
    assert "private-synthetic-token" in requested[0][0]
    assert "private-synthetic-token" not in output.getvalue()
    monkeypatch.setattr(updater, "urlopen", lambda *_args, **_kwargs: Response(b"KO"))
    with pytest.raises(ValueError, match="rejected"):
        updater.update(values, wait=False)
    with pytest.raises(ValueError, match="settings must match"):
        updater.update({**values, "DUCKDNS_SUBDOMAIN": "wrong"}, wait=False)


def test_initial_duckdns_update_precedes_container_start_and_cron_is_unconditional():
    deploy = (ROOT / "deploy/aws/deploy.sh").read_text()
    assert deploy.index("update_duckdns.py") < deploy.index("build backend") < deploy.index("up -d")
    bootstrap = (ROOT / "deploy/aws/bootstrap.sh").read_text()
    assert "@reboot root /usr/local/bin/trustmemory-duckdns-update" in bootstrap
    assert "*/15 * * * * root /usr/local/bin/trustmemory-duckdns-update" in bootstrap
