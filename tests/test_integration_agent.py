"""Agent graph integration tests (MySQL + PG + Redis required).

Covers the demo main line and the guard rails:
- purchase flow: query_budget -> create_purchase_order -> review
- over-budget purchase -> needs_human
- kb_qa flow with citations
- failed steps retried (unknown department budget) -> failed status
- checkpointer: same thread_id resumes state instead of rerunning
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
async def agent_env():
    if not _deps_up():
        pytest.skip("backends not running")

    from sqlalchemy import text as sql_text

    from app.core.config import get_settings
    from app.db.mysql import close_engine, get_engine, reset_engine
    from app.tools import erp

    get_settings.cache_clear()
    reset_engine()
    async with get_engine().begin() as conn:
        await conn.execute(sql_text("TRUNCATE TABLE agent_runs"))
    await erp.wipe_all()
    await erp.seed_budgets()
    yield
    await close_engine()


async def test_purchase_within_budget(agent_env):
    from app.agent.graph import run_agent
    from app.agent.state import RunStatus

    # 技术部 remaining = 500000 - 182000 = 318000; 124000 fits
    result = await run_agent(
        "帮我提交一个采购申请，买2台服务器，单价62000元，技术部",
        thread_id=uuid.uuid4().hex[:8],
    )
    assert result["status"] == RunStatus.SUCCEEDED, result
    assert result["review"]["verdict"] == "within_budget"
    assert result["review"]["total_amount"] == 124000.0
    assert "PO-" in result["final_answer"]
    tools_used = [step["tool"] for step in result["trace"]]
    assert tools_used == ["query_budget", "__check_budget__", "create_purchase_order"]
    assert all(step["ok"] for step in result["trace"])


async def test_purchase_over_budget_suspends_for_human(agent_env):
    """Over-budget: the graph interrupts BEFORE creating the order (R6 HITL)."""
    from langgraph.checkpoint.memory import InMemorySaver

    from app.agent.graph import build_agent_graph

    graph = build_agent_graph(InMemorySaver())
    thread_id = uuid.uuid4().hex[:8]
    # 财务部 remaining = 150000 - 22800 = 127200; 5 台 × 62000 = 310000 > 预算
    result = await graph.ainvoke(
        {"query": "帮我提交一个采购申请，买5台服务器，单价62000元，财务部",
         "thread_id": thread_id},
        config={"configurable": {"thread_id": thread_id}},
    )
    # interrupted: no order created yet, approval request pending
    interrupts = result.get("__interrupt__")
    assert interrupts, "over-budget purchase must suspend on a budget interrupt"
    payload = interrupts[0].value
    assert payload["total"] == 310000.0
    assert payload["remaining"] == 127200.0

    from app.agent import approvals

    request = await approvals.get_request(thread_id)
    assert request is not None and request["status"] == "pending"


async def test_purchase_over_budget_via_api_audits_needs_human(agent_env):
    """Full API path: over-budget run suspends, audit row lands as needs_human,
    and the approval can then be approved through the resume API."""
    from fastapi.testclient import TestClient

    from app.agent import approvals
    from app.main import create_app

    thread_id = uuid.uuid4().hex[:8]
    with TestClient(create_app()) as client:
        resp = client.post(
            "/api/v1/agent/run",
            json={"query": "帮我提交一个采购申请，买5台服务器，单价62000元，财务部",
                  "thread_id": thread_id},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "needs_human"

        runs = client.get("/api/v1/agent/runs?limit=50").json()
        audited = next(r for r in runs if r["thread_id"] == thread_id)
        assert audited["status"] == "needs_human"

        decided = client.post(
            f"/api/v1/agent/approvals/{thread_id}/decision",
            json={"decision": "approved", "decided_by": "总监"},
        )
        assert decided.status_code == 200, decided.text
        assert decided.json()["order_no"], "approved run must create an order"
        runs = client.get("/api/v1/agent/runs").json()
        audited = next(r for r in runs if r["thread_id"] == thread_id)
        assert audited["trace"][-1]["data"]["order_no"] == decided.json()["order_no"]
        assert audited["status"] == "succeeded"
        duplicate = client.post(
            "/api/v1/agent/run", json={"query": "你好", "thread_id": thread_id}
        )
        assert duplicate.status_code == 409

    request = await approvals.get_request(thread_id)
    assert request["status"] == "approved"


async def test_kb_qa_agent_flow(agent_env):
    from app.agent.graph import run_agent
    from app.agent.state import RunStatus
    from app.rag import service as rag_service
    from tests.test_integration_rag import POLICY_PROCUREMENT  # ensure corpus

    await rag_service.ingest_document(
        title="采购管理制度",
        doc_type="policy",
        filename="procurement.md",
        data=POLICY_PROCUREMENT.encode("utf-8"),
    )
    result = await run_agent(
        "采购金额超过5万元需要谁审批", thread_id=uuid.uuid4().hex[:8]
    )
    assert result["status"] == RunStatus.SUCCEEDED
    assert "财务负责人" in result["final_answer"]
    assert "citation" in str(result["trace"][0]["data"].get("chunks", [{}])[0])


async def test_failed_step_retried_then_failed_status(agent_env):
    # Directly exercise the graph with a plan whose tool fails permanently:
    # query_budget for a department with no budget record raises ValueError.
    from langgraph.checkpoint.memory import InMemorySaver

    from app.agent.graph import build_agent_graph
    from app.agent.state import Plan, RunStatus, Step

    graph = build_agent_graph(InMemorySaver())
    state = await graph.ainvoke(
        {
            "query": "查一下神秘部门的预算",
            "thread_id": "retry-test",
            "intent": {"intent": "process_action"},
            "plan": Plan(
                intent="process_action",
                rationale="test",
                steps=[Step(tool="query_budget", args={"department": "神秘部门"})],
            ).as_dict(),
            "trace": [],
            "step_index": 0,
            "extras": {},
        },
        config={"configurable": {"thread_id": "retry-test"}},
    )
    assert state["status"] == RunStatus.FAILED
    failed_step = state["trace"][0]
    assert failed_step["ok"] is False
    assert failed_step["attempts"] == 3  # retried the configured max


async def test_checkpointer_state_persisted(agent_env):
    from langgraph.checkpoint.memory import InMemorySaver

    from app.agent.graph import build_agent_graph

    graph = build_agent_graph(InMemorySaver())
    thread_id = uuid.uuid4().hex[:8]
    await graph.ainvoke(
        {"query": "你好", "thread_id": thread_id},
        config={"configurable": {"thread_id": thread_id}},
    )
    snapshot = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    assert snapshot.values.get("final_answer"), "checkpointer must store final state"


async def test_runs_recorded(agent_env):
    from app.agent import runs as agent_runs
    from app.agent.graph import run_agent

    thread_id = uuid.uuid4().hex[:8]
    await run_agent("你好", thread_id=thread_id)
    runs = await agent_runs.list_runs(limit=50)
    assert any(r["thread_id"] == thread_id for r in runs)
