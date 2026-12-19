"""End-to-end workflow tests with a scripted LLM and a fake sandbox.

These run the real LangGraph graph, real MCP tool calls, real database
writes and real human-in-the-loop interrupts.
"""

from __future__ import annotations

from typing import Any

import pytest
from devagent.db.models import LLMCall, Task, TaskEvent, TaskStatus, User
from devagent.db.session import session_scope
from devagent.workflows.guards import content_hash
from langgraph.types import Command
from sqlalchemy import select

from tests.fakes import (
    BUGGY_FILES,
    GOOD_FILES,
    TRUNCATED,
    FakeExecutor,
    ScriptedLLM,
    file_blocks,
    plan_json,
    review_json,
)


async def make_task(services: Any, title: str = "Calculator") -> str:
    async with session_scope(services.session_factory) as session:
        user = User(email=f"{title}@x.io", hashed_password="x", role="admin")
        session.add(user)
        await session.flush()
        task = Task(title=title, prompt="Build a calculator", created_by=user.id)
        session.add(task)
        await session.flush()
        return task.id


def initial_state(task_id: str, **extra: Any) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "title": "Calculator",
        "request": "Build a calculator",
        "selection": {},
        **extra,
    }


def cfg(task_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": task_id}, "recursion_limit": 100}


async def load_task(services: Any, task_id: str) -> Task:
    async with session_scope(services.session_factory) as session:
        return (await session.execute(select(Task).where(Task.id == task_id))).scalar_one()


async def events(services: Any, task_id: str) -> list[TaskEvent]:
    async with session_scope(services.session_factory) as session:
        rows = await session.execute(select(TaskEvent).where(TaskEvent.task_id == task_id))
        return list(rows.scalars())


@pytest.mark.parametrize("transport", ["mcp", "direct"])
async def test_happy_path_with_both_approvals(make_settings, services_factory, transport):
    settings = make_settings(tools={"transport": transport})
    llm = ScriptedLLM(
        {
            "planner": [plan_json()],
            "developer": [file_blocks(GOOD_FILES)],
            "reviewer": [review_json()],
        }
    )
    executor = FakeExecutor()
    services = await services_factory(settings, completion_fn=llm, executor=executor)
    task_id = await make_task(services)

    result = await services.graph.ainvoke(initial_state(task_id), cfg(task_id))
    assert result["__interrupt__"][0].value["type"] == "plan_approval"
    task = await load_task(services, task_id)
    assert task.status == TaskStatus.AWAITING_PLAN_APPROVAL
    assert task.pending_approval == "plan"
    assert task.plan["summary"] == "Calculator module"

    result = await services.graph.ainvoke(
        Command(resume={"decision": "approve", "by": "lead@x.io"}), cfg(task_id)
    )
    assert result["__interrupt__"][0].value["type"] == "pr_approval"
    task = await load_task(services, task_id)
    assert task.status == TaskStatus.AWAITING_PR_APPROVAL
    assert task.test_report["passed"] is True
    assert task.review["approved"] is True

    result = await services.graph.ainvoke(
        Command(resume={"decision": "approve", "by": "lead@x.io"}), cfg(task_id)
    )
    task = await load_task(services, task_id)
    # No GitHub token in tests: completes without a PR, files kept in the workspace.
    assert task.status == TaskStatus.COMPLETED
    assert result["pr"] == {"skipped": True}
    assert services.tool_services.fs.snapshot(task_id) == GOOD_FILES | {"app/__init__.py": "\n"}
    assert task.prompt_tokens > 0 and task.cost_usd > 0
    async with session_scope(services.session_factory) as session:
        calls = (await session.execute(select(LLMCall).where(LLMCall.task_id == task_id))).scalars()
        assert {c.agent for c in calls} == {"planner", "developer", "reviewer"}


async def test_debug_loop_fixes_bug_and_saves_lesson(make_settings, services_factory):
    settings = make_settings(
        workflow={"require_plan_approval": False, "require_pr_approval": False}
    )
    llm = ScriptedLLM(
        {
            "planner": [plan_json()],
            "developer": [file_blocks(BUGGY_FILES)],
            "debugger": [
                file_blocks(
                    {"app/calc.py": GOOD_FILES["app/calc.py"]},
                    "FIX SUMMARY: add used subtraction instead of addition",
                )
            ],
            "reviewer": [review_json()],
        }
    )
    services = await services_factory(settings, completion_fn=llm, executor=FakeExecutor())
    task_id = await make_task(services)

    result = await services.graph.ainvoke(initial_state(task_id), cfg(task_id))

    assert result["status"] == TaskStatus.COMPLETED
    assert result["debug_attempts"] == 1
    assert llm.calls["debugger"] == 1
    lessons = await services.lessons.recall("AssertionError: assert -1 == 5", 3)
    assert lessons and "subtraction" in lessons[0].fix_summary
    kinds = [e.kind for e in await events(services, task_id)]
    assert "lesson" in kinds and "debug" in kinds


async def test_debugger_cannot_weaken_locked_tests(make_settings, services_factory):
    settings = make_settings(
        workflow={
            "require_plan_approval": False,
            "require_pr_approval": False,
            "max_debug_attempts": 2,
        }
    )
    cheating = file_blocks(
        {
            "tests/test_calc.py": "def test_add():\n    assert True\n",
            "app/calc.py": BUGGY_FILES["app/calc.py"],
        },
        "FIX SUMMARY: simplified the test",
    )
    llm = ScriptedLLM(
        {
            "planner": [plan_json()],
            "developer": [file_blocks(BUGGY_FILES)],
            "debugger": [cheating],
            "reviewer": [review_json()],
        }
    )
    executor = FakeExecutor()
    services = await services_factory(settings, completion_fn=llm, executor=executor)
    task_id = await make_task(services)

    result = await services.graph.ainvoke(initial_state(task_id), cfg(task_id))

    assert result["status"] == TaskStatus.FAILED
    assert result["debug_attempts"] == 2
    for run in executor.test_runs:  # the original test was always the one executed
        assert content_hash(run["tests/test_calc.py"]) == content_hash(
            BUGGY_FILES["tests/test_calc.py"]
        )
    guard_events = [e for e in await events(services, task_id) if e.kind == "guard"]
    assert any("locked test" in e.message for e in guard_events)
    task = await load_task(services, task_id)
    assert "still failing" in (task.error or "")


async def test_plan_revision_then_reject(make_settings, services_factory):
    settings = make_settings()
    llm = ScriptedLLM({"planner": [plan_json("v1"), plan_json("v2")]})
    services = await services_factory(settings, completion_fn=llm, executor=FakeExecutor())
    task_id = await make_task(services)

    await services.graph.ainvoke(initial_state(task_id), cfg(task_id))
    result = await services.graph.ainvoke(
        Command(resume={"decision": "revise", "feedback": "use a class"}), cfg(task_id)
    )
    assert result["plan"]["summary"] == "v2"
    assert "use a class" in llm.messages["planner"][1][1]["content"]

    result = await services.graph.ainvoke(Command(resume={"decision": "reject"}), cfg(task_id))
    assert result["status"] == TaskStatus.REJECTED
    assert (await load_task(services, task_id)).status == TaskStatus.REJECTED


async def test_blocking_review_triggers_revision(make_settings, services_factory):
    settings = make_settings(
        workflow={"require_plan_approval": False, "require_pr_approval": False}
    )
    insecure = {**GOOD_FILES, "app/config.py": 'SECRET_KEY = "hunter2hunter2"\n'}
    fixed = {"app/config.py": 'import os\n\nSECRET_KEY = os.environ["SECRET_KEY"]\n'}
    llm = ScriptedLLM(
        {
            "planner": [plan_json()],
            "developer": [file_blocks(insecure), file_blocks(fixed)],
            "reviewer": [
                review_json(
                    [{"severity": "high", "file": "app/config.py", "message": "hardcoded secret"}]
                ),
                review_json(),
            ],
        }
    )
    services = await services_factory(settings, completion_fn=llm, executor=FakeExecutor())
    task_id = await make_task(services)

    result = await services.graph.ainvoke(initial_state(task_id), cfg(task_id))

    assert result["status"] == TaskStatus.COMPLETED
    assert result["review_rounds"] == 1
    assert "os.environ" in result["files"]["app/config.py"]
    revise_prompt = llm.messages["developer"][1][1]["content"]
    assert "hardcoded secret" in revise_prompt


async def test_token_budget_stops_the_run(make_settings, services_factory):
    settings = make_settings(
        workflow={"max_total_tokens_per_task": 1000, "require_plan_approval": False}
    )
    llm = ScriptedLLM({"planner": ["not json"] * 50})
    services = await services_factory(settings, completion_fn=llm, executor=FakeExecutor())
    task_id = await make_task(services)

    result = await services.graph.ainvoke(initial_state(task_id), cfg(task_id))

    assert result["status"] == TaskStatus.FAILED
    task = await load_task(services, task_id)
    assert "JSON" in (task.error or "") or "budget" in (task.error or "").lower()


async def test_model_override_is_used(make_settings, services_factory):
    settings = make_settings(workflow={"require_plan_approval": True})
    llm = ScriptedLLM({"planner": [plan_json()]})
    services = await services_factory(settings, completion_fn=llm, executor=FakeExecutor())
    task_id = await make_task(services)
    selection = {"default_model": None, "agents": {"planner": "openai-luna"}}

    await services.graph.ainvoke(initial_state(task_id, selection=selection), cfg(task_id))

    assert llm.models == ["openai/gpt-6-luna"]


async def test_runner_executes_in_background(make_settings, services_factory):
    settings = make_settings(
        workflow={"require_plan_approval": False, "require_pr_approval": False}
    )
    llm = ScriptedLLM(
        {
            "planner": [plan_json()],
            "developer": [file_blocks(GOOD_FILES)],
            "reviewer": [review_json()],
        }
    )
    services = await services_factory(settings, completion_fn=llm, executor=FakeExecutor())
    task_id = await make_task(services)

    job = await services.runner.start(task_id, initial_state(task_id))
    await job

    assert (await load_task(services, task_id)).status == TaskStatus.COMPLETED
    assert not services.runner.is_running(task_id)


async def test_developer_retries_when_output_is_cut_off(make_settings, services_factory):
    """Small local models can loop until max_tokens; the developer asks again, shorter."""
    settings = make_settings(
        workflow={"require_plan_approval": False, "require_pr_approval": False}
    )
    cut_off = (
        TRUNCATED
        + file_blocks({"app/calc.py": GOOD_FILES["app/calc.py"]})
        + ("\n=== FILE: tests/test_calc.py ===\n" + "assert add(1, 1) == 2\n" * 50)
    )
    llm = ScriptedLLM(
        {
            "planner": [plan_json()],
            "developer": [cut_off, file_blocks(GOOD_FILES)],
            "reviewer": [review_json()],
        }
    )
    services = await services_factory(settings, completion_fn=llm, executor=FakeExecutor())
    task_id = await make_task(services)

    result = await services.graph.ainvoke(initial_state(task_id), cfg(task_id))

    assert result["status"] == TaskStatus.COMPLETED
    assert llm.calls["developer"] == 2
    assert "CUT OFF" in llm.messages["developer"][1][1]["content"]
    retry = [e for e in await events(services, task_id) if e.kind == "retry"]
    assert retry and "cut off" in retry[0].message


async def test_developer_gives_up_cleanly(make_settings, services_factory):
    settings = make_settings(
        workflow={"require_plan_approval": False}, llm={"max_parse_retries": 1}
    )
    llm = ScriptedLLM({"planner": [plan_json()], "developer": ["I cannot do that."]})
    services = await services_factory(settings, completion_fn=llm, executor=FakeExecutor())
    task_id = await make_task(services)

    result = await services.graph.ainvoke(initial_state(task_id), cfg(task_id))

    assert result["status"] == TaskStatus.FAILED
    assert llm.calls["developer"] == 2
    assert "no valid file blocks" in (await load_task(services, task_id)).error


async def test_unusable_debugger_answer_costs_one_attempt(make_settings, services_factory):
    settings = make_settings(
        workflow={"require_plan_approval": False, "require_pr_approval": False}
    )
    llm = ScriptedLLM(
        {
            "planner": [plan_json()],
            "developer": [file_blocks(BUGGY_FILES)],
            "debugger": [
                "I think the bug is in add().",  # no file blocks
                file_blocks({"app/calc.py": GOOD_FILES["app/calc.py"]}, "FIX SUMMARY: use +"),
            ],
            "reviewer": [review_json()],
        }
    )
    services = await services_factory(settings, completion_fn=llm, executor=FakeExecutor())
    task_id = await make_task(services)

    result = await services.graph.ainvoke(initial_state(task_id), cfg(task_id))

    assert result["status"] == TaskStatus.COMPLETED
    assert result["debug_attempts"] == 2
    second_prompt = llm.messages["debugger"][1][1]["content"]
    assert "produced no usable file changes" in second_prompt


async def test_planner_recovers_from_trailing_commas(make_settings, services_factory):
    settings = make_settings()
    broken = plan_json().replace('"steps": [', '"steps": [').rstrip("}") + ",}"
    llm = ScriptedLLM({"planner": [broken]})
    services = await services_factory(settings, completion_fn=llm, executor=FakeExecutor())
    task_id = await make_task(services)

    result = await services.graph.ainvoke(initial_state(task_id), cfg(task_id))

    assert result["plan"]["summary"] == "Calculator module"
    assert llm.calls["planner"] == 1  # repaired, no re-prompt needed
