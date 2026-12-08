"""SQLAlchemy models for the knowledge base (PostgreSQL + pgvector)."""

from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Computed,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class KBBase(DeclarativeBase):
    pass


class Document(KBBase):
    """An ingested source document (policy / manual / FAQ / table sheet)."""

    __tablename__ = "kb_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(512))
    doc_type: Mapped[str] = mapped_column(String(32), default="policy")  # policy|manual|faq|table
    source_name: Mapped[str] = mapped_column(String(512), default="")
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Document id={self.id} title={self.title!r} type={self.doc_type}>"


class Chunk(KBBase):
    """A retrievable chunk with dense vector and lexical (jieba) token column."""

    __tablename__ = "kb_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        Integer, index=True, nullable=False
    )  # FK added in migration for pgvector-image compatibility
    chunk_index: Mapped[int] = mapped_column(Integer, default=0)
    content: Mapped[str] = mapped_column(Text)
    # Exact lexeme list (jieba + bigrams); PG parser is bypassed on purpose.
    tokens: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    # DB-generated tsvector; Computed() keeps it out of INSERT/UPDATE statements.
    tsv: Mapped[object] = mapped_column(
        TSVECTOR,
        Computed("array_to_tsvector(tokens)", persisted=True),
        nullable=True,
    )
    embedding: Mapped[object] = mapped_column(Vector(1024), nullable=False)
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_kb_chunks_tsv", tsv, postgresql_using="gin"),
        Index(
            "ix_kb_chunks_embedding",
            embedding,
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Chunk id={self.id} doc={self.document_id} idx={self.chunk_index}>"
