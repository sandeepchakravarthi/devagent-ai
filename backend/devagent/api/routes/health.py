"""Liveness and readiness checks."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text

from devagent.api.deps import get_services
from devagent.services.container import AppServices

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


async def _ollama_ok(base_url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            return (await client.get(f"{base_url.rstrip('/')}/api/tags")).status_code == 200
    except httpx.HTTPError:
        return False


def _docker_ok(services: AppServices) -> bool:
    executor = services.tool_services.executor
    docker_fn = getattr(executor, "_docker", None)
    if docker_fn is None:
        return True  # non-Docker executor (tests)
    try:
        docker_fn().ping()
        return True
    except Exception:
        return False


@router.get("/health/ready")
async def ready(
    response: Response, services: AppServices = Depends(get_services)
) -> dict[str, Any]:
    checks: dict[str, Any] = {}
    try:
        async with services.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["database"] = True
    except Exception:
        checks["database"] = False
    checks["memory"] = await services.short_memory.ping()
    checks["docker"] = await asyncio.to_thread(_docker_ok, services)
    checks["github_configured"] = services.tool_services.github.is_configured()
    ollama_urls = {
        m.api_base
        for m in services.settings.llm.models.values()
        if m.provider == "ollama" and m.api_base
    }
    checks["ollama"] = {url: await _ollama_ok(url) for url in sorted(ollama_urls)}
    critical = checks["database"] and checks["memory"] and checks["docker"]
    if not critical:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if critical else "degraded", "checks": checks}
