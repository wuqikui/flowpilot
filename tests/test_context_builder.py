"""离线验证短期上下文边界及缓存隔离。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from app.cache import semantic
from app.chat import session
from app.chat.session import HistoryMessage
from app.core.config import get_settings
from app.memory.context_builder import build_context


async def test_context_excludes_current_and_limits_chars(monkeypatch):
    monkeypatch.setattr(get_settings(), "history_window_chars", 4)
    history = AsyncMock(return_value=[HistoryMessage("user", "旧主题年假规定")])
    monkeypatch.setattr(session, "get_history", history)
    ctx = await build_context("a", 12, "它需要什么条件", 42)
    history.assert_awaited_once_with(12, before_id=42, user_only=True)
    assert ctx.history_chars == 4 and ctx.history_count == 1
    assert "年假" in ctx.rewrite.rewritten and "旧主题" not in ctx.rewrite.rewritten


async def test_bounded_query(monkeypatch):
    monkeypatch.setattr(get_settings(), "history_max_messages", 2)
    db = AsyncMock()
    result = MagicMock()
    result.all.return_value = [
        SimpleNamespace(role="user", content="新问题", id=6),
        SimpleNamespace(role="user", content="旧问题", id=5),
    ]
    db.execute.return_value = result
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = db
    monkeypatch.setattr(session, "get_session_factory", lambda: factory)
    rows = await session.get_history(1, before_id=7, user_only=True)
    sql = str(db.execute.await_args.args[0].compile(compile_kwargs={"literal_binds": True}))
    assert "LIMIT 2" in sql and "id DESC" in sql and "id < 7" in sql
    assert "payload" not in sql and "role = 'user'" in sql
    assert [row.content for row in rows] == ["旧问题", "新问题"]


def test_window_cannot_expand_server_limits(monkeypatch):
    monkeypatch.setattr(get_settings(), "history_window_chars", 6)
    monkeypatch.setattr(get_settings(), "history_max_messages", 2)
    rows = [HistoryMessage("user", word) for word in ("甲", "乙", "丙")]
    assert session.recent_window(rows, max_chars=999) == rows[-2:]
    assert session.recent_window(rows, max_chars=1) == rows[-1:]
    assert not session.recent_window([])


async def test_cache_scope_and_version(monkeypatch):
    # 用真实的序列化和相似度逻辑，模拟 Redis 的哈希读写与版本递增。
    store = {}
    redis = AsyncMock()
    redis.get.return_value = "0"
    redis.hlen.return_value = 1
    redis.hgetall.side_effect = lambda name: store.get(name, {})
    redis.hget.side_effect = lambda name, key: store[name][key]

    async def save(script, n, name, version_key, version, key, record, ttl):
        store[name] = {key: record}
        return 1

    redis.eval.side_effect = save
    monkeypatch.setattr(semantic, "get_redis", lambda: redis)
    cache = semantic.get_semantic_cache
    a = cache(user_id="a", session_id=1)
    await a.put("年假", {"answer": "个人答案"})
    assert (await cache(user_id="a", session_id=1).get("年假"))["answer"] == "个人答案"
    assert await cache(user_id="a", session_id=2).get("年假") is None
    assert await cache(user_id="b", session_id=1).get("年假") is None
    redis.get.return_value = "1"
    assert await a.get("年假") is None
