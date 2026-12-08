"""Agent API: run the multi-agent graph and inspect run history."""

import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.agent import runs as agent_runs
from app.agent.graph import run_agent

router = APIRouter(prefix="/agent", tags=["agent"])


class AgentRunRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    thread_id: str | None = None


@router.post("/run")
async def run(body: AgentRunRequest) -> dict:
    thread_id = body.thread_id or uuid.uuid4().hex[:12]
    try:
        # run_agent persists the run itself (agent_runs audit table).
        return await run_agent(body.query, thread_id)
    except Exception as exc:  # graph-level failure (bug, not tool error)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/approvals/{thread_id}/decision")
async def decide_approval(thread_id: str, body: dict) -> dict:
    """Human decision on a budget-interrupt: resume the suspended graph.

    approved -> the order is created with status 'approved';
    rejected -> no order is created, the run closes as human_rejected.
    """
    from langgraph.types import Command

    from app.agent import approvals
    from app.agent.graph import _get_compiled
    from app.agent.state import RunStatus
    from app.tasks.notifications import notify_approval_decided

    decision = body.get("decision", "")
    if decision not in {"approved", "rejected"}:
        raise HTTPException(status_code=422, detail="decision must be 'approved' or 'rejected'")
    decided_by = body.get("decided_by", "reviewer")

    try:
        await approvals.record_decision(thread_id, decision, decided_by)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    final_state = await _get_compiled().ainvoke(
        Command(resume={"decision": decision, "decided_by": decided_by}),
        config={"configurable": {"thread_id": thread_id}},
    )
    status = final_state.get("status", RunStatus.FAILED)
    final_answer = final_state.get("final_answer", "")
    await approvals.update_run_after_resume(thread_id, status, final_answer)

    order_entry = next(
        (
            e
            for e in reversed(final_state.get("trace", []))
            if e.get("tool") == "create_purchase_order"
        ),
        None,
    )
    order_no = (order_entry or {}).get("data", {}).get("order_no")
    notify_approval_decided.delay(thread_id, decision, order_no)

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
