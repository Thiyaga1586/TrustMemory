import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("launch_groq", Path(__file__).resolve().parents[2] / "scripts" / "launch_groq.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


def test_prompts_only_when_missing():
    calls = []
    env = launcher.provider_environment({}, interactive=True, prompt=lambda message: calls.append(message) or "test-secret")
    assert len(calls) == 1
    assert env["LLM_API_KEY"] == "test-secret"
    assert env["LLM_MODEL"] == "openai/gpt-oss-120b"
    assert env["DEPENDENCY_MODE"] == "live"
    existing = launcher.provider_environment({"LLM_API_KEY": "existing"}, interactive=False,
                                             prompt=lambda _: pytest.fail("unexpected prompt"))
    assert existing["LLM_API_KEY"] == "existing"


def test_missing_or_empty_key_rejected():
    with pytest.raises(ValueError):
        launcher.provider_environment({}, interactive=False)
    with pytest.raises(ValueError):
        launcher.provider_environment({}, interactive=True, prompt=lambda _: "")
