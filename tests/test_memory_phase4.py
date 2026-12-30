"""离线评估召回、冲突、过期边界及按归属删除。"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.chat_models import PersonalMemory
from app.memory import personal as memory


@pytest.fixture
async def store(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(PersonalMemory.__table__.create)
    factory = async_sessionmaker(engine)
    monkeypatch.setattr(memory, "get_session_factory", lambda: factory)
    try:
        yield "mem_a"
    finally:
        await engine.dispose()


async def test_replace_and_forget(store):
    await memory.respond(store, 1, "记住：我偏好简洁回答")
    assert "已存在" in await memory.respond(store, 2, "记住：我偏好简洁回答")
    assert await memory.prefers_brief(store)
    assert "已更新" in await memory.respond(store, 3, "记住：我希望详细回答")
    assert not await memory.prefers_brief(store)
    (row,) = await memory.manage(store)
    assert row["source"] == 3
    assert not await memory.forget("mem_b", row["id"])
    assert await memory.forget(store, row["id"])
    assert not await memory.manage(store)


async def test_expiry(store, monkeypatch):
    now = datetime(2026, 1, 1)
    monkeypatch.setattr(memory, "utc_now", lambda: now)
    await memory.respond(store, 1, "记住：上周完成了设备验收")
    await memory.respond(store, 2, "记住：我负责采购")
    now += timedelta(days=90, seconds=-1)
    assert len(await memory.manage(store)) == 2
    now += timedelta(seconds=1)
    assert "验收" not in await memory.respond(store, 3, "查看记忆")
    (row,) = await memory.manage(store)
    assert row["content"] == "我负责采购"


async def test_recall_and_pages(store):
    for index in range(21):
        await memory.respond(store, 1, f"记住：采购编号{index}号")
    rows = await memory.manage(store)
    assert len(rows) == 20
    assert len(await memory.manage(store, rows[-1]["id"])) == 1
    answer = await memory.respond(store, 2, "回忆：编号3号")
    assert "采购编号3号" in answer.splitlines()[1]
    assert "没有匹配" in await memory.respond(store, 2, "回忆：咖啡豆")


def test_no_anonymous_management(client):
    path = "/api/v1/chat/memories"
    assert client.get(path).status_code == 403
    assert client.delete(path + "/1").status_code == 403


async def test_legacy_records(store):
    # 0006 旧数据没有冲突键；仅合并本次明确更新的篇幅偏好。
    async with memory.get_session_factory()() as db, db.begin():
        for text in ("我喜欢简洁回答", "我希望详细回答", "我喜欢茶"):
            db.add(PersonalMemory(owner=store, kind="profile", content=text, source_session_id=1))
    assert len(await memory.manage(store)) == 3
    await memory.respond(store, 2, "记住：我偏好简洁回答")
    assert {r["content"] for r in await memory.manage(store)} == {"我喜欢茶", "我偏好简洁回答"}
    assert await memory.prefers_brief(store)
