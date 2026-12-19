"""Shared fixtures. Tests never call real LLMs, GitHub or Docker unless marked."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from devagent.core.config import Settings, deep_merge, find_project_root, load_settings
from devagent.memory.short_term import InMemoryShortTermMemory

ROOT = find_project_root()

TEST_ENV = {
    "JWT_SECRET": "test-secret-that-is-long-enough-for-hs256-signing-0123456789",
    "ADMIN_EMAIL": "admin@example.com",
    "ADMIN_PASSWORD": "admin-password-123",
    "OPENAI_API_KEY": "sk-test",
    "GITHUB_TOKEN": "",
}


@pytest.fixture(autouse=True)
def _test_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in TEST_ENV.items():
        monkeypatch.setenv(key, value)
    for key in ("DEVAGENT_CONFIG_PATH", "LANGSMITH_TRACING"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DEVAGENT_ENV", "dev")


def base_overrides(tmp_path: Path) -> dict[str, Any]:
    return {
        "app": {"environment": "test"},
        "paths": {"workspace_root": str(tmp_path / "workspaces")},
        "memory": {"short_term_backend": "memory"},
        "checkpointer": {"backend": "memory"},
        "monitoring": {"otel_enabled": False},
        "llm": {"retry_backoff_seconds": 0},
    }


@pytest.fixture
def make_settings(tmp_path: Path) -> Callable[..., Settings]:
    def factory(**overrides: Any) -> Settings:
        merged = deep_merge(base_overrides(tmp_path), overrides)
        return load_settings(ROOT / "config" / "config.dev.json", merged, ROOT)

    return factory


@pytest.fixture
def settings(make_settings: Callable[..., Settings]) -> Settings:
    return make_settings()


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    return f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"


@pytest.fixture
def memory() -> InMemoryShortTermMemory:
    return InMemoryShortTermMemory()


@pytest.fixture
async def services_factory(db_url: str, memory: InMemoryShortTermMemory) -> AsyncIterator[Any]:
    from devagent.services.container import build_services

    created: list[Any] = []

    async def factory(settings: Settings, **kwargs: Any) -> Any:
        kwargs.setdefault("database_url", db_url)
        kwargs.setdefault("short_memory", memory)
        services = await build_services(settings, **kwargs)
        created.append(services)
        return services

    yield factory
    for services in created:
        await services.close()


def docker_available() -> bool:
    try:
        import docker

        client = docker.from_env()
        client.ping()
        client.images.get(os.getenv("DEVAGENT_SANDBOX_IMAGE", "devagent-sandbox:latest"))
        return True
    except Exception:
        return False
