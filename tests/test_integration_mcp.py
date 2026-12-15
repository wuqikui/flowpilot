"""MCP server integration test: start the stdio server as a subprocess and
call tools through the official MCP client — proving external MCP hosts
(Claude Desktop, Cursor, agents) can use FlowPilot tools directly."""

import socket
import sys

import pytest

pytestmark = pytest.mark.integration


def _mysql_up() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 3306), timeout=1):
            return True
    except OSError:
        return False


@pytest.fixture(scope="module", autouse=True)
async def mcp_env():
    if not _mysql_up():
        pytest.skip("mysql not running")
    from app.core.config import get_settings
    from app.db.mysql import close_engine, reset_engine
    from app.tools import erp

    get_settings.cache_clear()
    reset_engine()
    await erp.seed_budgets()
    yield
    await close_engine()


async def test_mcp_server_roundtrip(mcp_env):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server.server"],
        cwd=".",
        env={"FLOWPILOT_ENABLE_MCP_PYTHON": "1"},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            assert {
                "create_purchase_order",
                "get_order_status",
                "list_orders",
                "query_budget",
                "query_database",
                "run_python",
            } <= names

            budget = await session.call_tool("query_budget", {"department": "市场部"})
            assert budget.is_error is not True
            assert "annual_budget" in budget.content[0].text

            order = await session.call_tool(
                "create_purchase_order",
                {
                    "item": "会议平板",
                    "quantity": 1,
                    "unit_price": 8999,
                    "department": "市场部",
                },
            )
            assert order.is_error is not True
            assert "order_no" in order.content[0].text

            code = await session.call_tool("run_python", {"code": "print('mcp-ok')"})
            assert "mcp-ok" in code.content[0].text
