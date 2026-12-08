"""Integration tests: tool registry, ERP tools, Text2SQL, sandbox, audit."""

import socket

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
async def tools_env():
    if not _deps_up():
        pytest.skip("backends not running")

    from app.core.config import get_settings
    from app.db.mysql import close_engine, reset_engine
    from app.tools import erp

    get_settings.cache_clear()
    reset_engine()
    await erp.wipe_all()
    await erp.seed_budgets()
    yield
    await close_engine()


async def test_erp_order_lifecycle(tools_env):
    from app.tools import erp

    order = await erp.create_order(
        item="Dell R740 服务器", quantity=2, unit_price=45000, department="技术部"
    )
    assert order["order_no"].startswith("PO-")
    assert order["total_amount"] == 90000.0

    status = await erp.get_order_status(order["order_no"])
    assert status["status"] == "pending_approval"

    await erp.approve_order(order["order_no"], "approved")
    assert (await erp.get_order_status(order["order_no"]))["status"] == "approved"

    with pytest.raises(ValueError, match="not found"):
        await erp.get_order_status("PO-NOPE")


async def test_budget_query(tools_env):
    from app.tools import erp

    budget = await erp.query_budget("技术部")
    assert budget["annual_budget"] == 500000.0
    assert budget["remaining"] == budget["annual_budget"] - budget["used_amount"]


async def test_registry_execute_erp(tools_env):
    from app.tools.registry import build_default_registry, execute_tool

    registry = build_default_registry()
    assert len(registry.list()) == 6

    result = await execute_tool(
        registry,
        "create_purchase_order",
        {"item": "打印机", "quantity": 1, "unit_price": 1200, "department": "行政部"},
        caller="agent",
    )
    assert result["ok"] is True
    assert result["data"]["status"] == "pending_approval"

    bad = await execute_tool(registry, "query_budget", {"department": "不存在的部门"})
    assert bad["ok"] is False
    assert bad["error"]["type"] == "ValueError"

    with pytest.raises(KeyError):
        await execute_tool(registry, "no_such_tool", {})


async def test_text2sql_readonly(tools_env):
    from app.tools.registry import build_default_registry, execute_tool

    registry = build_default_registry()
    result = await execute_tool(
        registry, "query_database", {"sql": "SELECT department, annual_budget FROM erp_budgets"}
    )
    assert result["ok"] is True
    assert result["data"]["row_count"] >= 4
    assert "LIMIT 100" in result["data"]["sql"]

    injected = await execute_tool(
        registry,
        "query_database",
        {"sql": "SELECT * FROM erp_orders; DROP TABLE erp_orders"},
    )
    assert injected["ok"] is False

    writes = await execute_tool(
        registry, "query_database", {"sql": "DELETE FROM erp_orders"}
    )
    assert writes["ok"] is False


async def test_sandbox_execution(tools_env):
    from app.tools.registry import build_default_registry, execute_tool

    registry = build_default_registry()
    result = await execute_tool(
        registry, "run_python", {"code": "print(21 * 2)"}
    )
    assert result["ok"] is True
    assert result["data"]["stdout"].strip() == "42"
    assert result["data"]["exit_code"] == 0


async def test_sandbox_timeout(tools_env):
    from app.tools import sandbox

    result = await sandbox.run_python("while True: pass", timeout_seconds=2)
    assert result.timed_out is True


async def test_tool_calls_audited(tools_env):
    from sqlalchemy import text as sql_text

    from app.db.mysql import get_engine

    engine = get_engine()
    async with engine.begin() as conn:
        rows = (
            await conn.execute(
                sql_text(
                    "SELECT tool, status FROM tool_calls ORDER BY id DESC LIMIT 10"
                )
            )
        ).fetchall()
    tools_used = {r[0] for r in rows}
    assert "create_purchase_order" in tools_used
    assert "query_database" in tools_used
    statuses = {r[1] for r in rows}
    assert statuses <= {"ok", "error"}
