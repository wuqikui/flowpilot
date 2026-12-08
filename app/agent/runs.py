"""Agent run persistence (agent_runs audit table)."""

from sqlalchemy import desc, select

from app.core.logging import get_logger
from app.db.mysql import get_session_factory
from app.db.ops_models import AgentRun

logger = get_logger(__name__)


async def record_run(result: dict) -> None:
    factory = get_session_factory()
    async with factory() as session:
        exists = (
            await session.execute(
                select(AgentRun).where(AgentRun.thread_id == result["thread_id"])
            )
        ).scalar_one_or_none()
        if exists is not None:
            return  # checkpointer resumed the same thread; keep the first record
        session.add(
            AgentRun(
                thread_id=result["thread_id"],
                query=result["query"],
                intent=result.get("intent", {}).get("intent", ""),
                plan=result.get("plan", {}),
                steps_trace=result.get("trace", []),
                status=result["status"],
                final_answer=result.get("final_answer", ""),
                duration_ms=result.get("duration_ms", 0),
            )
        )
        await session.commit()
    logger.info("agent_run_recorded", thread_id=result["thread_id"], status=result["status"])


async def list_runs(limit: int = 20) -> list[dict]:
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.scalars(
                select(AgentRun).order_by(desc(AgentRun.id)).limit(min(limit, 100))
            )
        ).all()
    return [
        {
            "thread_id": r.thread_id,
            "query": r.query,
            "intent": {"intent": r.intent},
            "plan": r.plan,
            "trace": r.steps_trace,
            "status": r.status,
            "final_answer": r.final_answer,
            "duration_ms": float(r.duration_ms),
        }
        for r in rows
    ]
