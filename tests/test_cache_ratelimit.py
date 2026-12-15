"""Integration tests for semantic cache and rate limiter (Redis required)."""

import socket

import pytest

pytestmark = pytest.mark.integration


def _redis_up() -> bool:
    try:
        with socket.create_connection(("localhost", 6379), timeout=1):
            return True
    except OSError:
        return False


@pytest.fixture(scope="module", autouse=True)
def require_redis():
    if not _redis_up():
        pytest.skip("redis not running (start with: docker compose up -d)")


async def _clean_cache() -> None:
    from app.db.redis import get_redis

    await get_redis().delete("flowpilot:scache")


async def test_exact_query_hits_cache():
    from app.cache.semantic import SemanticCache

    await _clean_cache()
    cache = SemanticCache()
    await cache.put("年假有多少天", {"answer": "10 天", "citations": ["[1] 考勤制度"]})
    hit = await cache.get("年假有多少天")
    assert hit is not None
    assert hit["answer"] == "10 天"
    assert hit["cache_score"] == pytest.approx(1.0)


async def test_paraphrase_hits_cache_with_lower_threshold():
    from app.cache.semantic import SemanticCache

    await _clean_cache()
    cache = SemanticCache(threshold=0.5)
    await cache.put("年假有多少天", {"answer": "10 天", "citations": []})
    hit = await cache.get("带薪年假有多少天")
    assert hit is not None, "paraphrase should hit at threshold 0.5"


async def test_unrelated_query_misses():
    from app.cache.semantic import SemanticCache

    await _clean_cache()
    cache = SemanticCache()
    await cache.put("年假有多少天", {"answer": "10 天", "citations": []})
    hit = await cache.get("区块链共识机制的安全性证明")
    assert hit is None


async def test_invalidate_all():
    from app.cache.semantic import SemanticCache

    await _clean_cache()
    cache = SemanticCache()
    await cache.put("q1", {"a": 1})
    removed = await cache.invalidate_all()
    assert removed >= 1
    assert await cache.get("q1") is None


async def test_rate_limit_raises_after_quota(monkeypatch):
    from app.cache import ratelimit
    from app.cache.ratelimit import RateLimitExceeded
    from app.core.config import get_settings
    from app.db.redis import get_redis

    monkeypatch.setenv("FLOWPILOT_RATE_LIMIT_PER_MINUTE", "3")
    monkeypatch.setenv("FLOWPILOT_RATE_LIMIT_ENABLED", "true")
    get_settings.cache_clear()
    try:
        assert get_settings().rate_limit_per_minute == 3
        client = f"test-client-{id(object())}"
        for _ in range(3):
            await ratelimit.check_rate_limit(client)
        n = await get_redis().zcard(f"flowpilot:rl:{client}")
        print("ZCARD_AFTER_3:", n)
        assert n == 3, f"expected 3 members, got {n}"
        with pytest.raises(RateLimitExceeded):
            await ratelimit.check_rate_limit(client)
    finally:
        get_settings.cache_clear()


async def test_inflight_answer_cannot_repopulate_after_invalidation():
    from app.cache.semantic import SemanticCache

    await _clean_cache()
    request = SemanticCache()
    assert await request.get("question") is None
    await SemanticCache().invalidate_all()
    await request.put("question", {"answer": "stale"})
    assert await SemanticCache().get("question") is None
