# 使用正文摘要去重。提交文档变更后清理缓存，返回答案前补充标题和分块编号。
"""Knowledge base service: ingest orchestration and citation building."""

import asyncio
import hashlib
from dataclasses import dataclass

from redis.exceptions import RedisError
from sqlalchemy import delete as sql_delete
from sqlalchemy import func, select

from app.cache.semantic import get_semantic_cache
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.kb_models import Chunk as ChunkModel
from app.db.kb_models import Document as DocumentModel
from app.db.postgres import get_engine, get_session_factory
from app.rag.chunking import chunk_document
from app.rag.embeddings import get_embedder
from app.rag.parsing import parse_bytes
from app.rag.retriever import RetrievalResult, retrieve
from app.rag.tokenization import tokenize_for_search

logger = get_logger(__name__)

VALID_DOC_TYPES = {"policy", "manual", "faq", "table"}


@dataclass
class IngestResult:
    document_id: int
    chunk_count: int
    warnings: list[str]


async def _invalidate_answers() -> None:
    try:
        await get_semantic_cache().invalidate_all()
    except RedisError:
        logger.exception("cache_invalidation_failed")


async def ingest_document(
    *,
    title: str,
    doc_type: str,
    filename: str,
    data: bytes,
    meta: dict | None = None,
) -> IngestResult:
    """Parse -> chunk -> embed -> persist. Re-ingesting identical content is a no-op."""
    if doc_type not in VALID_DOC_TYPES:
        raise ValueError(
            f"invalid doc_type {doc_type!r}, expected one of {sorted(VALID_DOC_TYPES)}"
        )

    settings = get_settings()
    parsed = await asyncio.to_thread(parse_bytes, filename, data)
    chunks = chunk_document(parsed.text, doc_type)
    if not chunks:
        raise ValueError("document produced no chunks (empty content?)")

    content_hash = hashlib.sha256(parsed.text.encode("utf-8")).hexdigest()
    factory = get_session_factory()

    async with factory() as session:
        existing = (
            await session.execute(
                select(DocumentModel).where(DocumentModel.content_hash == content_hash)
            )
        ).scalar_one_or_none()
        if existing is not None:
            logger.info("ingest_skipped_duplicate", document_id=existing.id, title=title)
            return IngestResult(
                document_id=existing.id,
                chunk_count=existing.chunk_count,
                warnings=["duplicate content, skipped"],
            )

        embedder = get_embedder()
        if embedder.dim != settings.embedding_dim:
            raise ValueError(
                f"embedder dim {embedder.dim} != configured embedding_dim {settings.embedding_dim}"
            )
        vectors = await embedder.embed_documents([c.content for c in chunks])

        document = DocumentModel(
            title=title,
            doc_type=doc_type,
            source_name=filename,
            content_hash=content_hash,
            chunk_count=len(chunks),
            meta={**(meta or {}), "format": parsed.format, "parse_warnings": parsed.warnings},
        )
        session.add(document)
        await session.flush()

        for chunk, vector in zip(chunks, vectors, strict=True):
            session.add(
                ChunkModel(
                    document_id=document.id,
                    chunk_index=chunk.index,
                    content=chunk.content,
                    tokens=tokenize_for_search(chunk.content),
                    embedding=vector,
                    meta=chunk.meta,
                )
            )
        await session.commit()
        await _invalidate_answers()
        logger.info("ingest_done", document_id=document.id, chunks=len(chunks))
        return IngestResult(
            document_id=document.id, chunk_count=len(chunks), warnings=parsed.warnings
        )


async def delete_document(document_id: int) -> bool:
    factory = get_session_factory()
    async with factory() as session:
        result = await session.execute(
            sql_delete(DocumentModel).where(DocumentModel.id == document_id)
        )
        await session.commit()
        if result.rowcount:
            await _invalidate_answers()
        return result.rowcount > 0


async def list_documents() -> list[dict]:
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(
                select(
                    DocumentModel.id,
                    DocumentModel.title,
                    DocumentModel.doc_type,
                    DocumentModel.source_name,
                    DocumentModel.chunk_count,
                    DocumentModel.created_at,
                ).order_by(DocumentModel.id)
            )
        ).all()
    return [
        {
            "id": r.id,
            "title": r.title,
            "doc_type": r.doc_type,
            "source_name": r.source_name,
            "chunk_count": r.chunk_count,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


async def search(query: str, *, top_k: int | None = None) -> RetrievalResult:
    """Retrieval + citation decoration. Refusal short-circuits before generation."""
    from app.observability import get_tracer

    span = get_tracer().span("retrieval")
    span.set_input({"query": query})
    result = await retrieve(query, top_k=top_k)
    if result.refused:
        span.set_output({"refused": True, "reason": result.refusal_reason})
        span.end()
        return result

    factory = get_session_factory()
    async with factory() as session:
        titles = {
            row.id: row.title
            for row in (
                await session.execute(
                    select(DocumentModel.id, DocumentModel.title).where(
                        DocumentModel.id.in_({c.document_id for c in result.chunks})
                    )
                )
            ).all()
        }
    for position, chunk in enumerate(result.chunks, start=1):
        doc_title = titles.get(chunk.document_id, "未知文档")
        chunk.meta["citation"] = f"[{position}] {doc_title}#chunk{chunk.chunk_index}"
    span.set_output({"chunks": len(result.chunks), "top_score": result.chunks[0].score})
    span.end()
    return result


async def kb_stats() -> dict:
    factory = get_session_factory()
    async with factory() as session:
        doc_count = (
            await session.execute(select(func.count()).select_from(DocumentModel))
        ).scalar_one()
        chunk_count = (
            await session.execute(select(func.count()).select_from(ChunkModel))
        ).scalar_one()
    return {"documents": doc_count, "chunks": chunk_count}


async def truncate_all() -> None:
    """Admin/test helper: wipe the whole knowledge base."""
    from sqlalchemy import text as sql_text

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(
            sql_text("TRUNCATE kb_chunks, kb_documents RESTART IDENTITY CASCADE")
        )
    await _invalidate_answers()
    logger.warning("kb_truncated")


async def noop() -> None:
    """Empty coroutine for loop-warming helpers in tests."""
    return None
