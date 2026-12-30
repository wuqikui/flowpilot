# 模拟预算和建单错误，核对重试次数、审批副作用及未授权工具入口。
"""Regression tests for execution boundaries, independent of live services."""

from unittest.mock import AsyncMock

import pytest

from app.agent import approvals, graph
from app.rag.chunking import _split_by_size
from app.tasks import notifications
from app.tools import erp, sql_guard

ORDER = "帮我提交一个采购申请，买5台服务器，单价62000元，财务部"


async def _run(query=ORDER):
    return await graph.build_agent_graph().ainvoke(
        {"query": query, "thread_id": "case"},
        config={"configurable": {"thread_id": "case"}},
    )


@pytest.mark.parametrize("query", ["帮我提交采购申请", "帮我申请请假", ORDER.replace("5台", "0台")])
async def test_invalid_plan_has_no_side_effects(query):
    result = await _run(query)
    assert result["status"] == "failed"
    assert not result["trace"]


async def test_budget_failure_stops_before_gate(monkeypatch):
    execute = AsyncMock(return_value={"ok": False, "error": {"message": "no budget"}})
    monkeypatch.setattr(graph, "execute_tool", execute)
    result = await _run()
    assert result["status"] == "failed"
    assert [step["tool"] for step in result["trace"]] == ["query_budget"]
    assert execute.await_count == 3


async def test_failed_write_not_retried(monkeypatch):
    execute = AsyncMock(
        side_effect=[
            {"ok": True, "data": {"remaining": 310000}},
            {"ok": False, "error": {"message": "timeout"}},
        ]
    )
    monkeypatch.setattr(graph, "execute_tool", execute)
    result = await _run()
    assert result["status"] == "failed"
    assert result["trace"][-1]["attempts"] == 1


async def test_resume_only_notifies_once(monkeypatch, tmp_path):
    from app.api.routes.agent import ApprovalDecision, decide_approval
    from app.tools import registry

    # 启动和恢复各自打开独立的图与连接，只通过临时文件共享状态。
    monkeypatch.setenv("FLOWPILOT_CHECKPOINT_PATH", str(tmp_path / "resume.sqlite"))
    monkeypatch.setattr(erp, "query_budget", AsyncMock(return_value={"remaining": 100}))
    create = AsyncMock(return_value={"order_no": "PO-1", "status": "approved"})
    monkeypatch.setattr(erp, "create_order", create)
    monkeypatch.setattr(registry, "_audit", AsyncMock())
    monkeypatch.setattr(approvals, "create_pending", AsyncMock(side_effect=[True, False]))
    monkeypatch.setattr(approvals, "record_decision", AsyncMock())
    mirror = AsyncMock()
    monkeypatch.setattr(approvals, "update_run_after_resume", mirror)
    notify = AsyncMock()
    monkeypatch.setattr(notifications, "enqueue_notification", notify)
    result = await graph._invoke(ORDER, "case")
    assert result["status"] == "needs_human"
    create.assert_not_awaited()
    decision = await decide_approval("case", ApprovalDecision(decision="approved"))
    assert decision["order_no"] == "PO-1"
    async with graph.open_graph() as reopened:
        state = await reopened.aget_state({"configurable": {"thread_id": "case"}})
        assert not state.values
    assert create.await_count == 1 and create.await_args.kwargs["preapproved"]
    assert notify.await_count == 2  # one pending, one decided
    assert mirror.await_args.args[-1][-1]["data"]["order_no"] == "PO-1"


def test_missing_checkpoint_does_not_commit_decision(client, monkeypatch, tmp_path):
    monkeypatch.setenv("FLOWPILOT_CHECKPOINT_PATH", str(tmp_path / "absent.sqlite"))
    record = AsyncMock()
    monkeypatch.setattr(approvals, "record_decision", record)
    resp = client.post("/api/v1/agent/approvals/missing/decision", json={"decision": "approved"})
    assert resp.status_code == 409
    record.assert_not_awaited()


def test_http_tool_boundary(client):
    tools = {tool["name"] for tool in client.get("/api/v1/tools").json()}
    assert "query_budget" in tools
    for tool in ("query_database", "run_python"):
        assert tool not in tools
        assert client.post(f"/api/v1/tools/{tool}/execute").status_code == 404


def test_order_validation(client):
    payload = {"item": "电脑", "quantity": 1.5, "unit_price": 2, "department": "财务部"}
    assert client.post("/api/v1/erp/orders", json=payload).status_code == 422
    for price in (float("nan"), float("inf"), 0.001, -1):
        with pytest.raises(ValueError):
            erp.purchase_total("电脑", 1, price, "财务部")


def test_sql_bounds():
    with pytest.raises(sql_guard.SqlGuardError):
        sql_guard.validate_readonly_sql("WITH t AS (SELECT 1) DELETE FROM orders")
    assert sql_guard.enforce_limit("SELECT 1 LIMIT 500 OFFSET 3") == "SELECT 1 LIMIT 100 OFFSET 3"


def test_long_paragraph_after_separator():
    text = "前言。" + "文" * 121
    chunks = _split_by_size(text, 30, 3)
    assert max(map(len, chunks)) <= 30
    assert sum(c.count("文") for c in chunks) >= 121


async def test_evals_require_opt_in(monkeypatch, tmp_path):
    from evals.runner import run_eval

    monkeypatch.delenv("FLOWPILOT_ALLOW_TEST_RESET", raising=False)
    with pytest.raises(RuntimeError, match="disposable"):
        await run_eval(suites=["agent_flow"], report_dir=tmp_path)


async def test_purchase_price_units_and_ambiguous_requests():
    from app.agent.entities import RuleBasedEntityExtractor

    extractor = RuleBasedEntityExtractor()
    result = await extractor.extract_purchase(ORDER.replace("62000", "6.2万"))
    assert result.unit_price == 62000
    for query in (ORDER.replace("单价", "预算"), "取消" + ORDER, ORDER + "或技术部"):
        assert (await _run(query))["status"] == "failed"
