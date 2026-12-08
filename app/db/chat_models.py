"""SQLAlchemy models for chat sessions and messages (MySQL business DB)."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Enum,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class ChatBase(DeclarativeBase):
    pass


class ChatSession(ChatBase):
    """One conversation thread with the assistant."""

    __tablename__ = "chat_sessions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True, default="anonymous")
    title: Mapped[str] = mapped_column(String(255), default="新会话")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ChatSession id={self.id} user={self.user_id!r} title={self.title!r}>"


class ChatMessage(ChatBase):
    """A single message in a conversation."""

    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    # user | assistant | system | tool
    role: Mapped[str] = mapped_column(Enum("user", "assistant", "system", "tool", name="chat_role"))
    content: Mapped[str] = mapped_column(Text)
    # intent, citations, cache_hit, latency_ms, ...
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_chat_messages_session_id_id", "session_id", "id"),)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ChatMessage id={self.id} session={self.session_id} role={self.role}>"
