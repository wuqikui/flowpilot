"""R6 HITL integration tests: budget interrupt -> human decision -> resume.

Covers the two resume paths (approved creates an ERP order directly approved;
rejected skips order creation), approval persistence, and the Celery
notification tasks (eager mode in tests).
"""

import socket
import uuid

import pytest

pytestmark = pytest.mark.integration


def _deps_up() -> bool:
    try:
        for port in (3306, 5432, 6379):
            with socket.create_connection(("localhost", port), timeout=1):
                pass
        return True
    except OSError:
        return False


@pytest.fixture(scope="module", autouse=True)
async def hitl_env():
    if not _deps_up():
        pytest.skip("backends not running")

    from app.core.config import get_settings
    from app.db.mysql import close_engine, get_engine, reset_engine
    from app.tasks.celery_app import celery_app
    from app.tools import erp

    get_settings.cache_clear()
    reset_engine()
    celery_app.conf.task_always_eager = True
    async with get_engine().begin() as conn:
        from sqlalchemy import text as sql_text

        await conn.execute(sql_text("TRUNCATE TABLE agent_runs"))
        await conn.execute(sql_text("TRUNCATE TABLE approval_requests"))
    await erp.wipe_all()
    await erp.seed_budgets()
    yield
    await close_engine()


async def _suspend_over_budget() -> tuple[object, str]:
    from langgraph.checkpoint.memory import InMemorySaver

    from app.agent.graph import build_agent_graph

    graph = build_agent_graph(InMemorySaver())
    thread_id = uuid.uuid4().hex[:8]
    await graph.ainvoke(
        {
            "query": "帮我提交一个采购申请，买5台服务器，单价62000元，财务部",
            "thread_id": thread_id,
        },
        config={"configurable": {"thread_id": thread_id}},
    )
    return graph, thread_id


async def test_approval_approved_creates_approved_order(hitl_env):
    from langgraph.types import Command

    from app.agent import approvals
    from app.agent.state import RunStatus
    from app.tools import erp

    graph, thread_id = await _suspend_over_budget()

    decision = await approvals.record_decision(thread_id, "approved", "总监")
    assert decision["decision"] == "approved"

    final_state = await graph.ainvoke(
        Command(resume={"decision": "approved", "decided_by": "总监"}),
        config={"configurable": {"thread_id": thread_id}},
    )
    assert final_state["status"] == RunStatus.SUCCEEDED
    assert final_state["review"]["verdict"] == "human_approved"

    order_entry = next(
        e for e in reversed(final_state["trace"]) if e["tool"] == "create_purchase_order"
    )
    assert order_entry["data"].get("skipped") is not True
    order = await erp.get_order_status(order_entry["data"]["order_no"])
    assert order["status"] == "approved", "human-approved orders land as approved"

    request = await approvals.get_request(thread_id)
    assert request["status"] == "approved"
    assert request["decided_by"] == "总监"


async def test_approval_rejected_skips_order(hitl_env):
    from langgraph.types import Command

    from app.agent import approvals
    from app.agent.state import RunStatus
    from app.tools import erp

    graph, thread_id = await _suspend_over_budget()
    orders_before_count = len(await erp.list_orders(department="财务部", limit=100))
    await approvals.record_decision(thread_id, "rejected", "财务负责人")

    final_state = await graph.ainvoke(
        Command(resume={"decision": "rejected", "decided_by": "财务负责人"}),
        config={"configurable": {"thread_id": thread_id}},
    )
    assert final_state["status"] == RunStatus.SUCCEEDED
    assert final_state["review"]["verdict"] == "human_rejected"

    skipped = next(
        e for e in reversed(final_state["trace"]) if e["tool"] == "create_purchase_order"
    )
    assert skipped["data"].get("skipped") is True

    # The rejected thread must not create any order: dept order count unchanged.
    orders_after_count = len(await erp.list_orders(department="财务部", limit=100))
    assert orders_after_count == orders_before_count


async def test_double_decision_conflicts(hitl_env):
    from app.agent import approvals

    graph, thread_id = await _suspend_over_budget()
    await approvals.record_decision(thread_id, "approved", "A")
    with pytest.raises(ValueError, match="already"):
        await approvals.record_decision(thread_id, "rejected", "B")

    from langgraph.types import Command

    await graph.ainvoke(
        Command(resume={"decision": "approved", "decided_by": "A"}),
        config={"configurable": {"thread_id": thread_id}},
    )


async def test_celery_tasks_eager(hitl_env):
    from app.tasks.notifications import (
        escalate_stale_approvals,
        notify_approval_created,
        notify_approval_decided,
    )

    result = notify_approval_created.delay("thread-x", 310000, 127200).get()
    assert result["notified"] is True

    result = notify_approval_decided.delay("thread-x", "approved", "PO-1").get()
    assert result["decision"] == "approved"

    result = escalate_stale_approvals.apply().get()
    assert "escalated" in result
