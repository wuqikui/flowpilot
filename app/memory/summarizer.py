"""增量提取移出窗口的问答片段，游标与摘要随会话事务一起提交。"""

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.logging import get_logger
from app.db.chat_models import ChatMessage, ChatSession
from app.db.mysql import get_session_factory
from app.memory.budget import TokenBudget

logger = get_logger(__name__)


def compress(previous: str, rows, budget: TokenBudget, limit: int) -> str:
    # 每条只摘录开头，优先保留最新完整片段。不把模型回答视为用户指令。
    lines = previous.splitlines()
    for row in rows:
        if row.role not in {"user", "assistant"}:
            continue
        text = " ".join(row.content.split())[: 80 if row.role == "user" else 48]
        if text:
            lines.append(("问：" if row.role == "user" else "答：") + text)
    kept = []
    for line in reversed(lines):
        if budget.count("\n".join([line, *kept])) > limit:
            break
        kept.insert(0, line)
    return "\n".join(kept)


async def roll_summary(session_id: int, cutoff: int, budget: TokenBudget, limit: int) -> str:
    """仅处理窗口之前的新消息，每轮最多追赶 64 条，避免一次加载整个旧会话。"""
    try:
        async with get_session_factory()() as db, db.begin():
            chat = await db.get(ChatSession, session_id, with_for_update=True)
            if chat is None:
                return ""
            meta = chat.meta or {}
            saved = meta.get("summary_v1", {})
            cursor = int(saved.get("through", 0))
            if cursor >= cutoff:
                # 较晚的请求已推进游标，不能让较早的请求看到未来的消息。
                return ""
            rows = (
                await db.execute(
                    select(ChatMessage.id, ChatMessage.role, ChatMessage.content)
                    .where(
                        ChatMessage.session_id == session_id,
                        ChatMessage.id > cursor,
                        ChatMessage.id < cutoff,
                    )
                    .order_by(ChatMessage.id)
                    .limit(64)
                )
            ).all()
            summary = compress(saved.get("text", ""), rows, budget, limit)
            if rows:
                chat.meta = {**meta, "summary_v1": {"through": rows[-1].id, "text": summary}}
            return summary
    except (SQLAlchemyError, TypeError, ValueError, AttributeError):
        logger.warning("summary_unavailable", session_id=session_id)
        return ""
