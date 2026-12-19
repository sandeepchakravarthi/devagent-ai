"""Admin command line: ``devagent-admin <command>``.

Commands:
  check         validate the config and test connections (DB, Redis, Docker, LLMs)
  create-user   create a user (password is prompted, never passed as an argument)
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys

import httpx
from sqlalchemy import func, select, text

from devagent.core.config import get_secret, get_settings
from devagent.core.exceptions import DevAgentError
from devagent.core.security import hash_password
from devagent.db.models import User
from devagent.db.session import create_engine, create_session_factory, create_tables, session_scope


def _ok(label: str, good: bool, detail: str = "", *, optional: bool = False) -> bool:
    mark = "OK  " if good else ("SKIP" if optional else "FAIL")
    print(f"[{mark}] {label}{': ' + detail if detail else ''}")
    return good or optional


async def check() -> int:
    settings = get_settings()
    _ok("config", True, str(settings.source_file))
    healthy = True
    try:
        engine = create_engine(settings)
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        await engine.dispose()
        _ok("database", True)
    except Exception as exc:
        healthy = _ok("database", False, str(exc)) and healthy
    if settings.memory.short_term_backend == "redis":
        try:
            from redis import asyncio as aioredis

            redis_client = aioredis.from_url(get_secret(settings.redis.url_env) or "")
            await redis_client.ping()
            await redis_client.aclose()
            _ok("redis", True)
        except Exception as exc:
            healthy = _ok("redis", False, str(exc)) and healthy
    try:
        from devagent.tools.code_executor import DockerSandboxExecutor

        DockerSandboxExecutor(settings).ensure_image()
        _ok("docker sandbox", True, settings.sandbox.image)
    except Exception as exc:
        healthy = _ok("docker sandbox", False, str(exc)) and healthy
    used = {settings.llm.default_model}
    for agent_cfg in settings.llm.agents.values():
        used.update(m for m in [agent_cfg.model, *agent_cfg.fallback_models] if m)
    for key, model in settings.llm.models.items():
        optional = key not in used  # models no agent uses by default may be absent
        label = f"model {key}" + ("" if optional else " (in use)")
        if model.provider == "ollama":
            try:
                async with httpx.AsyncClient(timeout=3) as http:
                    tags = (await http.get(f"{model.api_base}/api/tags")).json()
                names = {m.get("name") for m in tags.get("models", [])}
                pulled = model.model in names or f"{model.model}:latest" in names
                detail = "pulled" if pulled else f"run `ollama pull {model.model}`"
                healthy = _ok(label, pulled, detail, optional=optional) and healthy
            except Exception:
                healthy = (
                    _ok(
                        label, False, f"Ollama not reachable at {model.api_base}", optional=optional
                    )
                    and healthy
                )
        elif model.api_key_env:
            has_key = get_secret(model.api_key_env, required=False) is not None
            detail = "key set" if has_key else f"{model.api_key_env} not set"
            healthy = _ok(label, has_key, detail, optional=optional) and healthy
    gh = get_secret(settings.github.token_env, required=False)
    _ok(
        "github",
        bool(gh),
        f"{settings.github.owner}/{settings.github.repo}"
        if gh
        else f"{settings.github.token_env} not set (PRs will be skipped)",
        optional=True,
    )
    return 0 if healthy else 1


async def create_user(email: str, role: str) -> int:
    settings = get_settings()
    if role not in settings.rbac.roles:
        print(f"Unknown role '{role}'. Valid roles: {', '.join(settings.rbac.roles)}")
        return 2
    password = getpass.getpass("Password: ")
    if len(password) < settings.auth.min_password_length:
        print(f"Password must be at least {settings.auth.min_password_length} characters")
        return 2
    if password != getpass.getpass("Repeat password: "):
        print("Passwords do not match")
        return 2
    engine = create_engine(settings)
    await create_tables(engine)
    factory = create_session_factory(engine)
    async with session_scope(factory) as session:
        exists = await session.execute(
            select(func.count(User.id)).where(func.lower(User.email) == email.lower())
        )
        if exists.scalar_one():
            print(f"User {email} already exists")
            await engine.dispose()
            return 1
        session.add(User(email=email.lower(), hashed_password=hash_password(password), role=role))
    await engine.dispose()
    print(f"Created {role} user {email}")
    return 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="devagent-admin")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="validate config and connections")
    create = sub.add_parser("create-user", help="create a user")
    create.add_argument("--email", required=True)
    create.add_argument("--role", default="developer")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            code = asyncio.run(check())
        else:
            code = asyncio.run(create_user(args.email, args.role))
    except DevAgentError as exc:
        print(f"Error: {exc}")
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    main()
