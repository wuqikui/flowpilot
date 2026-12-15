"""FlowPilot MCP tool server (stdio transport).

Exposes the same tool set as the in-app registry over the Model Context
Protocol, so any MCP host (Claude Desktop, Cursor, our own agents in R5) can
call ERP / database / sandbox tools. Run with:

    python -m mcp_server.server
"""

import os
import sys

import structlog
from mcp.server.mcpserver import MCPServer

# stdout belongs exclusively to the stdio protocol.
structlog.configure(logger_factory=structlog.PrintLoggerFactory(sys.stderr))

from app.tools.registry import build_default_registry, execute_tool  # noqa: E402

mcp = MCPServer("flowpilot-tools")
_registry = build_default_registry()


async def _call(name: str, **args) -> dict:
    result = await execute_tool(_registry, name, args, caller="mcp")
    if not result["ok"]:
        raise ValueError(result["error"]["message"])
    return result["data"]


@mcp.tool()
async def create_purchase_order(
    item: str, quantity: int, unit_price: float, department: str
) -> dict:
    """在模拟 ERP 中创建采购申请单，返回订单号与金额（状态 pending_approval）。"""
    return await _call(
        "create_purchase_order",
        item=item,
        quantity=quantity,
        unit_price=unit_price,
        department=department,
    )


@mcp.tool()
async def get_order_status(order_no: str) -> dict:
    """按订单号查询 ERP 采购单状态。"""
    return await _call("get_order_status", order_no=order_no)


@mcp.tool()
async def list_orders(
    department: str | None = None, status: str | None = None, limit: int = 20
) -> dict:
    """按部门/状态列出最近的 ERP 采购单。"""
    return await _call("list_orders", department=department, status=status, limit=limit)


@mcp.tool()
async def query_budget(department: str) -> dict:
    """查询部门年度预算及剩余额度。"""
    return await _call("query_budget", department=department)


@mcp.tool()
async def query_database(sql: str) -> dict:
    """对业务库执行只读 SQL（仅 SELECT/WITH，自动追加 LIMIT）。"""
    return await _call("query_database", sql=sql)


async def run_python(code: str) -> dict:
    """在本机执行受信任的 Python 代码（独立进程、超时、输出截断）。"""
    return await _call("run_python", code=code)


if os.getenv("FLOWPILOT_ENABLE_MCP_PYTHON") == "1":
    mcp.tool()(run_python)


if __name__ == "__main__":
    mcp.run(transport="stdio")
