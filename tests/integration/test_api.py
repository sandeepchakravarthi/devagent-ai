"""HTTP API tests: auth, RBAC, task lifecycle with approvals, metrics."""

from __future__ import annotations

import asyncio
import io
import zipfile
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from devagent.core.security import hash_password
from devagent.db.models import User
from devagent.db.session import session_scope
from devagent.main import create_app

from tests.fakes import GOOD_FILES, FakeExecutor, ScriptedLLM, file_blocks, plan_json, review_json

PREFIX = "/api/v1"
PASSWORD = "correct-horse-battery"


def default_llm() -> ScriptedLLM:
    return ScriptedLLM(
        {
            "planner": [plan_json()],
            "developer": [file_blocks(GOOD_FILES)],
            "reviewer": [review_json()],
        }
    )


@pytest.fixture
async def api(settings, services_factory) -> AsyncIterator[dict[str, Any]]:
    llm = default_llm()
    services = await services_factory(settings, completion_fn=llm, executor=FakeExecutor())
    app = create_app(settings, services)
    async with app.router.lifespan_context(app):
        async with session_scope(services.session_factory) as session:
            for role in ("developer", "reviewer", "viewer"):
                session.add(
                    User(
                        email=f"{role}@example.com",
                        hashed_password=hash_password(PASSWORD),
                        role=role,
                    )
                )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield {"client": client, "services": services, "llm": llm}


async def token(client: httpx.AsyncClient, email: str, password: str = PASSWORD) -> dict[str, str]:
    response = await client.post(
        f"{PREFIX}/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def wait_for(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    task_id: str,
    status: str,
    timeout: float = 10,
) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        task = (await client.get(f"{PREFIX}/tasks/{task_id}", headers=headers)).json()
        if task["status"] == status:
            return task
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"Task stuck in {task['status']}: {task.get('error')}")
        await asyncio.sleep(0.05)


async def test_login_and_me(api):
    client = api["client"]
    headers = await token(client, "admin@example.com", "admin-password-123")
    me = (await client.get(f"{PREFIX}/auth/me", headers=headers)).json()
    assert me["user"]["role"] == "admin"
    assert "user:manage" in me["permissions"]


async def test_login_rejects_bad_password_and_unknown_user(api):
    client = api["client"]
    for email, pwd in [("developer@example.com", "wrong"), ("ghost@example.com", PASSWORD)]:
        response = await client.post(f"{PREFIX}/auth/login", json={"email": email, "password": pwd})
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid email or password"


async def test_requests_without_or_with_bad_token_are_rejected(api):
    client = api["client"]
    assert (await client.get(f"{PREFIX}/tasks")).status_code == 401
    bad = {"Authorization": "Bearer not-a-jwt"}
    assert (await client.get(f"{PREFIX}/tasks", headers=bad)).status_code == 401


async def test_viewer_cannot_create_and_developer_cannot_approve(api):
    client = api["client"]
    viewer = await token(client, "viewer@example.com")
    response = await client.post(
        f"{PREFIX}/tasks", headers=viewer, json={"prompt": "Build a calculator module"}
    )
    assert response.status_code == 403
    developer = await token(client, "developer@example.com")
    response = await client.post(
        f"{PREFIX}/tasks", headers=developer, json={"prompt": "Build a calculator module"}
    )
    assert response.status_code == 201
    task_id = response.json()["id"]
    await wait_for(client, developer, task_id, "awaiting_plan_approval")
    response = await client.post(
        f"{PREFIX}/tasks/{task_id}/decision",
        headers=developer,
        json={"stage": "plan", "decision": "approve"},
    )
    assert response.status_code == 403


async def test_full_task_lifecycle(api):
    client = api["client"]
    dev = await token(client, "developer@example.com")
    reviewer = await token(client, "reviewer@example.com")

    created = await client.post(
        f"{PREFIX}/tasks",
        headers=dev,
        json={
            "prompt": "Create a calculator module with tests",
            "model_selection": {"agents": {"planner": "ollama-llama"}},
        },
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]
    assert created.json()["title"] == "Create a calculator module with tests"

    task = await wait_for(client, dev, task_id, "awaiting_plan_approval")
    assert task["plan"]["summary"] == "Calculator module"
    assert task["model_selection"]["agents"] == {"planner": "ollama-llama"}

    wrong_stage = await client.post(
        f"{PREFIX}/tasks/{task_id}/decision",
        headers=reviewer,
        json={"stage": "pr", "decision": "approve"},
    )
    assert wrong_stage.status_code == 409
    no_feedback = await client.post(
        f"{PREFIX}/tasks/{task_id}/decision",
        headers=reviewer,
        json={"stage": "plan", "decision": "revise"},
    )
    assert no_feedback.status_code == 422

    approved = await client.post(
        f"{PREFIX}/tasks/{task_id}/decision",
        headers=reviewer,
        json={"stage": "plan", "decision": "approve"},
    )
    assert approved.status_code == 200
    again = await client.post(
        f"{PREFIX}/tasks/{task_id}/decision",
        headers=reviewer,
        json={"stage": "plan", "decision": "approve"},
    )
    assert again.status_code == 409

    task = await wait_for(client, dev, task_id, "awaiting_pr_approval")
    assert task["test_report"]["passed"] is True
    assert task["review"]["approved"] is True

    await client.post(
        f"{PREFIX}/tasks/{task_id}/decision",
        headers=reviewer,
        json={"stage": "pr", "decision": "approve"},
    )
    task = await wait_for(client, dev, task_id, "completed")
    assert task["prompt_tokens"] > 0
    assert "app/calc.py" in task["files"]

    events = (await client.get(f"{PREFIX}/tasks/{task_id}/events", headers=dev)).json()
    kinds = {e["kind"] for e in events}
    assert {"status", "plan", "code", "tests", "review", "decision"} <= kinds
    later = (
        await client.get(
            f"{PREFIX}/tasks/{task_id}/events?after_id={events[-2]['id']}", headers=dev
        )
    ).json()
    assert len(later) == 1

    calls = (await client.get(f"{PREFIX}/tasks/{task_id}/llm-calls", headers=dev)).json()
    assert calls[0]["agent"] == "planner" and calls[0]["model_key"] == "ollama-llama"
    assert api["llm"].models[0] == "ollama_chat/llama3.1:8b"

    download = await client.get(f"{PREFIX}/tasks/{task_id}/download", headers=dev)
    assert download.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(download.content)).namelist()
    assert "tests/test_calc.py" in names

    listed = (await client.get(f"{PREFIX}/tasks?mine=true", headers=dev)).json()
    assert [t["id"] for t in listed] == [task_id]

    admin = await token(client, "admin@example.com", "admin-password-123")
    metrics = (await client.get(f"{PREFIX}/metrics/summary", headers=admin)).json()
    assert metrics["tasks_by_status"]["completed"] == 1
    assert metrics["success_rate"] == 1.0
    assert {a["agent"] for a in metrics["per_agent"]} == {"planner", "developer", "reviewer"}
    assert (await client.get(f"{PREFIX}/metrics/summary", headers=dev)).status_code == 403


async def test_event_stream_ends_with_task(api):
    client = api["client"]
    dev = await token(client, "developer@example.com")
    reviewer = await token(client, "reviewer@example.com")
    task_id = (
        await client.post(
            f"{PREFIX}/tasks", headers=dev, json={"prompt": "Create a calculator module"}
        )
    ).json()["id"]
    await wait_for(client, dev, task_id, "awaiting_plan_approval")
    await client.post(
        f"{PREFIX}/tasks/{task_id}/decision",
        headers=reviewer,
        json={"stage": "plan", "decision": "reject"},
    )
    await wait_for(client, dev, task_id, "rejected")
    async with client.stream("GET", f"{PREFIX}/tasks/{task_id}/events/stream", headers=dev) as resp:
        body = ""
        async for chunk in resp.aiter_text():
            body += chunk
    assert "event: task_event" in body
    assert "event: end" in body and "rejected" in body


async def test_unknown_or_forbidden_model_override(api, make_settings):
    client = api["client"]
    dev = await token(client, "developer@example.com")
    response = await client.post(
        f"{PREFIX}/tasks",
        headers=dev,
        json={"prompt": "Build a calculator module", "model_selection": {"default_model": "nope"}},
    )
    assert response.status_code == 403
    assert "Unknown model" in response.json()["detail"]


async def test_cancel_task(api):
    client = api["client"]
    dev = await token(client, "developer@example.com")
    task_id = (
        await client.post(
            f"{PREFIX}/tasks", headers=dev, json={"prompt": "Build a calculator module"}
        )
    ).json()["id"]
    await wait_for(client, dev, task_id, "awaiting_plan_approval")
    response = await client.post(f"{PREFIX}/tasks/{task_id}/cancel", headers=dev)
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    again = await client.post(f"{PREFIX}/tasks/{task_id}/cancel", headers=dev)
    assert again.status_code == 409


async def test_user_management_is_admin_only(api):
    client = api["client"]
    admin = await token(client, "admin@example.com", "admin-password-123")
    dev = await token(client, "developer@example.com")
    body = {"email": "new@example.com", "password": "a-long-password", "role": "viewer"}
    assert (await client.post(f"{PREFIX}/users", headers=dev, json=body)).status_code == 403
    created = await client.post(f"{PREFIX}/users", headers=admin, json=body)
    assert created.status_code == 201
    assert (await client.post(f"{PREFIX}/users", headers=admin, json=body)).status_code == 409
    bad_role = {**body, "email": "x@example.com", "role": "superuser"}
    assert (await client.post(f"{PREFIX}/users", headers=admin, json=bad_role)).status_code == 422
    user_id = created.json()["id"]
    patched = await client.patch(
        f"{PREFIX}/users/{user_id}", headers=admin, json={"is_active": False}
    )
    assert patched.json()["is_active"] is False
    login = await client.post(
        f"{PREFIX}/auth/login", json={"email": "new@example.com", "password": "a-long-password"}
    )
    assert login.status_code == 401


async def test_models_endpoint_reports_availability(api, monkeypatch):
    client = api["client"]
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    dev = await token(client, "developer@example.com")
    data = (await client.get(f"{PREFIX}/models", headers=dev)).json()
    models = {m["key"]: m for m in data["models"]}
    assert models["ollama-qwen-coder"]["local"] is True
    assert models["openai-luna"]["available"] is True  # OPENAI_API_KEY set in tests
    assert models["anthropic-sonnet"]["available"] is False
    assert data["can_override"] is True
    assert set(data["agents"]) == {"planner", "developer", "debugger", "reviewer"}


async def test_health_endpoints(api):
    client = api["client"]
    assert (await client.get("/health")).json() == {"status": "ok"}
    ready = (await client.get("/health/ready")).json()
    assert ready["checks"]["database"] is True
    assert ready["checks"]["github_configured"] is False
