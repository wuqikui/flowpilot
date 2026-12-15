"""Async notification & escalation tasks (executed by Celery workers).

In the demo these log + mark state in Redis/MySQL; in production they would
send IM/email. They double as the integration seam R8's observability will
trace.
"""

import asyncio
import concurrent.futures
from datetime import UTC, datetime, timedelta

from app.core.logging import get_logger
from app.tasks.celery_app import celery_app

logger = get_logger(__name__)

STALE_THRESHOLD_MINUTES = 30


async def enqueue_notification(task, *args) -> None:
    """Broker outages must not change a committed business decision."""
    try:
        await asyncio.to_thread(task.apply_async, args=args, retry=False, ignore_result=True)
    except Exception:
        logger.exception("notification_enqueue_failed", thread_id=args[0])


def _run_async(coro):  # noqa: ANN001
    """Run a coroutine from a Celery task. Workers have no running loop, but
    eager mode (tests) executes inside a live loop — hop to a thread there."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


@celery_app.task(name="app.tasks.notifications.notify_approval_created")
def notify_approval_created(thread_id: str, total_amount: float, remaining: float) -> dict:
    """Fired when a budget interrupt suspends a run awaiting human approval."""
    message = (
        f"[审批待处理] 线程 {thread_id} 的采购申请金额 {total_amount:.2f} 元 "
        f"超过剩余预算 {remaining:.2f} 元，等待人工审批。"
    )
    logger.warning("approval_notification", thread_id=thread_id, message=message)
    return {"notified": True, "thread_id": thread_id}


@celery_app.task(name="app.tasks.notifications.notify_approval_decided")
def notify_approval_decided(thread_id: str, decision: str, order_no: str | None) -> dict:
    """Fired after a human decision lands."""
    logger.info(
        "approval_decision_notification",
        thread_id=thread_id,
        decision=decision,
        order_no=order_no,
    )
    return {"notified": True, "thread_id": thread_id, "decision": decision}


@celery_app.task(name="app.tasks.notifications.escalate_stale_approvals")
def escalate_stale_approvals() -> dict:
    """Beat task: flag pending approvals older than the threshold (escalation)."""

    from sqlalchemy import select

    from app.db.mysql import get_session_factory
    from app.db.ops_models import ApprovalRequest

    async def _escalate() -> list[str]:
        cutoff = datetime.now(UTC) - timedelta(minutes=STALE_THRESHOLD_MINUTES)
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.scalars(
                    select(ApprovalRequest).where(
                        ApprovalRequest.status == "pending",
                        ApprovalRequest.created_at < cutoff,
                    )
                )
            ).all()
            escalated = [r.thread_id for r in rows]
        return escalated

    escalated = _run_async(_escalate())
    for thread_id in escalated:
        logger.warning("approval_escalated", thread_id=thread_id)
    return {"escalated": escalated, "count": len(escalated)}
