from __future__ import annotations

import time

import fakeredis
import jwt
import pytest
from devagent.core.security import (
    create_access_token,
    decode_access_token,
    has_permission,
    hash_password,
    verify_password,
)
from devagent.db.session import create_engine, create_session_factory, create_tables
from devagent.memory.long_term import LessonStore, error_signature, keywords
from devagent.memory.short_term import InMemoryShortTermMemory, RedisShortTermMemory


@pytest.mark.parametrize("backend", ["memory", "redis"])
async def test_short_term_memory(backend):
    if backend == "redis":
        mem = RedisShortTermMemory(
            fakeredis.FakeAsyncRedis(decode_responses=True),
            prefix="t",
            ttl_seconds=60,
            max_messages=3,
        )
    else:
        mem = InMemoryShortTermMemory(max_messages=3)
    for i in range(5):
        await mem.append("task", "debugger", "assistant", f"attempt {i}")
    await mem.append("task", "developer", "assistant", "wrote files")
    history = await mem.history("task", "debugger", limit=10)
    assert [h["content"] for h in history] == ["attempt 2", "attempt 3", "attempt 4"]
    assert await mem.ping() is True
    await mem.clear("task")
    assert await mem.history("task", "debugger") == []
    assert await mem.history("task", "developer") == []


async def test_redis_memory_sets_ttl():
    client = fakeredis.FakeAsyncRedis(decode_responses=True)
    mem = RedisShortTermMemory(client, prefix="p", ttl_seconds=120, max_messages=5)
    await mem.append("t", "a", "user", "x")
    assert 0 < await client.ttl("p:task:t:agent:a") <= 120


async def test_lesson_store_recall_ranks_similar_failures(tmp_path, settings):
    engine = create_engine(settings, f"sqlite+aiosqlite:///{tmp_path / 'l.db'}")
    await create_tables(engine)
    store = LessonStore(create_session_factory(engine))
    await store.remember(
        "ModuleNotFoundError: No module named 'jose'",
        "Use PyJWT (import jwt) instead of python-jose",
    )
    await store.remember(
        "AssertionError: assert 401 == 200 in test_login",
        "Hash the password with bcrypt before comparing",
    )
    await store.remember("", "ignored")  # empty input is skipped

    lessons = await store.recall("ModuleNotFoundError: No module named 'jose.jwt'", 2)
    assert lessons[0].fix_summary.startswith("Use PyJWT")
    assert await store.recall("totally unrelated", 2) == []
    assert await store.recall("anything", 0) == []
    await engine.dispose()


def test_error_signature_normalises_values():
    a = error_signature("AssertionError: assert 3 == 5 in 'foo'")
    b = error_signature("AssertionError: assert 4 == 9 in 'bar'")
    assert a == b
    assert "assert" not in keywords("assert test the value")


def test_password_hashing():
    hashed = hash_password("s3cret-pass")
    assert hashed != "s3cret-pass"
    assert verify_password("s3cret-pass", hashed)
    assert not verify_password("wrong", hashed)
    assert not verify_password("x" * 100, hashed)
    assert not verify_password("x", "not-a-hash")
    with pytest.raises(ValueError):
        hash_password("x" * 100)


def test_jwt_roundtrip_and_tampering(settings, monkeypatch):
    token, expires = create_access_token(settings, user_id=7, role="reviewer")
    payload = decode_access_token(settings, token)
    assert payload["sub"] == "7" and payload["role"] == "reviewer"
    assert expires == settings.auth.access_token_expire_minutes * 60
    forged = jwt.encode(
        {"sub": "1", "exp": time.time() + 60, "iat": time.time(), "iss": settings.app.name},
        "wrong-secret-wrong-secret-wrong-secret",
        algorithm="HS256",
    )
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(settings, forged)
    unsigned = jwt.encode({"sub": "1"}, None, algorithm="none")
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(settings, unsigned)


def test_short_jwt_secret_rejected(settings, monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "short")
    with pytest.raises(ValueError, match="32"):
        create_access_token(settings, user_id=1, role="admin")


def test_permissions(settings):
    assert has_permission(settings, "admin", "anything")
    assert has_permission(settings, "reviewer", "task:approve")
    assert not has_permission(settings, "developer", "task:approve")
    assert not has_permission(settings, "viewer", "task:create")
    assert not has_permission(settings, "unknown-role", "task:read")
