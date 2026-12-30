# 会话编号与用户标识共同校验归属。文字问答和附件处理共享限流，分开处理缓存。
"""Chat API: sessions and the message pipeline."""

from typing import Literal

from fastapi import APIRouter, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.cache.ratelimit import RateLimitExceeded, check_rate_limit
from app.chat import media
from app.chat import service as chat_service
from app.chat import session as chat_session
from app.chat.documents import render_docx
from app.memory import personal
from app.memory.context_builder import ContextTooLong

router = APIRouter(prefix="/chat", tags=["chat"])


class AnswerExport(BaseModel):
    text: str = Field(min_length=1, max_length=50000)


@router.post("/export/docx")
def export_answer(body: AnswerExport) -> Response:
    """同步路由由线程池处理，避免压缩 Word 文件时阻塞异步事件循环。"""
    return Response(
        render_docx(body.text),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": "attachment; filename=FlowPilot.docx",
            "Cache-Control": "no-store",
        },
    )


class CreateSessionRequest(BaseModel):
    user_id: str = Field("anonymous", min_length=1, max_length=64)
    title: str | None = Field(None, max_length=255)


class MessageRequest(BaseModel):
    session_id: int
    query: str = Field(min_length=1, max_length=2000)
    user_id: str = Field("anonymous", min_length=1, max_length=64)


@router.post("/sessions")
async def create_session(request: Request, body: CreateSessionRequest) -> dict:
    return await chat_session.create_session(
        user_id=_owner(request, body.user_id), title=body.title
    )


@router.get("/sessions")
async def list_sessions(request: Request, user_id: str = "anonymous") -> list[dict]:
    return await chat_session.list_sessions(_owner(request, user_id))


@router.delete("/sessions/{session_id}")
async def delete_session(request: Request, session_id: int, user_id: str = "anonymous") -> dict:
    user_id = _owner(request, user_id)
    try:
        await chat_service.ensure_session(session_id, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    deleted = await chat_session.delete_session(session_id)
    return {"deleted": session_id, "ok": deleted}


@router.get("/sessions/{session_id}/history")
async def history(
    request: Request,
    session_id: int,
    max_chars: int | None = Query(None, ge=1),
    user_id: str = "anonymous",
) -> list[dict]:
    user_id = _owner(request, user_id)
    try:
        await chat_service.ensure_session(session_id, user_id)
        messages = await chat_session.get_history(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=f"session {session_id} not found") from exc
    return chat_session.build_history_window(messages, max_chars=max_chars)


@router.post("/messages")
async def post_message(body: MessageRequest, request: Request) -> dict:
    owner = _owner(request, body.user_id)
    await _check_access(request, body.session_id, owner)
    try:
        return await chat_service.handle_message(body.session_id, body.query, owner)
    except ContextTooLong as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/media")
async def post_media(
    request: Request,
    frames: list[UploadFile],
    session_id: int = Form(...),
    user_id: str = Form(..., min_length=1, max_length=64),
    mode: Literal["ocr", "vision"] = Form(...),
    query: str = Form(..., max_length=2000),
) -> dict:
    """附件独立于文字语义缓存，避免相同提问配不同图片时收到旧答案。"""
    await _check_access(request, session_id, _owner(request, user_id))
    answer = await media.analyze(frames, query, mode)
    label = f"[附件 · {len(frames)} 帧] {query}"
    try:
        await chat_session.append_media_turn(session_id, label, answer)
    except ValueError as exc:
        raise HTTPException(404, "会话已删除") from exc
    return {"answer": answer}


async def _check_access(request: Request, session_id: int, user_id: str) -> None:
    # 在调用模型和写入历史前统一检查限流与会话归属。
    client_ip = request.client.host if request.client else "unknown"
    try:
        await check_rate_limit(client_ip)
        await chat_service.ensure_session(session_id, user_id)
    except RateLimitExceeded as exc:
        raise HTTPException(
            status_code=429, detail=str(exc), headers={"Retry-After": str(int(exc.retry_after) + 1)}
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _owner(request: Request, user_id: str) -> str:
    """私有会话只认随机凭证。响应中的归属标识不能反过来充当凭证。"""
    import hashlib
    import re

    token = request.headers.get("x-flowpilot-memory")
    if token is None:
        if user_id.casefold().startswith("mem_"):
            raise HTTPException(403, "需要记忆凭证")
        return user_id
    if not re.fullmatch("[0-9a-f]{64}", token):
        raise HTTPException(403, "记忆凭证格式错误")
    return "mem_" + hashlib.sha256(token.encode()).hexdigest()[:60]


def _private_owner(request: Request) -> str:
    owner = _owner(request, "anonymous")
    if not owner.startswith("mem_"):
        raise HTTPException(403, "需要记忆凭证")
    return owner


@router.get("/memories")
async def memories(
    request: Request, response: Response, before: int | None = Query(None, gt=0)
) -> list[dict]:
    response.headers["Cache-Control"] = "no-store"
    return await personal.manage(_private_owner(request), before)


@router.delete("/memories/{memory_id}")
async def forget_memory(request: Request, memory_id: int) -> dict:
    if not await personal.forget(_private_owner(request), memory_id):
        raise HTTPException(404, "记忆不存在")
    return {"deleted": memory_id}
