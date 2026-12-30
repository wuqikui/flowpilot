# 恢复前先确认存在对应的持久化断点，避免数据库已记录决定却无法执行后续步骤。
"""Agent API: run the multi-agent graph and inspect run history."""

import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.agent import runs as agent_runs
from app.agent.graph import run_agent

router = APIRouter(prefix="/agent", tags=["agent"])


class AgentRunRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    thread_id: str | None = Field(None, pattern=r"^[a-zA-Z0-9_-]{1,64}$")


class ApprovalDecision(BaseModel):
    decision: Literal["approved", "rejected"]
    decided_by: str = Field("reviewer", min_length=1, max_length=64)


@router.post("/run")
async def run(body: AgentRunRequest) -> dict:
    thread_id = body.thread_id or uuid.uuid4().hex[:12]
    try:
        # run_agent persists the run itself (agent_runs audit table).
        return await run_agent(body.query, thread_id)
    except agent_runs.DuplicateThread as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/approvals/{thread_id}/decision")
async def decide_approval(thread_id: str, body: ApprovalDecision) -> dict:
    """Human decision on a budget-interrupt: resume the suspended graph.

    approved -> the order is created with status 'approved';
    rejected -> no order is created, the run closes as human_rejected.
    """
    from langgraph.types import Command

    from app.agent import approvals
    from app.agent.graph import open_graph
    from app.agent.state import RunStatus
    from app.tasks.notifications import enqueue_notification, notify_approval_decided

    decision, decided_by = body.decision, body.decided_by
    async with open_graph() as graph:
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = await graph.aget_state(config)
        if not snapshot.interrupts:
            raise HTTPException(status_code=409, detail="无可恢复的审批断点")

        try:
            await approvals.record_decision(thread_id, decision, decided_by)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        final_state = await graph.ainvoke(
            Command(resume={"decision": decision, "decided_by": decided_by}),
            config=config,
        )
        status = final_state.get("status", RunStatus.FAILED)
        final_answer = final_state.get("final_answer", "")
        await approvals.update_run_after_resume(
            thread_id, status, final_answer, final_state.get("trace", [])
        )
        await graph.checkpointer.adelete_thread(thread_id)

    order_entry = next(
        (
            e
            for e in reversed(final_state.get("trace", []))
            if e.get("tool") == "create_purchase_order"
        ),
        None,
    )
    order_no = (order_entry or {}).get("data", {}).get("order_no")
    await enqueue_notification(notify_approval_decided, thread_id, decision, order_no)

    return {
        "thread_id": thread_id,
        "decision": decision,
        "status": status,
        "final_answer": final_answer,
        "order_no": order_no,
    }


@router.get("/approvals")
async def list_approvals(status: str | None = None, limit: int = 50) -> list[dict]:
    from app.agent import approvals

    return await approvals.list_requests(status=status, limit=limit)


@router.get("/approvals/{thread_id}")
async def get_approval(thread_id: str) -> dict:
    from app.agent import approvals

    request = await approvals.get_request(thread_id)
    if request is None:
        raise HTTPException(status_code=404, detail=f"no approval request for {thread_id}")
    return request


@router.get("/runs")
async def runs(limit: int = 20) -> list[dict]:
    return await agent_runs.list_runs(limit)
