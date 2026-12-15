"""Approval gate persistence + resume orchestration (HITL)."""

from datetime import UTC, datetime

from sqlalchemy import select, update

from app.core.logging import get_logger
from app.db.mysql import get_session_factory
from app.db.ops_models import AgentRun, ApprovalRequest

logger = get_logger(__name__)


async def create_pending(
    *,
    thread_id: str,
    query: str,
    entities: dict,
    total: float,
    remaining: float,
) -> bool:
    """Persist a pending approval request (idempotent per thread)."""
    factory = get_session_factory()
    async with factory() as session:
        exists = (
            await session.execute(
                select(ApprovalRequest).where(ApprovalRequest.thread_id == thread_id)
            )
        ).scalar_one_or_none()
        if exists is not None:
            return False
        session.add(
            ApprovalRequest(
                thread_id=thread_id,
                query=query,
                item=entities.get("item") or "",
                quantity=int(entities.get("quantity") or 0),
                unit_price=float(entities.get("unit_price") or 0),
                total_amount=total,
                budget_remaining=remaining,
                department=entities.get("department") or "",
            )
        )
        await session.commit()
    logger.info("approval_pending_created", thread_id=thread_id, total=total, remaining=remaining)
    return True


async def record_decision(thread_id: str, decision: str, decided_by: str) -> dict:
    if decision not in {"approved", "rejected"}:
        raise ValueError("decision must be 'approved' or 'rejected'")
    from app.observability.metrics import APPROVAL_DECISIONS

    factory = get_session_factory()
    async with factory() as session:
        request = (
            await session.execute(
                select(ApprovalRequest)
                .where(ApprovalRequest.thread_id == thread_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if request is None:
            raise ValueError(f"no approval request for thread {thread_id}")
        if request.status != "pending":
            raise ValueError(f"approval already {request.status}")
        request.status = decision
        request.decided_by = decided_by
        request.decided_at = datetime.now(UTC)
        await session.commit()
        APPROVAL_DECISIONS.labels(decision=decision).inc()
        return {
            "thread_id": thread_id,
            "decision": decision,
            "decided_by": decided_by,
            "total_amount": float(request.total_amount),
        }


async def list_requests(status: str | None = None, limit: int = 50) -> list[dict]:
    """Newest approval requests, optionally filtered by status (for the console)."""
    factory = get_session_factory()
    async with factory() as session:
        stmt = (
            select(ApprovalRequest)
            .order_by(ApprovalRequest.created_at.desc())
            .limit(max(1, min(limit, 200)))
        )
        if status:
            stmt = stmt.where(ApprovalRequest.status == status)
        rows = (await session.scalars(stmt)).all()
    return [
        {
            "thread_id": r.thread_id,
            "query": r.query,
            "item": r.item,
            "quantity": r.quantity,
            "unit_price": float(r.unit_price),
            "total_amount": float(r.total_amount),
            "budget_remaining": float(r.budget_remaining),
            "department": r.department,
            "status": r.status,
            "decided_by": r.decided_by,
            "decided_at": r.decided_at.isoformat() if r.decided_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


async def get_request(thread_id: str) -> dict | None:
    factory = get_session_factory()
    async with factory() as session:
        request = (
            await session.execute(
                select(ApprovalRequest).where(ApprovalRequest.thread_id == thread_id)
            )
        ).scalar_one_or_none()
    if request is None:
        return None
    return {
        "thread_id": request.thread_id,
        "query": request.query,
        "item": request.item,
        "quantity": request.quantity,
        "unit_price": float(request.unit_price),
        "total_amount": float(request.total_amount),
        "budget_remaining": float(request.budget_remaining),
        "department": request.department,
        "status": request.status,
        "decided_by": request.decided_by,
        "decided_at": request.decided_at.isoformat() if request.decided_at else None,
    }


async def update_run_after_resume(
    thread_id: str, status: str, final_answer: str, trace: list[dict]
) -> None:
    """Mirror the resumed outcome into the agent_runs audit row."""
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(
            update(AgentRun)
            .where(AgentRun.thread_id == thread_id)
            .values(status=status, final_answer=final_answer, steps_trace=trace)
        )
        await session.commit()
