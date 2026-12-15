"""Simulated ERP REST API (stand-in for a real enterprise OA/ERP system)."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.tools import erp

router = APIRouter(prefix="/erp", tags=["erp"])


class OrderRequest(BaseModel):
    item: str = Field(min_length=1, max_length=255)
    quantity: int = Field(strict=True, gt=0, le=2147483647)
    unit_price: float = Field(strict=True, ge=0, allow_inf_nan=False)
    department: str = Field(min_length=1, max_length=64)
    created_by: str = Field("api", min_length=1, max_length=64)


@router.post("/orders")
async def create_order(body: OrderRequest) -> dict:
    try:
        return await erp.create_order(**body.model_dump())
    except ValueError as exc:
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
        return await erp.approve_order(order_no, decision=str(body.get("decision", "")))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/budgets/{department}")
async def get_budget(department: str) -> dict:
    try:
        return await erp.query_budget(department)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
