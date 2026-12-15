"""Chat API: sessions and the message pipeline."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.cache.ratelimit import RateLimitExceeded, check_rate_limit
from app.chat import service as chat_service
from app.chat import session as chat_session

router = APIRouter(prefix="/chat", tags=["chat"])


class CreateSessionRequest(BaseModel):
    user_id: str = Field("anonymous", min_length=1, max_length=64)
    title: str | None = Field(None, max_length=255)


class MessageRequest(BaseModel):
    session_id: int
    query: str = Field(min_length=1, max_length=2000)
    user_id: str = Field("anonymous", min_length=1, max_length=64)


@router.post("/sessions")
async def create_session(body: CreateSessionRequest) -> dict:
    return await chat_session.create_session(user_id=body.user_id, title=body.title)


@router.get("/sessions")
async def list_sessions(user_id: str = "anonymous") -> list[dict]:
    return await chat_session.list_sessions(user_id)


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: int, user_id: str = "anonymous") -> dict:
    try:
        await chat_service.ensure_session(session_id, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    deleted = await chat_session.delete_session(session_id)
    return {"deleted": session_id, "ok": deleted}


@router.get("/sessions/{session_id}/history")
async def history(
    session_id: int, max_chars: int | None = None, user_id: str = "anonymous"
) -> list[dict]:
    try:
        await chat_service.ensure_session(session_id, user_id)
        messages = await chat_session.get_history(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=f"session {session_id} not found") from exc
    return chat_session.build_history_window(messages, max_chars=max_chars)


@router.post("/messages")
async def post_message(body: MessageRequest, request: Request) -> dict:
    client_ip = request.client.host if request.client else "unknown"
    try:
        await check_rate_limit(client_ip)
        await chat_service.ensure_session(body.session_id, body.user_id)
        return await chat_service.handle_message(body.session_id, body.query, body.user_id)
    except RateLimitExceeded as exc:
        raise HTTPException(
            status_code=429, detail=str(exc), headers={"Retry-After": str(int(exc.retry_after) + 1)}
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
