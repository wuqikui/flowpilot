"""Tools API: list tools and execute them (the future agent Executor funnel)."""

from fastapi import APIRouter, HTTPException

from app.tools.registry import build_default_registry, execute_tool

router = APIRouter(prefix="/tools", tags=["tools"])

# Module-level registry: tool set is static; handlers are stateless.
_registry = build_default_registry()


@router.get("")
async def list_tools() -> list[dict]:
    return _registry.list()


@router.post("/{tool_name}/execute")
async def execute(tool_name: str, body: dict | None = None) -> dict:
    try:
        return await execute_tool(_registry, tool_name, body or {}, caller="api")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
