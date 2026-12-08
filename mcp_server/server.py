"""FlowPilot MCP tool server (stdio transport).

Exposes the same tool set as the in-app registry over the Model Context
Protocol, so any MCP host (Claude Desktop, Cursor, our own agents in R5) can
call ERP / database / sandbox tools. Run with:

    python -m mcp_server.server
"""

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("flowpilot-tools")


@mcp.tool()
async def create_purchase_order(
    item: str, quantity: int, unit_price: float, department: str
) -> dict:
    """在模拟 ERP 中创建采购申请单，返回订单号与金额（状态 pending_approval）。"""
    from app.tools.registry import _create_purchase_order

    return await _create_purchase_order(
        item=item, quantity=quantity, unit_price=unit_price, department=department
    )


@mcp.tool()
async def get_order_status(order_no: str) -> dict:
    """按订单号查询 ERP 采购单状态。"""
    from app.tools.registry import _get_order_status

    return await _get_order_status(order_no)


@mcp.tool()
async def list_orders(
    department: str | None = None, status: str | None = None, limit: int = 20
) -> dict:
    """按部门/状态列出最近的 ERP 采购单。"""
    from app.tools.registry import _list_orders

    return await _list_orders(department=department, status=status, limit=limit)


@mcp.tool()
async def query_budget(department: str) -> dict:
    """查询部门年度预算及剩余额度。"""
    from app.tools.registry import _query_budget

    return await _query_budget(department)


@mcp.tool()
async def query_database(sql: str) -> dict:
    """对业务库执行只读 SQL（仅 SELECT/WITH，自动追加 LIMIT）。"""
    from app.tools.registry import _query_database

    return await _query_database(sql)


@mcp.tool()
async def run_python(code: str) -> dict:
    """在受限沙箱中执行 Python 代码（独立进程、超时、输出截断）。"""
    from app.tools.registry import _run_python

    return await _run_python(code)


if __name__ == "__main__":
    mcp.run(transport="stdio")
