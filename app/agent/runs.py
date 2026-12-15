"""Agent run persistence (agent_runs audit table)."""

from sqlalchemy import desc, select, update
from sqlalchemy.exc import IntegrityError

from app.db.mysql import get_session_factory
from app.db.ops_models import AgentRun


class DuplicateThread(ValueError):
    pass


async def start_run(thread_id: str, query: str) -> None:
    # Reserve the unique thread before any tool can write an order.
    async with get_session_factory()() as session:
        session.add(AgentRun(thread_id=thread_id, query=query, status="running", final_answer=""))
        try:
            await session.commit()
        except IntegrityError as exc:
            if exc.orig.args[0] == 1062:
                raise DuplicateThread("thread_id already used") from exc
            raise


async def record_run(result: dict) -> None:
    async with get_session_factory()() as session:
        await session.execute(
            update(AgentRun)
            .where(AgentRun.thread_id == result["thread_id"], AgentRun.status == "running")
            .values(
                intent=result.get("intent", {}).get("intent", ""),
                plan=result.get("plan", {}),
                steps_trace=result.get("trace", []),
                status=result["status"],
                final_answer=result.get("final_answer", ""),
                duration_ms=result.get("duration_ms", 0),
            )
        )
        await session.commit()


async def list_runs(limit: int = 20) -> list[dict]:
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.scalars(
                select(AgentRun).order_by(desc(AgentRun.id)).limit(max(1, min(limit, 100)))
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
