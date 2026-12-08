"""Sliding-window rate limiter on Redis (ZSET based, per client key)."""

import time
import uuid

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.redis import get_redis

logger = get_logger(__name__)


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: float) -> None:
        self.retry_after = retry_after
        super().__init__(f"rate limit exceeded, retry after {retry_after:.1f}s")


async def check_rate_limit(client_key: str) -> None:
    """Raise RateLimitExceeded if the client exceeded its window quota."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return

    now = time.time()
    window = 60.0
    key = f"flowpilot:rl:{client_key}"
    # Member must be unique even when consecutive calls land in the same clock
    # tick (Windows timer granularity) — otherwise ZADD overwrites and the
    # window silently under-counts.
    member = f"{time.time_ns()}-{uuid.uuid4().hex}"

    client = get_redis()
    async with client.pipeline(transaction=True) as pipe:
        pipe.zremrangebyscore(key, 0, now - window)
        pipe.zadd(key, {member: now})
        pipe.zcard(key)
        pipe.expire(key, int(window) + 1)
        results = await pipe.execute()

    count = results[2]
    if count > settings.rate_limit_per_minute:
        oldest = await client.zrange(key, 0, 0, withscores=True)
        retry_after = window - (now - oldest[0][1]) if oldest else window
        logger.warning("rate_limited", client=client_key, count=count)
        raise RateLimitExceeded(max(retry_after, 0.1))
