"""将本轮输入、历史窗口与缓存范围绑定在同一个请求中。"""

import asyncio
from dataclasses import dataclass

from app.chat import session
from app.chat.rewriter import RewriteResult, get_query_rewriter
from app.core.config import get_settings
from app.memory.budget import TokenBudget
from app.memory.summarizer import roll_summary


@dataclass(frozen=True)
class TurnContext:
    user_id: str
    session_id: int
    rewrite: RewriteResult
    history_count: int
    history_chars: int
    summary: str
    input_tokens: int
    summary_tokens: int
    encoding: str


async def build_context(
    user_id: str,
    session_id: int,
    query: str,
    message_id: int,
    *,
    checked: tuple[TokenBudget, int] | None = None,
) -> TurnContext:
    # 当前改写器只消费用户消息，长篇回答不应挤掉最近的提问主题。
    history = await session.get_history(session_id, before_id=message_id, user_only=True)
    window = session.recent_window(history, strict=True)
    settings = get_settings()
    available = settings.context_tokens - settings.output_reserve_tokens
    budget, remaining = checked or await check_input(query)

    # 近期消息优先，最多为滚动摘要预留剩余空间的四分之一。
    reserve = min(settings.summary_tokens, remaining // 4)
    selected = []
    for message in reversed(window):
        text = budget.tail(message.content, remaining - reserve)
        if not text:
            break
        selected.append(session.HistoryMessage(message.role, text, message.message_id))
        remaining -= budget.count(text)
        if text != message.content:
            break
    selected.reverse()
    cutoff = selected[0].message_id if selected else message_id
    summary = ""
    if cutoff and reserve:
        saved = await roll_summary(session_id, cutoff, budget, settings.summary_tokens)
        summary = budget.tail(saved, min(remaining, settings.summary_tokens))

    # 仅把摘要中的用户提问作为低优先级主题，避免把旧回答里的内容当成用户指令。
    older = [
        session.HistoryMessage("user", line[2:])
        for line in summary.splitlines()
        if line.startswith("问：")
    ]
    subjects = [m for m in selected if m.content.strip() not in {"你好", "好的", "谢谢", "嗯"}]
    rewrite = await get_query_rewriter().rewrite(query, older + subjects)
    return TurnContext(
        user_id=user_id,
        session_id=session_id,
        rewrite=rewrite,
        history_count=len(selected),
        history_chars=sum(len(m.content) for m in selected),
        summary=summary,
        input_tokens=available - remaining + budget.count(summary),
        summary_tokens=budget.count(summary),
        encoding=budget.name,
    )


class ContextTooLong(ValueError):
    """当前请求本身超过可用空间，不能静默截掉金额或限定条件。"""


async def check_input(query: str) -> tuple[TokenBudget, int]:
    """校验本轮问题，超限时应在保存用户消息之前拒绝。"""
    settings = get_settings()
    budget = await asyncio.to_thread(TokenBudget, settings.token_encoding)
    available = settings.context_tokens - settings.output_reserve_tokens
    remaining = available - budget.count(query)
    if remaining < 0:
        raise ContextTooLong("当前问题超出输入预算，请缩短问题或调整配置")
    return budget, remaining
