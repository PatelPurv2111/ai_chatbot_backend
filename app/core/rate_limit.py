"""Per-user rate limits.

Counters live in Redis so every worker shares them; that is the only way a limit
actually holds once the service runs more than one process. If Redis is
unreachable the limiter falls back to an in-process counter and logs it: a
degraded limit is better than refusing requests the user is entitled to make.

Limits are counted per identity, not per IP, because every protected endpoint is
authenticated and several users share an office IP. Unauthenticated requests are
counted against their client address instead.

The window is a fixed bucket (``floor(now / window)``), which is cheap and needs
no stored timestamps. A caller can send up to two windows' worth across a bucket
boundary; for abuse protection at these sizes that is an acceptable trade.
"""

import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

import structlog
from fastapi import HTTPException, Request, status
from redis import asyncio as redis
from redis.exceptions import RedisError

logger = structlog.get_logger()


@dataclass(frozen=True, slots=True)
class Limit:
    """``requests`` allowed per ``window_seconds``."""

    requests: int
    window_seconds: int

    @property
    def description(self) -> str:
        if self.window_seconds % 3600 == 0:
            return f"{self.requests} per {self.window_seconds // 3600} h"
        if self.window_seconds % 60 == 0:
            return f"{self.requests} per {self.window_seconds // 60} min"
        return f"{self.requests} per {self.window_seconds} s"


class MemoryCounter:
    """Fallback counter. Per-process, so limits are looser with several workers."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = defaultdict(int)
        self._bucket = 0

    def incr(self, key: str, bucket: int) -> int:
        if bucket != self._bucket:
            # Only the current window matters; drop the previous one wholesale.
            self._counts.clear()
            self._bucket = bucket
        self._counts[key] += 1
        return self._counts[key]


# After a failure, stay on the in-process counter this long before trying Redis
# again, so a Redis outage does not add a connection attempt to every request.
RETRY_AFTER_FAILURE_SECONDS = 10.0


class RateLimiter:
    def __init__(
        self,
        redis_url: str,
        enabled: bool,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._redis_url = redis_url
        self._enabled = enabled
        # Injectable so tests can pin the window; a window that rolls over mid-test
        # is correct behaviour but makes assertions flaky.
        self._clock = clock
        self._client: redis.Redis | None = None
        self._memory = MemoryCounter()
        self._warned = False
        self._retry_at = 0.0

    async def _count(self, key: str, bucket: int, window: int) -> int:
        """Requests made in this window, including this one."""
        if self._client is None and time.monotonic() < self._retry_at:
            return self._memory.incr(key, bucket)
        try:
            if self._client is None:
                self._client = redis.from_url(
                    self._redis_url, socket_connect_timeout=1, socket_timeout=1
                )
            full_key = f"ratelimit:{key}:{bucket}"
            async with self._client.pipeline(transaction=False) as pipe:
                pipe.incr(full_key)
                # Expire slightly after the window so the key cannot outlive it.
                pipe.expire(full_key, window + 10)
                used, _ = await pipe.execute()
            self._warned = False
            self._retry_at = 0.0
            return int(used)
        except (RedisError, OSError) as exc:
            if not self._warned:
                logger.warning("rate_limit_store_unavailable", error=str(exc))
                self._warned = True
            self._client = None
            self._retry_at = time.monotonic() + RETRY_AFTER_FAILURE_SECONDS
            return self._memory.incr(key, bucket)

    async def check(self, name: str, identity: str, limit: Limit) -> None:
        """Raise 429 when ``identity`` has used up ``limit`` for ``name``."""
        if not self._enabled:
            return
        now = int(self._clock())
        bucket = now // limit.window_seconds
        used = await self._count(f"{name}:{identity}", bucket, limit.window_seconds)
        if used > limit.requests:
            retry_after = limit.window_seconds - (now % limit.window_seconds)
            logger.info("rate_limit_exceeded", limit=name, identity=identity, used=used)
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                f"Too many requests. You may make {limit.description}. "
                f"Try again in {retry_after} s.",
                headers={"Retry-After": str(retry_after)},
            )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


def client_address(request: Request) -> str:
    """The caller's address, trusting no proxy header we have not configured."""
    return request.client.host if request.client else "unknown"
