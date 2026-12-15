"""Tool registry and audited executor.

Every tool is (name, description, JSON-schema-ish params, async handler).
``execute_tool`` is the single funnel: validates the tool exists, runs it,
writes an audit row (tool_calls) — this is the observability trail the JDs
explicitly ask for (工具调用记录) and what R5's agent Executor will call.
"""

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text as sql_text

from app.core.logging import get_logger
from app.db.mysql import get_session_factory
from app.db.ops_models import ToolCall

logger = get_logger(__name__)


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict = field(default_factory=dict)  # JSON-schema-like, for LLM later
    handler: Callable[..., Awaitable[dict]] | None = None


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"tool {spec.name!r} already registered")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec:
        spec = self._tools.get(name)
        if spec is None:
            raise KeyError(f"unknown tool {name!r}")
        return spec

    def list(self) -> list[dict]:
        return [
            {"name": s.name, "description": s.description, "parameters": s.parameters}
            for s in self._tools.values()
        ]

    def __contains__(self, name: str) -> bool:
        return name in self._tools


async def _audit(
    tool: str, caller: str, args: dict, result: dict, status: str, duration_ms: float
) -> None:
    try:
        factory = get_session_factory()
        async with factory() as session:
            session.add(
                ToolCall(
                    tool=tool,
                    caller=caller,
                    args=args,
                    result=result,
                    status=status,
                    duration_ms=round(duration_ms, 1),
                )
            )
            await session.commit()
    except Exception as exc:  # noqa: BLE001 - audit must never break the call
        logger.warning("tool_audit_failed", tool=tool, error=str(exc))


async def execute_tool(
    registry: ToolRegistry,
    name: str,
    args: dict[str, Any] | None = None,
    *,
    caller: str = "api",
) -> dict:
    """Run a tool by name with audit. Never raises for tool-level failures —
    returns {ok, data|error} so callers (LLM agents later) always get JSON."""
    spec = registry.get(name)  # KeyError -> caller handles unknown-tool case
    args = args or {}
    started = time.perf_counter()
    try:
        data = await spec.handler(**args)
        duration = (time.perf_counter() - started) * 1000
        await _audit(name, caller, args, {"data": data}, "ok", duration)
        logger.info("tool_executed", tool=name, caller=caller, duration_ms=round(duration, 1))
        return {"ok": True, "data": data}
    except Exception as exc:  # noqa: BLE001 - tool errors become JSON results
        duration = (time.perf_counter() - started) * 1000
        error = {"type": type(exc).__name__, "message": str(exc)}
        await _audit(name, caller, args, {"error": error}, "error", duration)
        logger.warning("tool_failed", tool=name, caller=caller, error=str(exc))
        return {"ok": False, "error": error}


def _jsonable(value):  # noqa: ANN001 - Decimal/datetime -> float/str
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


async def _get_order_status(order_no: str) -> dict:
    from app.tools import erp

    return await erp.get_order_status(order_no)


async def _list_orders(
    department: str | None = None, status: str | None = None, limit: int = 20
) -> dict:
    from app.tools import erp

    return {"orders": await erp.list_orders(department=department, status=status, limit=limit)}


async def _query_budget(department: str) -> dict:
    from app.tools import erp

    return await erp.query_budget(department)


async def _query_database(sql: str) -> dict:
    from app.tools import sql_guard

    statement = sql_guard.enforce_limit(sql_guard.validate_readonly_sql(sql))
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(sql_text("START TRANSACTION READ ONLY"))
        result = await session.execute(sql_text(statement))
        columns = list(result.keys())
        rows = [dict(zip(columns, map(_jsonable, row), strict=True)) for row in result.fetchall()]
    return {"columns": columns, "rows": rows, "row_count": len(rows), "sql": statement}


async def _run_python(code: str) -> dict:
    from app.tools import sandbox

    result = await sandbox.run_python(code)
    return {
        "exit_code": result.exit_code,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "timed_out": result.timed_out,
        "truncated": result.truncated,
    }


def build_default_registry(*, preapproved: bool = False) -> ToolRegistry:
    """Registry with the built-in FlowPilot tools (ERP / Text2SQL / sandbox)."""
    registry = ToolRegistry()

    async def create_purchase_order(
        item: str, quantity: int, unit_price: float, department: str
    ) -> dict:
        from app.tools import erp

        return await erp.create_order(
            item, quantity, unit_price, department, preapproved=preapproved
        )

    registry.register(
        ToolSpec(
            name="create_purchase_order",
            description="在模拟 ERP 中创建采购申请单，返回订单号与金额（状态 pending_approval）",
            parameters={
                "type": "object",
                "properties": {
                    "item": {"type": "string", "description": "采购物品"},
                    "quantity": {"type": "integer", "minimum": 1},
                    "unit_price": {"type": "number", "minimum": 0},
                    "department": {"type": "string"},
                },
                "required": ["item", "quantity", "unit_price", "department"],
            },
            handler=create_purchase_order,
        )
    )
    registry.register(
        ToolSpec(
            name="get_order_status",
            description="按订单号查询 ERP 采购单状态",
            parameters={
                "type": "object",
                "properties": {"order_no": {"type": "string"}},
                "required": ["order_no"],
            },
            handler=_get_order_status,
        )
    )
    registry.register(
        ToolSpec(
            name="list_orders",
            description="按部门/状态列出最近的 ERP 采购单",
            parameters={
                "type": "object",
                "properties": {
                    "department": {"type": "string"},
                    "status": {
                        "type": "string",
                        "enum": ["pending_approval", "approved", "rejected", "fulfilled"],
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                },
            },
            handler=_list_orders,
        )
    )
    registry.register(
        ToolSpec(
            name="query_budget",
            description="查询部门年度预算及剩余额度",
            parameters={
                "type": "object",
                "properties": {"department": {"type": "string"}},
                "required": ["department"],
            },
            handler=_query_budget,
        )
    )
    registry.register(
        ToolSpec(
            name="query_database",
            description="对业务库执行只读 SQL（仅 SELECT/WITH，自动追加 LIMIT），"
            "可查 erp_orders/erp_budgets",
            parameters={
                "type": "object",
                "properties": {"sql": {"type": "string"}},
                "required": ["sql"],
            },
            handler=_query_database,
        )
    )
    registry.register(
        ToolSpec(
            name="run_python",
            description="在受限沙箱中执行 Python 代码（独立进程、超时、输出截断），"
            "返回 stdout/stderr/exit_code",
            parameters={
                "type": "object",
                "properties": {"code": {"type": "string"}},
                "required": ["code"],
            },
            handler=_run_python,
        )
    )
    return registry
