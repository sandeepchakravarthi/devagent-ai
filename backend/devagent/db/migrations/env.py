"""Alembic environment (async), configured from DevAgent settings."""

from __future__ import annotations

import asyncio

from alembic import context
from devagent.core.config import get_settings
from devagent.db.models import Base
from devagent.db.session import create_engine
from sqlalchemy.engine import Connection

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    from devagent.core.config import get_secret

    settings = get_settings()
    context.configure(
        url=get_secret(settings.database.url_env),
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_engine(get_settings())
    async with engine.connect() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
