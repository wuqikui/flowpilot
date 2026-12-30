# 会话保存归属和标题，消息保存角色、正文和附加信息。变更列时同步维护 MySQL 迁移。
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


class PersonalMemory(ChatBase):
    """用户明确要求保存的自述，来源会话删除后仍独立存在。"""

    __tablename__ = "personal_memories"
    __table_args__ = (
        Index("ix_memory_owner_id", "owner", "id"),
        Index("uq_memory_slot", "owner", "slot", unique=True),
    )
    # 旧版记录保留空值，不在迁移时批量删除或推断过期时间。
    revisions: Mapped[list | None] = mapped_column(JSON)
    slot: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(String(240))
    source_session_id: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
