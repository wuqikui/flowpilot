"""模拟兼容接口，不调用外部模型。"""

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.memory import personal as m


@pytest.mark.parametrize(
    "action", ["update", "merge", "confirm", "ignore", "invalid", "foreign", "add"]
)
async def test_decisions(monkeypatch, action):

    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(m.PersonalMemory.__table__.create)
    factory = async_sessionmaker(engine)
    monkeypatch.setattr(m, "get_session_factory", lambda: factory)
    cfg = m.get_settings()
    monkeypatch.setattr(cfg, "memory_url", "")
    owner = "mem_a"
    await m.respond(owner, 1, "记住：我在北京工作")
    monkeypatch.setattr(cfg, "memory_url", "https://example.invalid/chat/completions")
    monkeypatch.setattr(cfg, "memory_model", "mock")

    async def post(self, url, headers, json):
        import json as codec

        data = codec.loads(json["messages"][1]["content"])
        assert data["records"] == {"1": "我在北京工作"}
        decision = {
            "action": "update" if action == "foreign" else action,
            "target": None if action == "add" else 999 if action == "foreign" else 1,
            "candidate": data["text"],
            "kind": "semantic",
        }
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": codec.dumps(decision)}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    try:
        reply = await m.respond(owner, 2, "记住：我在上海工作")
        if action in ("invalid", "foreign", "add"):
            assert len(await m.manage(owner)) == 2
            assert ("本地规则" in reply) == (action != "add")
            return
        assert len(await m.manage(owner)) == 1
        if action == "ignore":
            assert "重复" in reply
            return
        command = reply.splitlines()[-1]
        assert "不存在" in await m.respond("mem_b", 3, command)
        assert "已更新" in await m.respond(owner, 3, command)
        (row,) = await m.manage(owner)
        assert "上海" in row["content"]
        assert ("北京" in row["content"]) == (action == "merge")
        assert "北京" in row["revisions"][0]["content"]
    finally:
        await engine.dispose()
