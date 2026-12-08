"""Hybrid retrieval: dense vector + lexical FTS fused with Reciprocal Rank Fusion.

Refusal policy: when the best normalized relevance stays below
``settings.refusal_threshold`` the caller should answer "cannot answer" instead
of hallucinating — one of the JD's explicit requirements (召回不准/幻觉管控).
"""

from dataclasses import dataclass, field

from sqlalchemy import text as sql_text

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.postgres import get_session_factory
from app.rag.embeddings import get_embedder
from app.rag.tokenization import query_lexemes, tokenize_query

logger = get_logger(__name__)

VECTOR_SQL = sql_text(
    """
    SELECT id, document_id, chunk_index, content, meta,
           1 - (embedding <=> :qvec) AS score
    FROM kb_chunks
    ORDER BY embedding <=> :qvec
    LIMIT :k
    """
)

FTS_SQL = sql_text(
    """
    SELECT id, document_id, chunk_index, content, meta, tokens,
           ts_rank(tsv, to_tsquery('simple', :qtsquery)) AS score
    FROM kb_chunks
    WHERE tsv @@ to_tsquery('simple', :qtsquery)
    ORDER BY score DESC
    LIMIT :k
    """
)


@dataclass
class RetrievedChunk:
    chunk_id: int
    document_id: int
    chunk_index: int
    content: str
    meta: dict
    score: float  # normalized relevance in [0, 1] after fusion
    vector_rank: int | None = None
    fts_rank: int | None = None
    fts_tokens: set[str] = field(default_factory=set)  # indexed lexemes (FTS hits only)


@dataclass
class RetrievalResult:
    query: str
    chunks: list[RetrievedChunk] = field(default_factory=list)
    refused: bool = False
    refusal_reason: str | None = None


def _rrf_fuse(
    vector_hits: list[RetrievedChunk],
    fts_hits: list[RetrievedChunk],
    k: int,
) -> list[RetrievedChunk]:
    """Fuse two ranked lists with RRF; returns chunks ordered by fused rank.

    Normalized relevance = rrf_score / (rrf_score + 1.0) so it lives in [0, 1)
    and stays comparable to a fixed refusal threshold.
    """
    by_id: dict[int, RetrievedChunk] = {}
    # FTS hits first: they carry fts_tokens, which vector-only hits lack.
    for hit in fts_hits:
        by_id.setdefault(hit.chunk_id, hit)
    for hit in vector_hits:
        by_id.setdefault(hit.chunk_id, hit)

    fused: dict[int, float] = {}
    for rank, hit in enumerate(vector_hits):
        fused[hit.chunk_id] = fused.get(hit.chunk_id, 0.0) + 1.0 / (k + rank + 1)
    for rank, hit in enumerate(fts_hits):
        fused[hit.chunk_id] = fused.get(hit.chunk_id, 0.0) + 1.0 / (k + rank + 1)

    def _rank_in(hits: list[RetrievedChunk], cid: int) -> int | None:
        for i, hit in enumerate(hits):
            if hit.chunk_id == cid:
                return i + 1
        return None

    results: list[RetrievedChunk] = []
    for cid in sorted(fused, key=lambda c: fused[c], reverse=True):
        base = by_id[cid]
        score = fused[cid]
        results.append(
            RetrievedChunk(
                chunk_id=base.chunk_id,
                document_id=base.document_id,
                chunk_index=base.chunk_index,
                content=base.content,
                meta=base.meta,
                score=score / (score + 1.0),
                vector_rank=_rank_in(vector_hits, cid),
                fts_rank=_rank_in(fts_hits, cid),
                fts_tokens=base.fts_tokens,
            )
        )
    return results


async def _search_vector(query_vector: list[float], k: int) -> list[RetrievedChunk]:
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(VECTOR_SQL, {"qvec": str(query_vector), "k": k})
        ).mappings().all()
    return [
        RetrievedChunk(
            chunk_id=row["id"],
            document_id=row["document_id"],
            chunk_index=row["chunk_index"],
            content=row["content"],
            meta=dict(row["meta"] or {}),
            score=float(row["score"]),
        )
        for row in rows
    ]


async def _search_fts(query: str, k: int) -> list[RetrievedChunk]:
    tsquery = tokenize_query(query)
    if not tsquery:
        return []
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(FTS_SQL, {"qtsquery": tsquery, "k": k})
        ).mappings().all()
    return [
        RetrievedChunk(
            chunk_id=row["id"],
            document_id=row["document_id"],
            chunk_index=row["chunk_index"],
            content=row["content"],
            meta=dict(row["meta"] or {}),
            score=float(row["score"]),
            fts_tokens=set(row["tokens"] or []),
        )
        for row in rows
    ]


def _lexical_coverage(fused: list[RetrievedChunk], query: str) -> tuple[float, set[str]]:
    """Char-weighted coverage of the query's salient lexemes across FTS-hit chunks.

    Denominator: total length of query lexemes (jieba words + bigrams).
    Numerator: length of the matched lexemes found in any hit chunk's tokens.
    Returns (coverage, matched_lexemes).
    """
    lexemes = query_lexemes(query)
    if not lexemes:
        return 0.0, set()
    query_tokens = set(lexemes)
    chunk_tokens: set[str] = set()
    for chunk in fused:
        if chunk.fts_rank is not None:
            chunk_tokens |= chunk.fts_tokens
    matched = query_tokens & chunk_tokens
    total = sum(len(lex) for lex in lexemes)
    matched_len = sum(len(lex) for lex in matched)
    return matched_len / total, matched


async def retrieve(query: str, *, top_k: int | None = None) -> RetrievalResult:
    """Run hybrid retrieval for one query. Never raises on empty index."""
    settings = get_settings()
    k = top_k or settings.final_top_k

    embedder = get_embedder()
    query_vector = await embedder.embed_query(query)

    vector_hits = await _search_vector(query_vector, settings.vector_top_k)
    fts_hits = await _search_fts(query, settings.fts_top_k)
    fused = _rrf_fuse(vector_hits, fts_hits, settings.rrf_k)

    if not fused:
        reason = "知识库为空或无任何候选"
        from app.observability.metrics import RAG_REFUSALS

        RAG_REFUSALS.inc()
        logger.info("retrieval_refused", query=query, reason=reason)
        return RetrievalResult(query=query, chunks=[], refused=True, refusal_reason=reason)

    # Layered refusal gate. RRF-normalized scores are tiny by construction
    # (~0.03 max), so the decision uses interpretable evidence signals:
    #   - lexical coverage >= min_lexical_coverage          -> answerable
    #   - vector-only with cosine >= vector_refusal_threshold -> answerable
    #   - otherwise                                          -> refuse
    # Coverage (not raw match count or cosine) is the discriminator: it accepts
    # a short focused query whose one salient term fully matched (年假有多少天)
    # while rejecting a long out-of-domain query that collides on a single
    # incidental word (…安全性证明 vs 医院证明).
    coverage, matched = _lexical_coverage(fused, query)
    best_cosine = vector_hits[0].score if vector_hits else 0.0

    answerable = coverage >= settings.min_lexical_coverage or (
        not matched and best_cosine >= settings.vector_refusal_threshold
    )
    if not answerable:
        reason = (
            f"查询与知识库内容无关（词法覆盖率 {coverage:.2f}，"
            f"命中 {sorted(matched) or '无'}，最佳向量相似度 {best_cosine:.3f}，证据不足拒绝回答）"
        )
        from app.observability.metrics import RAG_REFUSALS

        RAG_REFUSALS.inc()
        logger.info("retrieval_refused", query=query, reason=reason)
        return RetrievalResult(query=query, chunks=[], refused=True, refusal_reason=reason)

    return RetrievalResult(query=query, chunks=fused[:k])
