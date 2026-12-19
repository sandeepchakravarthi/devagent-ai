"""Builds and owns every long-lived service from the configuration."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from devagent.agents.base import AgentContext, PromptLibrary
from devagent.core.config import Settings, get_secret
from devagent.db.session import SessionFactory, create_engine, create_session_factory, create_tables
from devagent.llm.gateway import CompletionFn, LLMGateway
from devagent.memory.long_term import LessonStore
from devagent.memory.short_term import ShortTermMemory, create_short_term_memory
from devagent.services.reporter import TaskReporter
from devagent.services.task_runner import TaskRunner
from devagent.tools.client import ToolClient, build_tool_client
from devagent.tools.code_executor import DockerSandboxExecutor, SandboxExecutor
from devagent.tools.file_tools import WorkspaceFS
from devagent.tools.github_tools import GitHubClient
from devagent.tools.services import ToolServices
from devagent.workflows.orchestration import build_workflow

logger = logging.getLogger(__name__)


@dataclass
class AppServices:
    settings: Settings
    engine: AsyncEngine
    session_factory: SessionFactory
    reporter: TaskReporter
    short_memory: ShortTermMemory
    lessons: LessonStore
    tool_services: ToolServices
    tools: ToolClient
    llm: LLMGateway
    graph: Any
    runner: TaskRunner
    _closers: list[Any] = field(default_factory=list)

    async def close(self) -> None:
        await self.runner.shutdown()
        for closer in reversed(self._closers):
            try:
                await closer()
            except Exception as exc:  # pragma: no cover - best effort
                logger.warning("Error during shutdown: %s", exc)
        await self.engine.dispose()


def recursion_limit(settings: Settings) -> int:
    wf = settings.workflow
    loops = (wf.max_debug_attempts * 2 + 4) * (wf.max_review_rounds + 2)
    return 40 + loops + 4 * wf.max_plan_revisions


async def _checkpointer(settings: Settings, closers: list[Any]) -> tuple[Any, bool]:
    if settings.checkpointer.backend == "memory":
        from langgraph.checkpoint.memory import InMemorySaver

        return InMemorySaver(), False
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    url = get_secret(settings.checkpointer.url_env)
    pool = AsyncConnectionPool(
        conninfo=url or "",
        max_size=settings.database.pool_size,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=False,
    )
    await pool.open()
    closers.append(pool.close)
    saver = AsyncPostgresSaver(pool)  # type: ignore[arg-type]
    await saver.setup()
    return saver, True


async def build_services(
    settings: Settings,
    *,
    database_url: str | None = None,
    completion_fn: CompletionFn | None = None,
    executor: SandboxExecutor | None = None,
    github_transport: httpx.AsyncBaseTransport | None = None,
    short_memory: ShortTermMemory | None = None,
) -> AppServices:
    """Create all services. The keyword arguments exist for tests."""
    closers: list[Any] = []
    engine = create_engine(settings, database_url)
    if settings.database.auto_create_tables:
        await create_tables(engine)
    factory = create_session_factory(engine)
    reporter = TaskReporter(factory)
    memory = short_memory or create_short_term_memory(settings)
    lessons = LessonStore(factory)
    settings.workspace_root.mkdir(parents=True, exist_ok=True)

    tool_services = ToolServices(
        settings=settings,
        fs=WorkspaceFS(settings),
        executor=executor or DockerSandboxExecutor(settings),
        github=GitHubClient(settings, transport=github_transport),
    )
    tools = build_tool_client(tool_services)
    llm = LLMGateway(settings, completion_fn=completion_fn, recorder=reporter)
    ctx = AgentContext(
        settings=settings,
        llm=llm,
        tools=tools,
        reporter=reporter,
        short_memory=memory,
        lessons=lessons if settings.memory.long_term_enabled else None,
        prompts=PromptLibrary(settings.prompts_dir),
    )
    checkpointer, durable = await _checkpointer(settings, closers)
    graph = build_workflow(ctx).compile(checkpointer=checkpointer)
    runner = TaskRunner(
        graph,
        reporter,
        factory,
        max_concurrent=settings.runner.max_concurrent_tasks,
        recursion_limit=recursion_limit(settings),
        durable_checkpoints=durable,
    )
    return AppServices(
        settings=settings,
        engine=engine,
        session_factory=factory,
        reporter=reporter,
        short_memory=memory,
        lessons=lessons,
        tool_services=tool_services,
        tools=tools,
        llm=llm,
        graph=graph,
        runner=runner,
        _closers=closers,
    )
