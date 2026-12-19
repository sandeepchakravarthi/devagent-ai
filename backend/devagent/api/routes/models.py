"""Lists the configured LLMs so the UI can offer local/cloud choices."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from devagent.api.deps import get_settings_dep, require_permission
from devagent.api.schemas import ModelInfo, ModelsResponse
from devagent.core.config import Settings, get_secret
from devagent.core.security import has_permission
from devagent.db.models import User

router = APIRouter(prefix="/models", tags=["models"])


@router.get("", response_model=ModelsResponse)
async def list_models(
    user: User = Depends(require_permission("task:read")),
    settings: Settings = Depends(get_settings_dep),
) -> ModelsResponse:
    models = [
        ModelInfo(
            key=key,
            provider=m.provider,
            model=m.model,
            display_name=m.display_name or f"{m.provider}/{m.model}",
            local=m.local,
            # Cloud models are only usable when their API key is set.
            available=m.local
            or m.api_key_env is None
            or get_secret(m.api_key_env, required=False) is not None,
        )
        for key, m in settings.llm.models.items()
    ]
    agents: dict[str, dict[str, Any]] = {
        name: {
            "model": cfg.model or settings.llm.default_model,
            "fallback_models": cfg.fallback_models,
        }
        for name, cfg in settings.llm.agents.items()
    }
    return ModelsResponse(
        default_model=settings.llm.default_model,
        allow_user_override=settings.llm.allow_user_override,
        can_override=settings.llm.allow_user_override
        and has_permission(settings, user.role, "model:override"),
        models=models,
        agents=agents,
    )
