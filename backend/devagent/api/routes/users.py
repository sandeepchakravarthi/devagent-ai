"""User administration (admin only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from devagent.api.deps import get_session, get_settings_dep, require_permission
from devagent.api.schemas import UserCreate, UserOut, UserUpdate
from devagent.core.config import Settings
from devagent.core.security import hash_password
from devagent.db.models import User

router = APIRouter(prefix="/users", tags=["users"])
admin_only = require_permission("user:manage")


def _check_role(settings: Settings, role: str) -> None:
    if role not in settings.rbac.roles:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unknown role '{role}'. Valid: {sorted(settings.rbac.roles)}",
        )


@router.get("", response_model=list[UserOut])
async def list_users(
    _: User = Depends(admin_only), session: AsyncSession = Depends(get_session)
) -> list[User]:
    return list((await session.execute(select(User).order_by(User.id))).scalars())


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: UserCreate,
    _: User = Depends(admin_only),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings_dep),
) -> User:
    _check_role(settings, body.role)
    if len(body.password) < settings.auth.min_password_length:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Password must be at least {settings.auth.min_password_length} characters",
        )
    exists = await session.execute(
        select(User.id).where(func.lower(User.email) == body.email.lower())
    )
    if exists.first():
        raise HTTPException(status.HTTP_409_CONFLICT, "A user with this email already exists")
    user = User(
        email=body.email.lower(), hashed_password=hash_password(body.password), role=body.role
    )
    session.add(user)
    await session.flush()
    return user


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: int,
    body: UserUpdate,
    current: User = Depends(admin_only),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings_dep),
) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if user.id == current.id and (body.is_active is False or (body.role and body.role != "admin")):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot demote or disable yourself")
    if body.role is not None:
        _check_role(settings, body.role)
        user.role = body.role
    if body.is_active is not None:
        user.is_active = body.is_active
    await session.flush()
    return user
