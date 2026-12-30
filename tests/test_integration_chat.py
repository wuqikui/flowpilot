# 在隔离会话中测试上下文、引用和缓存，初始化阶段会清空测试聊天表。
"""Chat pipeline integration tests (MySQL + Redis + PG required).

Covers the full no-LLM loop: session -> rewrite -> intent -> cache -> retrieval
-> extractive answer with citations. All async tests share the session loop.
"""

import socket

import pytest

pytestmark = pytest.mark.integration


def _deps_up() -> bool:
    try:
        for port in (3306, 5432, 6379):
            with socket.create_connection(("localhost", port), timeout=1):
                pass
        return True
    except OSError:
        return False


@pytest.fixture(scope="module", autouse=True)
async def chat_env():
    if not _deps_up():
        pytest.skip("backends not running (start with: docker compose up -d)")

    from sqlalchemy import text as sql_text

    import app.chat.session  # noqa: F401 - ensure models imported
    from app.cache.semantic import SemanticCache
    from app.core.config import get_settings
    from app.db.mysql import close_engine, get_engine, reset_engine

    # Discard any Settings cached while a previous module had overridden env.
    get_settings.cache_clear()
    # Deterministically drop engines possibly bound to other loops.
    reset_engine()
    from app.db import redis as redis_db

    redis_db.reset_redis()

    async def _clean() -> None:
        engine = get_engine()
        async with engine.begin() as conn:
            # MySQL forbids TRUNCATE on FK-referenced tables; disable checks
            # for the test cleanup only.
            await conn.execute(sql_text("SET FOREIGN_KEY_CHECKS = 0"))
            await conn.execute(sql_text("TRUNCATE TABLE chat_messages"))
            await conn.execute(sql_text("TRUNCATE TABLE chat_sessions"))
            await conn.execute(sql_text("SET FOREIGN_KEY_CHECKS = 1"))
        await SemanticCache().invalidate_all()

    await _clean()
    from app.rag.service import ingest_document
    from tests.test_integration_rag import POLICY_PROCUREMENT

    await ingest_document(
        title="采购管理制度", doc_type="policy", filename="procurement.md",
        data=POLICY_PROCUREMENT.encode(),
    )
    yield
    await close_engine()


async def test_full_kb_qa_loop(chat_env):
    import app.chat.service as svc
    import app.chat.session as session_svc

    chat = await session_svc.create_session(user_id="tester")
    sid = chat["session_id"]

    result = await svc.handle_message(sid, "采购金额超过5万元需要谁审批")
    assert not result["refused"], result
    assert "[1]" in result["answer"], "extractive answer must carry citations"
    assert result["intent"]["intent"] == "kb_qa"

    # 同一会话仍能复用答案，另一个会话即便属于相同用户也必须重新检索。
    repeat = await svc.handle_message(sid, "采购金额超过5万元需要谁审批")
    assert repeat["cache_hit"] is True
    chat2 = await session_svc.create_session(user_id="tester")
    result2 = await svc.handle_message(chat2["session_id"], "采购金额超过5万元需要谁审批")
    assert result2["cache_hit"] is False


async def test_pronoun_uses_history(chat_env):
    import app.chat.service as svc
    import app.chat.session as session_svc

    chat = await session_svc.create_session(user_id="tester")
    sid = chat["session_id"]
    await svc.handle_message(sid, "公司的年假规定是什么")
    result = await svc.handle_message(sid, "它需要入职满多久")
    assert result["rewrite"]["changed"], "pronoun should be resolved via history"
    assert "它" not in result["rewrite"]["rewritten"]


async def test_chitchat_gets_greeting(chat_env):
    import app.chat.service as svc
    import app.chat.session as session_svc

    chat = await session_svc.create_session(user_id="tester")
    result = await svc.handle_message(chat["session_id"], "你好")
    assert "FlowPilot" in result["answer"]
    assert result["intent"]["intent"] == "chitchat"


async def test_process_action_gets_not_ready_notice(chat_env):
    import app.chat.service as svc
    import app.chat.session as session_svc

    chat = await session_svc.create_session(user_id="tester")
    result = await svc.handle_message(chat["session_id"], "帮我提交一个服务器采购申请")
    assert "流程操作" in result["answer"]
    assert result["intent"]["intent"] == "process_action"


async def test_history_window_endpoint(chat_env):
    import app.chat.service as svc
    import app.chat.session as session_svc
    from app.chat.session import build_history_window, get_history

    chat = await session_svc.create_session(user_id="tester")
    sid = chat["session_id"]
    await svc.handle_message(sid, "年假有多少天")
    history = await get_history(sid)
    assert [m.role for m in history] == ["user", "assistant"]
    window = build_history_window(history, max_chars=200)
    assert window[-1]["role"] == "assistant"


async def test_missing_session_returns_error(chat_env):
    import app.chat.service as svc

    with pytest.raises(ValueError, match="not found"):
        await svc.handle_message(999999, "你好")
