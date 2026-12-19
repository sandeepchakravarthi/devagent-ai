"""Persists task progress: status changes, timeline events and LLM usage."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import update

from devagent.db.models import TERMINAL_STATUSES, LLMCall, Task, TaskEvent, TaskStatus
from devagent.db.session import SessionFactory, session_scope
from devagent.llm.gateway import LLMUsage

logger = logging.getLogger(__name__)


class TaskReporter:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._factory = session_factory

    async def event(
        self,
        task_id: str,
        agent: str,
        kind: str,
        message: str,
        data: dict[str, Any] | None = None,
    ) -> None:
        logger.info("[%s] %s/%s: %s", task_id[:8], agent, kind, message)
        async with session_scope(self._factory) as session:
            session.add(
                TaskEvent(task_id=task_id, agent=agent, kind=kind, message=message, data=data)
            )

    async def update(self, task_id: str, **fields: Any) -> None:
        status = fields.get("status")
        if isinstance(status, TaskStatus):
            fields["status"] = status.value
        if fields.get("status") in {s.value for s in TERMINAL_STATUSES}:
            fields.setdefault("completed_at", datetime.now(UTC))
            fields.setdefault("pending_approval", None)
        fields["updated_at"] = datetime.now(UTC)
        async with session_scope(self._factory) as session:
            await session.execute(update(Task).where(Task.id == task_id).values(**fields))

    async def set_status(self, task_id: str, status: TaskStatus, agent: str, message: str) -> None:
        await self.update(task_id, status=status)
        await self.event(task_id, agent, "status", message, {"status": status.value})

    # UsageRecorder protocol --------------------------------------------------
    async def record(
        self,
        *,
        task_id: str,
        agent: str,
        usage: LLMUsage | None,
        model_key: str,
        success: bool,
        error: str | None,
    ) -> None:
        async with session_scope(self._factory) as session:
            session.add(
                LLMCall(
                    task_id=task_id,
                    agent=agent,
                    model_key=model_key,
                    provider=usage.provider if usage else "",
                    prompt_tokens=usage.prompt_tokens if usage else 0,
                    completion_tokens=usage.completion_tokens if usage else 0,
                    cost_usd=usage.cost_usd if usage else 0.0,
                    latency_ms=usage.latency_ms if usage else 0,
                    success=success,
                    error=error,
                )
            )
            if usage:
                await session.execute(
                    update(Task)
                    .where(Task.id == task_id)
                    .values(
                        prompt_tokens=Task.prompt_tokens + usage.prompt_tokens,
                        completion_tokens=Task.completion_tokens + usage.completion_tokens,
                        cost_usd=Task.cost_usd + usage.cost_usd,
                    )
                )
