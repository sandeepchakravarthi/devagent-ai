"""Short-term (per task) agent memory.

Keeps a bounded, expiring history of what each agent did on a task, so the
Debugging agent knows which fixes it already tried. Redis in normal use;
an in-process store for tests and single-process setups.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from typing import Any, Protocol

from devagent.core.config import Settings, get_secret


class ShortTermMemory(Protocol):
    async def append(self, task_id: str, agent: str, role: str, content: str) -> None: ...

    async def history(self, task_id: str, agent: str, limit: int = 10) -> list[dict[str, Any]]: ...

    async def clear(self, task_id: str) -> None: ...

    async def ping(self) -> bool: ...


class InMemoryShortTermMemory:
    def __init__(self, max_messages: int = 20) -> None:
        self._data: dict[str, deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=max_messages)
        )

    async def append(self, task_id: str, agent: str, role: str, content: str) -> None:
        self._data[f"{task_id}:{agent}"].append(
            {"role": role, "content": content, "ts": time.time()}
        )

    async def history(self, task_id: str, agent: str, limit: int = 10) -> list[dict[str, Any]]:
        return list(self._data.get(f"{task_id}:{agent}", deque()))[-limit:]

    async def clear(self, task_id: str) -> None:
        for key in [k for k in self._data if k.startswith(f"{task_id}:")]:
            del self._data[key]

    async def ping(self) -> bool:
        return True


class RedisShortTermMemory:
    def __init__(self, client: Any, *, prefix: str, ttl_seconds: int, max_messages: int) -> None:
        self._redis = client
        self._prefix = prefix
        self._ttl = ttl_seconds
        self._max = max_messages

    def _key(self, task_id: str, agent: str) -> str:
        return f"{self._prefix}:task:{task_id}:agent:{agent}"

    async def append(self, task_id: str, agent: str, role: str, content: str) -> None:
        key = self._key(task_id, agent)
        entry = json.dumps({"role": role, "content": content, "ts": time.time()})
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.rpush(key, entry)
            pipe.ltrim(key, -self._max, -1)
            pipe.expire(key, self._ttl)
            await pipe.execute()

    async def history(self, task_id: str, agent: str, limit: int = 10) -> list[dict[str, Any]]:
        raw = await self._redis.lrange(self._key(task_id, agent), -limit, -1)
        return [json.loads(item) for item in raw]

    async def clear(self, task_id: str) -> None:
        keys = [key async for key in self._redis.scan_iter(f"{self._prefix}:task:{task_id}:*")]
        if keys:
            await self._redis.delete(*keys)

    async def ping(self) -> bool:
        try:
            return bool(await self._redis.ping())
        except Exception:
            return False


def create_short_term_memory(settings: Settings) -> ShortTermMemory:
    if settings.memory.short_term_backend == "memory":
        return InMemoryShortTermMemory(settings.redis.max_messages_per_agent)
    from redis import asyncio as aioredis

    url = get_secret(settings.redis.url_env)
    assert url is not None
    client = aioredis.from_url(url, decode_responses=True)
    return RedisShortTermMemory(
        client,
        prefix=settings.redis.key_prefix,
        ttl_seconds=settings.redis.short_term_ttl_seconds,
        max_messages=settings.redis.max_messages_per_agent,
    )
