"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from devagent import __version__
from devagent.api.routes import auth, health, metrics, models, tasks, users
from devagent.core.config import Settings, get_secret, get_settings
from devagent.core.exceptions import (
    ConfigError,
    DevAgentError,
    GitHubError,
    ModelNotAllowedError,
    SandboxError,
    UnsafePathError,
)
from devagent.core.logging import configure_logging
from devagent.core.security import hash_password
from devagent.core.telemetry import setup_telemetry
from devagent.db.models import User
from devagent.db.session import session_scope
from devagent.services.container import AppServices, build_services

logger = logging.getLogger(__name__)


async def bootstrap_admin(services: AppServices) -> None:
    """Create the first admin from env vars when the user table is empty."""
    auth = services.settings.auth
    async with session_scope(services.session_factory) as session:
        if (await session.execute(select(func.count(User.id)))).scalar_one() > 0:
            return
        email = get_secret(auth.bootstrap_admin_email_env, required=False)
        password = get_secret(auth.bootstrap_admin_password_env, required=False)
        if not email or not password:
            logger.warning(
                "No users exist. Set %s and %s to create the first admin, or run "
                "`devagent-admin create-user`.",
                auth.bootstrap_admin_email_env,
                auth.bootstrap_admin_password_env,
            )
            return
        if len(password) < auth.min_password_length:
            raise ConfigError(
                f"{auth.bootstrap_admin_password_env} must be at least "
                f"{auth.min_password_length} characters"
            )
        session.add(
            User(email=email.lower(), hashed_password=hash_password(password), role="admin")
        )
        logger.info("Created bootstrap admin user %s", email)


def create_app(settings: Settings | None = None, services: AppServices | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned = services is None
        app.state.services = services or await build_services(settings)
        await bootstrap_admin(app.state.services)
        await app.state.services.runner.recover()
        logger.info(
            "%s %s started (%s config: %s)",
            settings.app.name,
            __version__,
            settings.app.environment,
            settings.source_file,
        )
        try:
            yield
        finally:
            if owned:
                await app.state.services.close()

    app = FastAPI(
        title=settings.app.name,
        version=__version__,
        description="Autonomous multi-agent software engineering platform.",
        lifespan=lifespan,
        docs_url="/docs" if settings.app.debug else None,
        redoc_url=None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.app.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["Authorization", "Content-Type"],
    )

    status_for: list[tuple[type[DevAgentError], int]] = [
        (ModelNotAllowedError, status.HTTP_403_FORBIDDEN),
        (UnsafePathError, status.HTTP_400_BAD_REQUEST),
        (GitHubError, status.HTTP_502_BAD_GATEWAY),
        (SandboxError, status.HTTP_503_SERVICE_UNAVAILABLE),
        (ConfigError, status.HTTP_500_INTERNAL_SERVER_ERROR),
    ]

    @app.exception_handler(DevAgentError)
    async def handle_domain_error(_: Request, exc: DevAgentError) -> JSONResponse:
        code = next((c for t, c in status_for if isinstance(exc, t)), status.HTTP_400_BAD_REQUEST)
        return JSONResponse(status_code=code, content={"detail": str(exc)})

    prefix = settings.app.api_prefix
    app.include_router(health.router)
    for router in (auth.router, users.router, models.router, tasks.router, metrics.router):
        app.include_router(router, prefix=prefix)

    setup_telemetry(settings, app)
    return app


def run() -> None:
    """Console entrypoint: ``devagent-api``."""
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "devagent.main:create_app",
        factory=True,
        host=settings.app.host,
        port=settings.app.port,
        log_level=settings.app.log_level.lower(),
    )


if __name__ == "__main__":
    run()
