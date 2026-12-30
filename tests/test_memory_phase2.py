"""第二阶段使用独立临时库验证摘要增量、预算和无副作用拒绝。"""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.chat import service, session
from app.core.config import get_settings
from app.db.chat_models import ChatBase, ChatMessage, ChatSession
from app.memory import context_builder, summarizer
from app.memory.budget import TokenBudget


async def test_summary_cursor_and_recall(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(summarizer, "get_session_factory", lambda: factory)
    monkeypatch.setattr(session, "get_session_factory", lambda: factory)
    monkeypatch.setattr(get_settings(), "history_max_messages", 1)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(ChatBase.metadata.create_all)
        async with factory.begin() as db:
            db.add(ChatSession(id=1, user_id="demo", meta={"keep": True}))
            for i, (role, content) in enumerate(
                [
                    ("user", "年假规定"),
                    ("assistant", "请参考手册"),
                    ("user", "谢谢"),
                    ("user", "它适用于谁"),
                ],
                1,
            ):
                db.add(ChatMessage(id=i, session_id=1, role=role, content=content))
        ctx = await context_builder.build_context("demo", 1, "它适用于谁", 4)
        assert ctx.rewrite.resolved_subject == "年假规定"
        assert "请参考手册" in ctx.summary and "谢谢" not in ctx.summary
        budget = TokenBudget("bytes")
        for _ in range(2):
            result = await summarizer.roll_summary(1, 4, budget, 512)
            assert result.count("年假规定") == 1 and result.count("谢谢") == 1
        assert await summarizer.roll_summary(1, 2, budget, 512) == ""
        async with factory() as db:
            meta = (await db.get(ChatSession, 1)).meta
            assert meta["keep"] and meta["summary_v1"]["through"] == 3
    finally:
        await engine.dispose()


async def test_over_budget_does_not_save(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "context_tokens", 128)
    monkeypatch.setattr(settings, "output_reserve_tokens", 100)
    save = AsyncMock()
    monkeypatch.setattr(session, "append_message", save)
    with pytest.raises(context_builder.ContextTooLong):
        await service.handle_message(1, "采购" * 50)
    save.assert_not_awaited()


async def test_summary_failure_and_bounds(monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError

    settings = get_settings()
    monkeypatch.setattr(settings, "context_tokens", 128)
    monkeypatch.setattr(settings, "output_reserve_tokens", 32)
    monkeypatch.setattr(
        session,
        "get_history",
        AsyncMock(return_value=[session.HistoryMessage("user", "采购" * 200, 2)]),
    )

    def unavailable():
        raise SQLAlchemyError("offline")

    monkeypatch.setattr(summarizer, "get_session_factory", unavailable)
    ctx = await context_builder.build_context("a", 1, "问题", 3)
    assert not ctx.summary and 0 < ctx.input_tokens <= 96
    assert TokenBudget("bytes").tail("甲乙丙", 5) == "丙"
