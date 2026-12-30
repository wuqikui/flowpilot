# 会话和消息分表保存。历史按时间正序返回，构造上下文时从最新消息向前累加字符预算。
"""Conversation session management (MySQL-backed).

History windowing: ``build_history_window`` keeps the most recent turns within
a char budget (proxy for token budget) so prompt assembly later (R3b) stays
bounded regardless of conversation length.
"""

import json
from dataclasses import dataclass

from sqlalchemy import delete as sql_delete
from sqlalchemy import desc, select

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.chat_models import ChatMessage, ChatSession
from app.db.mysql import get_session_factory

logger = get_logger(__name__)

VALID_ROLES = {"user", "assistant", "system", "tool"}


@dataclass
class HistoryMessage:
    role: str
    content: str
    message_id: int | None = None

    def as_dict(self) -> dict:
        return {"role": self.role, "content": self.content}


async def create_session(user_id: str = "anonymous", title: str | None = None) -> dict:
    factory = get_session_factory()
    async with factory() as session:
        chat = ChatSession(user_id=user_id, title=title or "新会话")
        session.add(chat)
        await session.commit()
        return {"session_id": chat.id, "title": chat.title, "user_id": chat.user_id}


async def list_sessions(user_id: str | None = None) -> list[dict]:
    factory = get_session_factory()
    async with factory() as session:
        stmt = select(ChatSession).order_by(desc(ChatSession.updated_at))
        if user_id is not None:
            stmt = stmt.where(ChatSession.user_id == user_id)
        rows = (await session.scalars(stmt)).all()
    return [
        {
            "session_id": r.id,
            "user_id": r.user_id,
            "title": r.title,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }
        for r in rows
        if user_id is None or r.user_id == user_id
    ]


async def session_exists(session_id: int, user_id: str) -> bool:
    async with get_session_factory()() as session:
        stmt = select(ChatSession.user_id).where(
            ChatSession.id == session_id, ChatSession.user_id == user_id
        )
        return await session.scalar(stmt) == user_id


async def delete_session(session_id: int) -> bool:
    factory = get_session_factory()
    async with factory() as session:
        result = await session.execute(sql_delete(ChatSession).where(ChatSession.id == session_id))
        await session.commit()
        return result.rowcount > 0


async def append_message(
    session_id: int, role: str, content: str, payload: dict | None = None
) -> int:
    """Append one message; auto-titles the session from its first user message."""
    if role not in VALID_ROLES:
        raise ValueError(f"invalid role {role!r}")
    factory = get_session_factory()
    async with factory() as session:
        chat = await session.get(ChatSession, session_id)
        if chat is None:
            raise ValueError(f"session {session_id} not found")

        message = ChatMessage(
            session_id=session_id, role=role, content=content, payload=payload or {}
        )
        session.add(message)

        if role == "user" and chat.title == "新会话":
            chat.title = content[:50]
        await session.commit()
        logger.debug("message_appended", session_id=session_id, role=role)
        return message.id


async def append_media_turn(session_id: int, label: str, answer: str) -> None:
    """同一事务写入附件问题与回答，避免第二条写入失败后留下半轮对话。"""
    async with get_session_factory()() as session, session.begin():
        chat = await session.get(ChatSession, session_id, with_for_update=True)
        if chat is None:
            raise ValueError("会话已删除")
        if chat.title == "新会话":
            chat.title = label[:50]
        session.add_all(
            [
                ChatMessage(session_id=session_id, role="user", content=label, payload={}),
                ChatMessage(session_id=session_id, role="assistant", content=answer, payload={}),
            ]
        )


async def get_history(
    session_id: int, *, before_id: int | None = None, user_only: bool = False
) -> list[HistoryMessage]:
    """只取最近的角色与正文，按消息编号划定当前轮的排他上界。"""
    stmt = select(ChatMessage.id, ChatMessage.role, ChatMessage.content).where(
        ChatMessage.session_id == session_id
    )
    if before_id is not None:
        stmt = stmt.where(ChatMessage.id < before_id)
    if user_only:
        stmt = stmt.where(ChatMessage.role == "user")
    stmt = stmt.order_by(ChatMessage.id.desc()).limit(get_settings().history_max_messages)
    async with get_session_factory()() as session:
        rows = (await session.execute(stmt)).all()
    return [HistoryMessage(r.role, r.content, r.id) for r in reversed(rows)]


def recent_window(
    history: list[HistoryMessage], *, max_chars: int | None = None, strict: bool = False
) -> list[HistoryMessage]:
    """连续保留最近完整消息。展示可保留超长末条，推理只取其末尾以遵守硬上限。"""
    settings = get_settings()
    budget = settings.history_window_chars
    if max_chars is not None:
        budget = min(budget, max_chars)
    if budget <= 0:
        return []
    kept: list[HistoryMessage] = []
    for message in reversed(history[-settings.history_max_messages :]):
        if len(message.content) > budget:
            if not kept:
                if strict:
                    return [
                        HistoryMessage(message.role, message.content[-budget:], message.message_id)
                    ]
                return [message]
            break
        kept.append(message)
        budget -= len(message.content)
    return kept[::-1]


def build_history_window(
    history: list[HistoryMessage], *, max_chars: int | None = None
) -> list[dict]:
    return [m.as_dict() for m in recent_window(history, max_chars=max_chars)]


def parse_payload(raw: str | dict | None) -> dict:
    if isinstance(raw, dict):
        return raw
    if raw:
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return {}
