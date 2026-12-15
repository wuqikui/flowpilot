"""Tools API: list tools and execute them (the future agent Executor funnel)."""

from fastapi import APIRouter, HTTPException

from app.tools.registry import build_default_registry, execute_tool

router = APIRouter(prefix="/tools", tags=["tools"])

# Module-level registry: tool set is static; handlers are stateless.
_registry = build_default_registry()
# No arbitrary programs or SQL over the unauthenticated demo API.
_HTTP_TOOLS = {"create_purchase_order", "get_order_status", "list_orders", "query_budget"}


@router.get("")
async def list_tools() -> list[dict]:
    return [tool for tool in _registry.list() if tool["name"] in _HTTP_TOOLS]


@router.post("/{tool_name}/execute")
async def execute(tool_name: str, body: dict | None = None) -> dict:
    if tool_name not in _HTTP_TOOLS:
        raise HTTPException(status_code=404, detail="tool unavailable")
    return await execute_tool(_registry, tool_name, body or {}, caller="api")
