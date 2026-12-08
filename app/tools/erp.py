"""Simulated ERP service: orders + budgets backed by MySQL.

Stands in for a real enterprise OA/ERP system so the tool layer (and later the
agents) can demo business-process integration end to end.
"""

import secrets
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import delete, desc, select, update

from app.core.logging import get_logger
from app.db.mysql import get_session_factory
from app.db.ops_models import ErpBudget, ErpOrder

logger = get_logger(__name__)

VALID_ORDER_STATUS = {"pending_approval", "approved", "rejected", "fulfilled"}


def _gen_order_no() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    return f"PO-{stamp}-{secrets.token_hex(3).upper()}"


async def seed_budgets() -> None:
    """Idempotently provision demo budget data."""
    demo = [
        ("技术部", Decimal("500000"), Decimal("182000")),
        ("市场部", Decimal("300000"), Decimal("96500")),
        ("行政部", Decimal("200000"), Decimal("41200")),
        ("财务部", Decimal("150000"), Decimal("22800")),
    ]
    factory = get_session_factory()
    async with factory() as session:
        for dept, budget, used in demo:
            exists = (
                await session.execute(select(ErpBudget).where(ErpBudget.department == dept))
            ).scalar_one_or_none()
            if exists is None:
                session.add(ErpBudget(department=dept, annual_budget=budget, used_amount=used))
        await session.commit()
    logger.info("erp_budgets_seeded", count=len(demo))


async def create_order(
    item: str, quantity: int, unit_price: float, department: str, created_by: str = "agent"
) -> dict:
    if quantity <= 0:
        raise ValueError("quantity must be positive")
    if unit_price < 0:
        raise ValueError("unit_price must be non-negative")
    total = Decimal(str(unit_price)) * quantity
    order = ErpOrder(
        order_no=_gen_order_no(),
        item=item.strip(),
        quantity=quantity,
        unit_price=Decimal(str(unit_price)),
        total_amount=total,
        department=department.strip(),
        created_by=created_by,
    )
    factory = get_session_factory()
    async with factory() as session:
        session.add(order)
        await session.commit()
        logger.info("erp_order_created", order_no=order.order_no, total=str(total))
        return {
            "order_no": order.order_no,
            "item": order.item,
            "quantity": quantity,
            "unit_price": float(order.unit_price),
            "total_amount": float(total),
            "department": order.department,
            "status": order.status,
        }


async def get_order_status(order_no: str) -> dict:
    factory = get_session_factory()
    async with factory() as session:
        order = (
            await session.execute(select(ErpOrder).where(ErpOrder.order_no == order_no))
        ).scalar_one_or_none()
    if order is None:
        raise ValueError(f"order {order_no} not found")
    return {
        "order_no": order.order_no,
        "item": order.item,
        "quantity": order.quantity,
        "total_amount": float(order.total_amount),
        "department": order.department,
        "status": order.status,
        "created_at": order.created_at.isoformat() if order.created_at else None,
    }


async def list_orders(
    department: str | None = None, status: str | None = None, limit: int = 20
) -> list[dict]:
    if status is not None and status not in VALID_ORDER_STATUS:
        raise ValueError(f"invalid status {status!r}")
    limit = max(1, min(limit, 100))
    factory = get_session_factory()
    async with factory() as session:
        stmt = select(ErpOrder).order_by(desc(ErpOrder.id)).limit(limit)
        if department:
            stmt = stmt.where(ErpOrder.department == department)
        if status:
            stmt = stmt.where(ErpOrder.status == status)
        rows = (await session.scalars(stmt)).all()
    return [
        {
            "order_no": r.order_no,
            "item": r.item,
            "quantity": r.quantity,
            "total_amount": float(r.total_amount),
            "department": r.department,
            "status": r.status,
        }
        for r in rows
    ]


async def query_budget(department: str) -> dict:
    factory = get_session_factory()
    async with factory() as session:
        budget = (
            await session.execute(select(ErpBudget).where(ErpBudget.department == department))
        ).scalar_one_or_none()
    if budget is None:
        raise ValueError(f"no budget record for department {department!r}")
    remaining = budget.annual_budget - budget.used_amount
    return {
        "department": budget.department,
        "fiscal_year": budget.fiscal_year,
        "annual_budget": float(budget.annual_budget),
        "used_amount": float(budget.used_amount),
        "remaining": float(remaining),
    }


async def approve_order(order_no: str, decision: str) -> dict:
    """Simulate the human approval step (will be driven by HITL flow in R6)."""
    if decision not in {"approved", "rejected"}:
        raise ValueError("decision must be 'approved' or 'rejected'")
    factory = get_session_factory()
    async with factory() as session:
        result = await session.execute(
            update(ErpOrder).where(ErpOrder.order_no == order_no).values(status=decision)
        )
        await session.commit()
    if result.rowcount == 0:
        raise ValueError(f"order {order_no} not found")
    return {"order_no": order_no, "status": decision}


async def wipe_all() -> None:
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(delete(ErpOrder))
        await session.commit()
