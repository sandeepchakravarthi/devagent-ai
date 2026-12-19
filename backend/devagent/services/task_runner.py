"""Runs workflow executions in the background.

HTTP requests return immediately; graphs run as asyncio tasks limited by
``runner.max_concurrent_tasks``. A run paused for human approval holds no
resources: its state lives in the checkpointer until :meth:`resume`.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from langgraph.types import Command
from sqlalchemy import select

from devagent.db.models import TERMINAL_STATUSES, WAITING_STATUSES, Task, TaskStatus
from devagent.db.session import SessionFactory, session_scope
from devagent.services.reporter import TaskReporter
from devagent.workflows.state import HumanDecision, WorkflowState

logger = logging.getLogger(__name__)


class TaskRunner:
    def __init__(
        self,
        graph: Any,
        reporter: TaskReporter,
        session_factory: SessionFactory,
        *,
        max_concurrent: int,
        recursion_limit: int,
        durable_checkpoints: bool,
    ) -> None:
        self._graph = graph
        self._reporter = reporter
        self._factory = session_factory
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._recursion_limit = recursion_limit
        self._durable = durable_checkpoints
        self._running: dict[str, asyncio.Task[None]] = {}

    def _config(self, task_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": task_id}, "recursion_limit": self._recursion_limit}

    def is_running(self, task_id: str) -> bool:
        task = self._running.get(task_id)
        return task is not None and not task.done()

    def _launch(self, task_id: str, payload: Any) -> asyncio.Task[None]:
        if self.is_running(task_id):
            raise RuntimeError(f"Task {task_id} is already running")
        job = asyncio.create_task(self._drive(task_id, payload), name=f"devagent-{task_id}")
        self._running[task_id] = job
        job.add_done_callback(lambda _: self._running.pop(task_id, None))
        return job

    async def start(self, task_id: str, initial_state: WorkflowState) -> asyncio.Task[None]:
        return self._launch(task_id, initial_state)

    async def resume(self, task_id: str, decision: HumanDecision) -> asyncio.Task[None]:
        return self._launch(task_id, Command(resume=decision.model_dump()))

    async def cancel(self, task_id: str) -> None:
        job = self._running.get(task_id)
        if job and not job.done():
            job.cancel()
        await self._reporter.update(task_id, status=TaskStatus.CANCELLED, error="Cancelled by user")
        await self._reporter.event(
            task_id,
            "orchestrator",
            "status",
            "Task cancelled",
            {"status": TaskStatus.CANCELLED.value},
        )

    async def _drive(self, task_id: str, payload: Any) -> None:
        async with self._semaphore:
            try:
                await self._graph.ainvoke(payload, self._config(task_id))
            except asyncio.CancelledError:
                logger.info("Task %s cancelled", task_id)
                raise
            except Exception as exc:  # unexpected bug: never leave a task "running"
                logger.exception("Task %s crashed", task_id)
                await self._reporter.update(
                    task_id, status=TaskStatus.FAILED, error=f"Internal error: {exc}"[:2000]
                )
                await self._reporter.event(
                    task_id,
                    "orchestrator",
                    "error",
                    f"Internal error: {type(exc).__name__}: {exc}"[:2000],
                )

    async def recover(self) -> None:
        """After a restart, resume or fail runs that were in progress."""
        active = {s.value for s in TaskStatus} - {
            s.value for s in TERMINAL_STATUSES | WAITING_STATUSES
        }
        async with session_scope(self._factory) as session:
            rows = (await session.execute(select(Task.id).where(Task.status.in_(active)))).all()
        for (task_id,) in rows:
            if self._durable:
                logger.info("Resuming task %s from its last checkpoint", task_id)
                await self._reporter.event(
                    task_id,
                    "orchestrator",
                    "status",
                    "Server restarted: resuming from the last checkpoint",
                )
                self._launch(task_id, None)
            else:
                await self._reporter.update(
                    task_id,
                    status=TaskStatus.FAILED,
                    error="Server restarted while the task was running (in-memory checkpoints)",
                )

    async def shutdown(self) -> None:
        jobs = [job for job in self._running.values() if not job.done()]
        for job in jobs:
            job.cancel()
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)
