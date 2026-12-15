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
    ]


async def session_exists(session_id: int, user_id: str) -> bool:
    async with get_session_factory()() as session:
        stmt = select(ChatSession.id).where(
            ChatSession.id == session_id, ChatSession.user_id == user_id
        )
        return await session.scalar(stmt) is not None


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


async def get_history(session_id: int) -> list[HistoryMessage]:
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.scalars(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.id)
            )
        ).all()
    return [HistoryMessage(role=r.role, content=r.content) for r in rows]


def build_history_window(
    history: list[HistoryMessage], *, max_chars: int | None = None
) -> list[dict]:
    """Most-recent window of the conversation within a char budget.

    Walks backwards, keeping whole messages; always keeps at least one message
    even if it alone exceeds the budget.
    """
    settings = get_settings()
    budget = max_chars if max_chars is not None else settings.history_window_chars
    kept: list[HistoryMessage] = []
    used = 0
    for message in reversed(history):
        cost = len(message.content)
        if kept and used + cost > budget:
            break
        kept.append(message)
        used += cost
    kept.reverse()
    return [m.as_dict() for m in kept]


def parse_payload(raw: str | dict | None) -> dict:
    if isinstance(raw, dict):
        return raw
    if raw:
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return {}
