"""Knowledge base API: ingest / list / search with citations."""

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.rag import service
from app.rag.retriever import RetrievedChunk

router = APIRouter(prefix="/kb", tags=["knowledge-base"])


class SearchResponse(BaseModel):
    query: str
    refused: bool
    refusal_reason: str | None = None
    chunks: list[RetrievedChunk] = Field(default_factory=list)


@router.get("/stats")
async def stats() -> dict:
    return await service.kb_stats()


@router.get("/documents")
async def documents() -> list[dict]:
    return await service.list_documents()


@router.post("/documents/text")
async def ingest_text(
    title: str = Form(...),
    doc_type: str = Form("policy"),
    content: str = Form(...),
    filename: str = Form("inline.md"),
) -> dict:
    try:
        result = await service.ingest_document(
            title=title, doc_type=doc_type, filename=filename, data=content.encode("utf-8")
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "document_id": result.document_id,
        "chunk_count": result.chunk_count,
        "warnings": result.warnings,
    }


@router.post("/documents/file")
async def ingest_file(
    file: UploadFile,
    title: str | None = Form(None),
    doc_type: str = Form("policy"),
) -> dict:
    max_bytes = 10 * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail="file exceeds 10 MiB")
    try:
        result = await service.ingest_document(
            title=title or file.filename or "untitled",
            doc_type=doc_type,
            filename=file.filename or "untitled.txt",
            data=data,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "document_id": result.document_id,
        "chunk_count": result.chunk_count,
        "warnings": result.warnings,
    }


@router.delete("/documents/{document_id}")
async def delete_document(document_id: int) -> dict:
    deleted = await service.delete_document(document_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"document {document_id} not found")
    return {"deleted": document_id}


@router.get("/search", response_model=SearchResponse)
async def search(query: str, top_k: int | None = None) -> SearchResponse:
    if top_k is not None and not 1 <= top_k <= 100:
        raise HTTPException(status_code=422, detail="top_k must be between 1 and 100")
    if not query.strip():
        raise HTTPException(status_code=422, detail="query must not be empty")
    result = await service.search(query, top_k=top_k)
    return SearchResponse(
        query=result.query,
        refused=result.refused,
        refusal_reason=result.refusal_reason,
        chunks=result.chunks,
    )
