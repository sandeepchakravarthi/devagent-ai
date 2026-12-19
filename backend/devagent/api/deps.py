"""FastAPI dependencies: services, DB sessions, authentication and RBAC."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from devagent.core.config import Settings
from devagent.core.security import decode_access_token, has_permission
from devagent.db.models import User
from devagent.services.container import AppServices

_bearer = HTTPBearer(auto_error=False)


def get_services(request: Request) -> AppServices:
    services: AppServices = request.app.state.services
    return services


def get_settings_dep(services: AppServices = Depends(get_services)) -> Settings:
    return services.settings


async def get_session(services: AppServices = Depends(get_services)) -> AsyncIterator[AsyncSession]:
    async with services.session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings_dep),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized
    try:
        payload = decode_access_token(settings, credentials.credentials)
        user_id = int(payload["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise unauthorized from None
    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise unauthorized
    return user


def require_permission(permission: str) -> Callable[..., Coroutine[Any, Any, User]]:
    async def checker(
        user: User = Depends(get_current_user),
        settings: Settings = Depends(get_settings_dep),
    ) -> User:
        if not has_permission(settings, user.role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Your role '{user.role}' lacks the '{permission}' permission",
            )
        return user

    return checker
