# 仅使用编号早于当前提问的历史，避免并发写入干扰上下文。缓存未命中时提取带出处的原文。
"""Chat orchestration: rewrite -> intent -> cache -> retrieval -> extractive answer.

R3a runs the full loop WITHOUT an LLM: the assistant answer is an extractive
compilation of retrieved chunks with citations. When the LLM client lands (R3b),
only ``_compose_answer`` changes — the orchestration stays.
"""

import time

from app.cache.semantic import get_semantic_cache
from app.chat import session as chat_session
from app.chat.intent import IntentType, get_intent_classifier
from app.core.logging import get_logger
from app.memory.context_builder import build_context, check_input
from app.rag import service as rag_service

logger = get_logger(__name__)

_CHITCHAT_REPLIES = {
    "你好": "你好！我是 FlowPilot 企业助手，可以帮你查询公司制度、手册和数据。",
}

_ACTION_NOT_READY = "请前往「Agent 运行」提交采购申请。对话页仅支持制度问答，不执行流程操作。"


async def _compose_answer(query: str, retrieval: "object") -> dict:  # noqa: ANN001 - RetrievalResult
    """Extractive answer: top chunks verbatim with citations."""
    if retrieval.refused:
        return {
            "answer": "抱歉，知识库中没有找到相关内容，无法作答。建议换个问法或联系人工。",
            "citations": [],
            "refused": True,
        }
    lines: list[str] = []
    for chunk in retrieval.chunks:
        citation = chunk.meta.get("citation", "")
        lines.append(f"{citation}\n{chunk.content}")
    return {
        "answer": "\n\n".join(lines[:3]),
        "citations": [c.meta.get("citation") for c in retrieval.chunks[:3]],
        "refused": False,
    }


async def handle_message(session_id: int, query: str, user_id: str = "anonymous") -> dict:
    """Full no-LLM pipeline for one user message. Returns the assistant turn."""
    started = time.perf_counter()
    from app.memory import personal
    from app.observability import get_tracer
    from app.observability.metrics import CHAT_TURNS

    checked = await check_input(query)
    local = await personal.respond(user_id, session_id, query)
    if local is not None:
        return {
            "answer": local,
            "session_id": session_id,
            "user_id": user_id,
            "intent": {"intent": "memory"},
            "citations": [],
            "cache_hit": False,
            "refused": False,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }

    turn_trace = get_tracer().trace(
        "chat_turn", metadata={"session_id": session_id, "user_id": user_id}
    )
    turn_trace.set_input({"query": query})

    message_id = await chat_session.append_message(session_id, "user", query)
    context = await build_context(user_id, session_id, query, message_id, checked=checked)
    rewrite = context.rewrite

    classifier = get_intent_classifier()
    intent = await classifier.classify(rewrite.rewritten)

    payload: dict = {
        "intent": intent.as_dict(),
        "rewrite": rewrite.as_dict(),
        "context": {
            "messages": context.history_count,
            "chars": context.history_chars,
            "input_tokens": context.input_tokens,
            "summary_tokens": context.summary_tokens,
            "encoding": context.encoding,
        },
        "cache_hit": False,
    }

    if intent.intent == IntentType.CHITCHAT:
        answer = _CHITCHAT_REPLIES["你好"]
        payload["refused"] = False
    elif intent.intent == IntentType.PROCESS_ACTION:
        answer = _ACTION_NOT_READY
        payload["refused"] = False
    else:
        cache = get_semantic_cache(user_id=context.user_id, session_id=context.session_id)
        cached = await cache.get(rewrite.rewritten)
        if cached is not None:
            payload["cache_hit"] = True
            payload["cache_score"] = cached.get("cache_score")
            answer = cached["answer"]
            payload["citations"] = cached["citations"]
            payload["refused"] = cached.get("refused", False)
        else:
            retrieval = await rag_service.search(rewrite.rewritten)
            composed = await _compose_answer(rewrite.rewritten, retrieval)
            answer = composed["answer"]
            payload["citations"] = composed["citations"]
            payload["refused"] = composed["refused"]
            await cache.put(
                rewrite.rewritten,
                {
                    "answer": answer,
                    "citations": payload["citations"],
                    "refused": payload["refused"],
                },
            )

        citations = payload["citations"]
        if len(citations) > 1 and citations[1] and await personal.prefers_brief(user_id):
            # 摘录本身可能含空行，仅在第二条引用的完整边界处截断。
            first, boundary, _ = answer.partition(f"\n\n{citations[1]}\n")
            if boundary:
                answer = first
                payload["citations"] = citations[:1]

    payload["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
    await chat_session.append_message(session_id, "assistant", answer, payload)
    turn_trace.set_output({"intent": intent.intent, "answer": answer, **payload})
    turn_trace.end()
    CHAT_TURNS.labels(intent=intent.intent).inc()
    logger.info(
        "chat_answered",
        session_id=session_id,
        intent=intent.intent,
        cache_hit=payload["cache_hit"],
        latency_ms=payload["latency_ms"],
    )
    return {"answer": answer, **payload, "session_id": session_id, "user_id": user_id}


async def ensure_session(session_id: int, user_id: str) -> None:
    """Raise if the session does not exist (ownership check arrives with auth)."""
    if not await chat_session.session_exists(session_id, user_id):
        raise ValueError(f"session {session_id} not found for user {user_id}")
