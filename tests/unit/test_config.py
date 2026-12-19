from __future__ import annotations

import json
from pathlib import Path

import pytest
from devagent.core.config import (
    config_file_path,
    deep_merge,
    get_secret,
    load_settings,
)
from devagent.core.exceptions import ConfigError

from tests.conftest import ROOT


@pytest.mark.parametrize("env", ["dev", "prod"])
def test_shipped_configs_are_valid(env):
    settings = load_settings(ROOT / "config" / f"config.{env}.json", project_root=ROOT)
    assert settings.app.environment == env
    assert settings.llm.default_model in settings.llm.models


def test_env_selects_config_file(monkeypatch):
    monkeypatch.setenv("DEVAGENT_ENV", "prod")
    assert config_file_path(ROOT).name == "config.prod.json"
    monkeypatch.setenv("DEVAGENT_CONFIG_PATH", "config/config.dev.json")
    assert config_file_path(ROOT).name == "config.dev.json"


def test_relative_paths_resolve_against_project_root(settings, tmp_path):
    assert settings.prompts_dir == (ROOT / "backend/devagent/prompts").resolve()
    assert settings.workspace_root == (tmp_path / "workspaces")


def _write(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data))
    return path


def _dev() -> dict:
    return json.loads((ROOT / "config" / "config.dev.json").read_text())


def test_unknown_keys_are_rejected(tmp_path):
    data = _dev()
    data["sandbox"]["memmory_limit"] = "1g"  # typo
    with pytest.raises(ConfigError, match="memmory_limit"):
        load_settings(_write(tmp_path, data), project_root=ROOT)


def test_agent_must_reference_known_model(tmp_path):
    data = _dev()
    data["llm"]["agents"]["planner"]["model"] = "does-not-exist"
    with pytest.raises(ConfigError, match="unknown model"):
        load_settings(_write(tmp_path, data), project_root=ROOT)


def test_cloud_model_requires_key_env_and_ollama_requires_base(tmp_path):
    data = _dev()
    del data["llm"]["models"]["openai-luna"]["api_key_env"]
    with pytest.raises(ConfigError, match="api_key_env"):
        load_settings(_write(tmp_path, data), project_root=ROOT)
    data = _dev()
    del data["llm"]["models"]["ollama-llama"]["api_base"]
    with pytest.raises(ConfigError, match="api_base"):
        load_settings(_write(tmp_path, data), project_root=ROOT)


def test_sandbox_user_cannot_be_root(tmp_path):
    data = _dev()
    data["sandbox"]["user"] = "0:0"
    with pytest.raises(ConfigError, match="root"):
        load_settings(_write(tmp_path, data), project_root=ROOT)


def test_missing_and_invalid_files(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_settings(tmp_path / "nope.json", project_root=ROOT)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(ConfigError, match="Invalid JSON"):
        load_settings(bad, project_root=ROOT)


def test_settings_are_immutable(settings):
    with pytest.raises(Exception):  # noqa: B017 - pydantic raises ValidationError
        settings.app.port = 1  # type: ignore[misc]


def test_deep_merge():
    assert deep_merge({"a": {"b": 1, "c": 2}, "d": 1}, {"a": {"b": 9}}) == {
        "a": {"b": 9, "c": 2},
        "d": 1,
    }


def test_get_secret(monkeypatch):
    monkeypatch.setenv("SOME_KEY", "  value ")
    assert get_secret("SOME_KEY") == "value"
    monkeypatch.setenv("EMPTY_KEY", "")
    assert get_secret("EMPTY_KEY", required=False) is None
    with pytest.raises(ConfigError, match="EMPTY_KEY"):
        get_secret("EMPTY_KEY")
