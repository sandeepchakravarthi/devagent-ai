"""Aggregated execution metrics: task outcomes, tokens, cost, latency."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from devagent.api.deps import get_session, require_permission
from devagent.db.models import LLMCall, Task, User

router = APIRouter(prefix="/metrics", tags=["metrics"])


@router.get("/summary")
async def summary(
    _: User = Depends(require_permission("metrics:read")),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    by_status = dict(
        (await session.execute(select(Task.status, func.count()).group_by(Task.status))).all()
    )
    totals = (
        await session.execute(
            select(
                func.count(Task.id),
                func.coalesce(func.sum(Task.prompt_tokens), 0),
                func.coalesce(func.sum(Task.completion_tokens), 0),
                func.coalesce(func.sum(Task.cost_usd), 0.0),
                func.coalesce(func.avg(Task.debug_attempts), 0.0),
            )
        )
    ).one()
    per_model = [
        {
            "model_key": row[0],
            "calls": row[1],
            "failures": row[2],
            "prompt_tokens": int(row[3]),
            "completion_tokens": int(row[4]),
            "cost_usd": round(float(row[5]), 6),
            "avg_latency_ms": round(float(row[6] or 0)),
        }
        for row in (
            await session.execute(
                select(
                    LLMCall.model_key,
                    func.count(LLMCall.id),
                    func.coalesce(func.sum(case((LLMCall.success.is_(False), 1), else_=0)), 0),
                    func.coalesce(func.sum(LLMCall.prompt_tokens), 0),
                    func.coalesce(func.sum(LLMCall.completion_tokens), 0),
                    func.coalesce(func.sum(LLMCall.cost_usd), 0.0),
                    func.avg(LLMCall.latency_ms),
                ).group_by(LLMCall.model_key)
            )
        ).all()
    ]
    per_agent = [
        {"agent": row[0], "calls": row[1], "tokens": int(row[2])}
        for row in (
            await session.execute(
                select(
                    LLMCall.agent,
                    func.count(LLMCall.id),
                    func.coalesce(func.sum(LLMCall.prompt_tokens + LLMCall.completion_tokens), 0),
                ).group_by(LLMCall.agent)
            )
        ).all()
    ]
    finished = by_status.get("completed", 0) + by_status.get("failed", 0)
    return {
        "tasks_total": totals[0],
        "tasks_by_status": by_status,
        "success_rate": round(by_status.get("completed", 0) / finished, 3) if finished else None,
        "prompt_tokens": int(totals[1]),
        "completion_tokens": int(totals[2]),
        "cost_usd": round(float(totals[3]), 6),
        "avg_debug_attempts": round(float(totals[4]), 2),
        "per_model": per_model,
        "per_agent": per_agent,
    }
