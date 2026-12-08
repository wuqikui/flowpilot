"""Redis client management (cache / rate limit / Celery broker later)."""

import redis.asyncio as aioredis

from app.core.config import get_settings

_client: aioredis.Redis | None = None


def get_redis() -> aioredis.Redis:
    """Return the global Redis client, creating it on first use."""
    global _client
    if _client is None:
        settings = get_settings()
        _client = aioredis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=3,
            health_check_interval=30,
        )
    return _client


async def close_redis() -> None:
    """Close the Redis client; resets to force re-creation next time."""
    global _client
    if _client is not None:
        await _client.aclose()
    _client = None


def reset_redis() -> None:
    """Drop the client reference WITHOUT network IO (loop-bound connections
    from a dead event loop cannot be closed gracefully — just discard them)."""
    global _client
    _client = None
