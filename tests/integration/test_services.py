"""Tests against real PostgreSQL and Redis. Run with: pytest -m services

Start them with `docker compose up -d postgres redis` and set DATABASE_URL,
CHECKPOINT_DATABASE_URL and REDIS_URL (see .env.example).
"""

from __future__ import annotations

import os
import uuid

import pytest
from devagent.db.models import TaskStatus
from devagent.memory.short_term import create_short_term_memory
from langgraph.types import Command

from tests.fakes import GOOD_FILES, FakeExecutor, ScriptedLLM, file_blocks, plan_json, review_json
from tests.integration.test_workflow import cfg, initial_state, load_task, make_task

REQUIRED = ("DATABASE_URL", "CHECKPOINT_DATABASE_URL", "REDIS_URL")
pytestmark = [
    pytest.mark.services,
    pytest.mark.skipif(
        not all(os.getenv(v, "").startswith(("postgres", "redis")) for v in REQUIRED),
        reason="Set DATABASE_URL, CHECKPOINT_DATABASE_URL and REDIS_URL to real services",
    ),
]


@pytest.fixture
def pg_settings(make_settings):
    return make_settings(
        memory={"short_term_backend": "redis"},
        checkpointer={"backend": "postgres"},
    )


async def test_paused_run_survives_a_restart(pg_settings):
    """Plan approval pauses the run; a brand-new process resumes it from Postgres."""
    from devagent.services.container import build_services

    script = {
        "planner": [plan_json()],
        "developer": [file_blocks(GOOD_FILES)],
        "reviewer": [review_json()],
    }
    url = os.environ["DATABASE_URL"]
    first = await build_services(
        pg_settings,
        database_url=url,
        completion_fn=ScriptedLLM(script),
        executor=FakeExecutor(),
    )
    task_id = await make_task(first, title=f"restart-{uuid.uuid4().hex[:6]}")
    result = await first.graph.ainvoke(initial_state(task_id), cfg(task_id))
    assert result["__interrupt__"][0].value["type"] == "plan_approval"
    await first.close()  # simulate the server stopping

    second = await build_services(
        pg_settings,
        database_url=url,
        completion_fn=ScriptedLLM(script),
        executor=FakeExecutor(),
    )
    try:
        result = await second.graph.ainvoke(Command(resume={"decision": "approve"}), cfg(task_id))
        assert result["__interrupt__"][0].value["type"] == "pr_approval"
        result = await second.graph.ainvoke(Command(resume={"decision": "approve"}), cfg(task_id))
        assert result["status"] == TaskStatus.COMPLETED
        assert (await load_task(second, task_id)).status == TaskStatus.COMPLETED
    finally:
        await second.close()


async def test_redis_short_term_memory(pg_settings):
    memory = create_short_term_memory(pg_settings)
    task = f"t-{uuid.uuid4().hex[:8]}"
    assert await memory.ping() is True
    await memory.append(task, "debugger", "assistant", "tried fix A")
    await memory.append(task, "debugger", "assistant", "tried fix B")
    assert [h["content"] for h in await memory.history(task, "debugger")] == [
        "tried fix A",
        "tried fix B",
    ]
    await memory.clear(task)
    assert await memory.history(task, "debugger") == []
