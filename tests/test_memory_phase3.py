"""校验个人记忆的授权边界、分类和跨会话行为。"""

import pytest
from fastapi import HTTPException, Request
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.routes.chat import _owner
from app.db.chat_models import PersonalMemory
from app.memory import personal


def owner(token=None, user="console"):
    headers = [] if token is None else [(b"x-flowpilot-memory", token)]
    return _owner(Request({"type": "http", "headers": headers}), user)


def test_credentials():
    assert owner() == "console"
    private = owner(b"a" * 64)
    assert private == owner(b"a" * 64, "other")
    with pytest.raises(HTTPException):
        owner(user=private)
    with pytest.raises(HTTPException):
        owner(b"invalid")


async def test_personal_memory(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(PersonalMemory.__table__.create)
    factory = async_sessionmaker(engine)
    monkeypatch.setattr(personal, "get_session_factory", lambda: factory)
    a, b = owner(b"a" * 64), owner(b"b" * 64)
    try:
        assert "开启" in await personal.respond("console", 1, "记住：测试")
        assert "未保存" in await personal.respond(a, 1, "记住：密码是abc")
        assert await personal.respond(a, 1, "我喜欢咖啡") is None
        for kind, text in [
            ("偏好", "我偏好简洁回答"),
            ("事实", "我负责设备采购"),
            ("经历", "上周完成了设备验收"),
        ]:
            assert kind in await personal.respond(a, 1, "记住：" + text)
            assert text in await personal.respond(a, 2, "回忆：" + kind)
        assert "会话 1" in await personal.respond(a, 2, "回忆：设备采购流程")
        assert "没有匹配" in await personal.respond(b, 2, "查看记忆")
        assert await personal.prefers_brief(a)
        assert not await personal.prefers_brief(b)
        await personal.respond(a, 2, "记住：我希望详细回答")
        assert not await personal.prefers_brief(a)
    finally:
        await engine.dispose()


def test_owner_cannot_be_replayed(client, monkeypatch):
    from unittest.mock import AsyncMock

    from app.api.routes import chat

    create = AsyncMock(return_value={"session_id": 7})
    monkeypatch.setattr(chat.chat_session, "create_session", create)
    headers = {"X-FlowPilot-Memory": "a" * 64}
    path = "/api/v1/chat/sessions"
    assert client.post(path, json={}, headers=headers).is_success
    private = create.await_args.kwargs["user_id"]
    assert private == owner(b"a" * 64)
    for url in (path, path + "/7/history"):
        assert client.get(url, params={"user_id": private}).status_code == 403
    assert client.delete(path + "/7", params={"user_id": private}).status_code == 403
    body = {"session_id": 7, "user_id": private, "query": "查看记忆"}
    assert client.post("/api/v1/chat/messages", json=body).status_code == 403
