"""Task endpoints: create, list, inspect, approve, cancel, stream, download."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from devagent.api.deps import get_services, get_session, require_permission
from devagent.api.schemas import (
    DecisionRequest,
    EventOut,
    LLMCallOut,
    TaskCreate,
    TaskDetail,
    TaskSummary,
)
from devagent.core.exceptions import ModelNotAllowedError
from devagent.core.security import has_permission
from devagent.db.models import TERMINAL_STATUSES, LLMCall, Task, TaskEvent, TaskStatus, User
from devagent.llm.gateway import validate_selection
from devagent.services.container import AppServices
from devagent.workflows.state import HumanDecision

router = APIRouter(prefix="/tasks", tags=["tasks"])
_STAGE_STATUS = {
    "plan": TaskStatus.AWAITING_PLAN_APPROVAL,
    "pr": TaskStatus.AWAITING_PR_APPROVAL,
}


def _summary(task: Task) -> TaskSummary:
    data = TaskSummary.model_validate(task)
    data.created_by_email = task.creator.email if task.creator else None
    return data


async def _get_task(session: AsyncSession, task_id: str) -> Task:
    task = (await session.execute(select(Task).where(Task.id == task_id))).scalar_one_or_none()
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    return task


@router.post("", response_model=TaskSummary, status_code=status.HTTP_201_CREATED)
async def create_task(
    body: TaskCreate,
    user: User = Depends(require_permission("task:create")),
    session: AsyncSession = Depends(get_session),
    services: AppServices = Depends(get_services),
) -> TaskSummary:
    settings = services.settings
    try:
        selection = validate_selection(
            settings,
            body.model_selection,
            may_override=has_permission(settings, user.role, "model:override"),
        )
    except ModelNotAllowedError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    title = (body.title or body.prompt.strip().splitlines()[0])[:80].strip() or "Untitled task"
    task = Task(
        title=title,
        prompt=body.prompt.strip(),
        created_by=user.id,
        model_selection=selection.model_dump(),
        status=TaskStatus.QUEUED.value,
    )
    session.add(task)
    await session.flush()
    session.add(
        TaskEvent(
            task_id=task.id,
            agent="orchestrator",
            kind="status",
            message=f"Task created by {user.email}",
            data={"status": "queued"},
        )
    )
    await session.commit()
    await session.refresh(task, ["creator"])
    await services.runner.start(
        task.id,
        {
            "task_id": task.id,
            "title": title,
            "request": task.prompt,
            "selection": selection.model_dump(),
            "tokens_used": 0,
        },
    )
    return _summary(task)


@router.get("", response_model=list[TaskSummary])
async def list_tasks(
    status_filter: str | None = Query(default=None, alias="status"),
    mine: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_permission("task:read")),
    session: AsyncSession = Depends(get_session),
) -> list[TaskSummary]:
    query = select(Task).order_by(Task.created_at.desc()).limit(limit).offset(offset)
    if status_filter:
        query = query.where(Task.status == status_filter)
    if mine:
        query = query.where(Task.created_by == user.id)
    return [_summary(t) for t in (await session.execute(query)).scalars()]


@router.get("/{task_id}", response_model=TaskDetail)
async def get_task(
    task_id: str,
    _: User = Depends(require_permission("task:read")),
    session: AsyncSession = Depends(get_session),
) -> TaskDetail:
    task = await _get_task(session, task_id)
    detail = TaskDetail.model_validate(task)
    detail.created_by_email = task.creator.email if task.creator else None
    return detail


@router.get("/{task_id}/events", response_model=list[EventOut])
async def list_events(
    task_id: str,
    after_id: int = 0,
    _: User = Depends(require_permission("task:read")),
    session: AsyncSession = Depends(get_session),
) -> list[TaskEvent]:
    await _get_task(session, task_id)
    rows = await session.execute(
        select(TaskEvent)
        .where(TaskEvent.task_id == task_id, TaskEvent.id > after_id)
        .order_by(TaskEvent.id)
        .limit(500)
    )
    return list(rows.scalars())


@router.get("/{task_id}/events/stream")
async def stream_events(
    task_id: str,
    request: Request,
    after_id: int = 0,
    _: User = Depends(require_permission("task:read")),
    services: AppServices = Depends(get_services),
) -> EventSourceResponse:
    """Server-sent events with the task timeline, ending when the task ends."""
    async with services.session_factory() as session:
        await _get_task(session, task_id)

    async def generator() -> AsyncIterator[dict[str, Any]]:
        last_id = after_id
        while not await request.is_disconnected():
            async with services.session_factory() as session:
                rows = (
                    (
                        await session.execute(
                            select(TaskEvent)
                            .where(TaskEvent.task_id == task_id, TaskEvent.id > last_id)
                            .order_by(TaskEvent.id)
                            .limit(200)
                        )
                    )
                    .scalars()
                    .all()
                )
                current = (
                    await session.execute(select(Task.status).where(Task.id == task_id))
                ).scalar_one()
            for row in rows:
                last_id = row.id
                yield {
                    "event": "task_event",
                    "id": str(row.id),
                    "data": EventOut.model_validate(row).model_dump_json(),
                }
            if current in {s.value for s in TERMINAL_STATUSES} and not rows:
                yield {"event": "end", "data": json.dumps({"status": current})}
                return
            await asyncio.sleep(1.0)

    return EventSourceResponse(generator(), ping=15)


@router.get("/{task_id}/llm-calls", response_model=list[LLMCallOut])
async def list_llm_calls(
    task_id: str,
    _: User = Depends(require_permission("task:read")),
    session: AsyncSession = Depends(get_session),
) -> list[LLMCall]:
    await _get_task(session, task_id)
    rows = await session.execute(
        select(LLMCall).where(LLMCall.task_id == task_id).order_by(LLMCall.id)
    )
    return list(rows.scalars())


@router.post("/{task_id}/decision", response_model=TaskSummary)
async def decide(
    task_id: str,
    body: DecisionRequest,
    user: User = Depends(require_permission("task:approve")),
    session: AsyncSession = Depends(get_session),
    services: AppServices = Depends(get_services),
) -> TaskSummary:
    task = await _get_task(session, task_id)
    if task.status != _STAGE_STATUS[body.stage].value or task.pending_approval != body.stage:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Task is not waiting for {body.stage} approval (status: {task.status})",
        )
    if body.decision == "revise" and not body.feedback.strip():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Feedback is required when asking for a revision"
        )
    if services.runner.is_running(task_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "Task is still running")
    # Claim the approval atomically so two reviewers cannot both resume the run.
    claimed = await session.execute(
        update(Task)
        .where(Task.id == task_id, Task.pending_approval == body.stage)
        .values(pending_approval=None)
    )
    if claimed.rowcount != 1:  # type: ignore[attr-defined]
        raise HTTPException(status.HTTP_409_CONFLICT, "This approval was already handled")
    await session.commit()
    await services.runner.resume(
        task_id, HumanDecision(decision=body.decision, feedback=body.feedback, by=user.email)
    )
    await session.refresh(task)
    return _summary(task)


@router.post("/{task_id}/cancel", response_model=TaskSummary)
async def cancel(
    task_id: str,
    user: User = Depends(require_permission("task:cancel")),
    session: AsyncSession = Depends(get_session),
    services: AppServices = Depends(get_services),
) -> TaskSummary:
    task = await _get_task(session, task_id)
    is_owner = task.created_by == user.id
    if not is_owner and not has_permission(services.settings, user.role, "task:approve"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only cancel your own tasks")
    if task.status in {s.value for s in TERMINAL_STATUSES}:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Task already {task.status}")
    await services.runner.cancel(task_id)
    await session.refresh(task)
    return _summary(task)


@router.get("/{task_id}/download")
async def download(
    task_id: str,
    _: User = Depends(require_permission("task:read")),
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    task = await _get_task(session, task_id)
    if not task.files:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This task has no files yet")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in sorted(task.files.items()):
            archive.writestr(path, content)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="devagent-{task_id[:8]}.zip"'},
    )
