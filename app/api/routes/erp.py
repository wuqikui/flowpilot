"""Simulated ERP REST API (stand-in for a real enterprise OA/ERP system)."""

from fastapi import APIRouter, HTTPException

from app.tools import erp

router = APIRouter(prefix="/erp", tags=["erp"])


@router.post("/orders")
async def create_order(body: dict) -> dict:
    try:
        return await erp.create_order(
            item=body["item"],
            quantity=int(body["quantity"]),
            unit_price=float(body["unit_price"]),
            department=body["department"],
            created_by=body.get("created_by", "api"),
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/orders")
async def list_orders(
    department: str | None = None, status: str | None = None, limit: int = 20
) -> list[dict]:
    try:
        return await erp.list_orders(department=department, status=status, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/orders/{order_no}")
async def get_order(order_no: str) -> dict:
    try:
        return await erp.get_order_status(order_no)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/orders/{order_no}/approval")
async def approve_order(order_no: str, body: dict) -> dict:
    try:
        return await erp.approve_order(order_no, decision=body.get("decision", ""))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/budgets/{department}")
async def get_budget(department: str) -> dict:
    try:
        return await erp.query_budget(department)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
