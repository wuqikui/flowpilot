"""Unit tests for RRF fusion and refusal logic (no database)."""

from app.rag.retriever import RetrievedChunk, _rrf_fuse


def _hit(cid: int, score: float) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=cid, document_id=1, chunk_index=cid, content=f"c{cid}", meta={}, score=score
    )


def test_rrf_prefers_chunks_hit_by_both_lists():
    fused = _rrf_fuse([_hit(1, 0.9), _hit(2, 0.8)], [_hit(2, 0.7), _hit(3, 0.6)], k=60)
    assert fused[0].chunk_id == 2  # ranked by both retrievers
    assert fused[0].vector_rank == 2
    assert fused[0].fts_rank == 1


def test_rrf_scores_within_unit_range():
    fused = _rrf_fuse([_hit(1, 0.9)], [_hit(1, 0.9)], k=60)
    assert 0.0 < fused[0].score < 1.0


def test_rrf_handles_empty_fts_side():
    fused = _rrf_fuse([_hit(1, 0.9), _hit(2, 0.5)], [], k=60)
    assert [c.chunk_id for c in fused] == [1, 2]
