"""Login and current-user endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from devagent.api.deps import get_current_user, get_session, get_settings_dep
from devagent.api.schemas import LoginRequest, TokenResponse, UserOut
from devagent.core.config import Settings
from devagent.core.security import create_access_token, hash_password, verify_password
from devagent.db.models import User

router = APIRouter(prefix="/auth", tags=["auth"])

# Compared against when the email is unknown, so response time does not reveal
# which accounts exist.
_DUMMY_HASH = hash_password("timing-attack-dummy-password")


def permissions_for(settings: Settings, role: str) -> list[str]:
    granted = settings.rbac.roles.get(role, [])
    if "*" in granted:
        return sorted(
            {p for perms in settings.rbac.roles.values() for p in perms if p != "*"}
            | {"user:manage"}
        )
    return sorted(granted)


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings_dep),
) -> TokenResponse:
    user = (
        await session.execute(select(User).where(func.lower(User.email) == body.email.lower()))
    ).scalar_one_or_none()
    valid = verify_password(body.password, user.hashed_password if user else _DUMMY_HASH)
    if user is None or not valid or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password"
        )
    token, expires_in = create_access_token(settings, user_id=user.id, role=user.role)
    return TokenResponse(
        access_token=token,
        expires_in=expires_in,
        user=UserOut.model_validate(user),
        permissions=permissions_for(settings, user.role),
    )


@router.get("/me", response_model=TokenResponse)
async def me(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings_dep),
) -> TokenResponse:
    token, expires_in = create_access_token(settings, user_id=user.id, role=user.role)
    return TokenResponse(
        access_token=token,
        expires_in=expires_in,
        user=UserOut.model_validate(user),
        permissions=permissions_for(settings, user.role),
    )
