"""Password hashing, JWT access tokens and role-based permissions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt

from devagent.core.config import Settings, get_secret

_BCRYPT_MAX_BYTES = 72


def hash_password(password: str) -> str:
    data = password.encode("utf-8")
    if len(data) > _BCRYPT_MAX_BYTES:
        raise ValueError("Password is too long (max 72 bytes)")
    return bcrypt.hashpw(data, bcrypt.gensalt(rounds=12)).decode("ascii")


def verify_password(password: str, hashed: str) -> bool:
    data = password.encode("utf-8")
    if len(data) > _BCRYPT_MAX_BYTES:
        return False
    try:
        return bcrypt.checkpw(data, hashed.encode("ascii"))
    except ValueError:
        return False


def _jwt_secret(settings: Settings) -> str:
    secret = get_secret(settings.auth.jwt_secret_env)
    assert secret is not None
    if len(secret) < 32:
        raise ValueError(f"{settings.auth.jwt_secret_env} must be at least 32 characters")
    return secret


def create_access_token(settings: Settings, *, user_id: int, role: str) -> tuple[str, int]:
    expires_in = settings.auth.access_token_expire_minutes * 60
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
        "iss": settings.app.name,
    }
    token = jwt.encode(payload, _jwt_secret(settings), algorithm=settings.auth.jwt_algorithm)
    return token, expires_in


def decode_access_token(settings: Settings, token: str) -> dict[str, Any]:
    """Validate signature, expiry and issuer. Raises ``jwt.InvalidTokenError``."""
    return jwt.decode(
        token,
        _jwt_secret(settings),
        algorithms=[settings.auth.jwt_algorithm],
        issuer=settings.app.name,
        options={"require": ["exp", "iat", "sub"]},
    )


def has_permission(settings: Settings, role: str, permission: str) -> bool:
    granted = settings.rbac.roles.get(role, [])
    return "*" in granted or permission in granted
