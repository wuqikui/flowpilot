"""SQLAlchemy models for the simulated ERP and tool-call audit (MySQL)."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Enum,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class OpsBase(DeclarativeBase):
    pass


class ErpOrder(OpsBase):
    """Purchase order in the simulated ERP system."""

    __tablename__ = "erp_orders"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_no: Mapped[str] = mapped_column(String(32), unique=True)
    item: Mapped[str] = mapped_column(String(255))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    department: Mapped[str] = mapped_column(String(64), index=True)
    # pending_approval | approved | rejected | fulfilled
    status: Mapped[str] = mapped_column(String(32), default="pending_approval")
    created_by: Mapped[str] = mapped_column(String(64), default="agent")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ErpBudget(OpsBase):
    """Annual budget per department (simulated finance data for Text2SQL)."""

    __tablename__ = "erp_budgets"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    department: Mapped[str] = mapped_column(String(64), unique=True)
    annual_budget: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    used_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    fiscal_year: Mapped[int] = mapped_column(Integer, default=2026)


class ToolCall(OpsBase):
    """Audit record of every tool execution (observability requirement)."""

    __tablename__ = "tool_calls"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tool: Mapped[str] = mapped_column(String(64), index=True)
    caller: Mapped[str] = mapped_column(String(32), default="api")  # api|agent|mcp
    args: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    # ok | error
    status: Mapped[str] = mapped_column(Enum("ok", "error", name="tool_status"), default="ok")
    duration_ms: Mapped[float] = mapped_column(Numeric(10, 1), default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_tool_calls_tool_created", "tool", "created_at"),)


class ApprovalRequest(OpsBase):
    """A human-approval gate raised by the agent (HITL budget interrupt)."""

    __tablename__ = "approval_requests"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    thread_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    query: Mapped[str] = mapped_column(Text)
    item: Mapped[str] = mapped_column(String(255), default="")
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    unit_price: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    total_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    budget_remaining: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    department: Mapped[str] = mapped_column(String(64), default="")
    # pending | approved | rejected
    status: Mapped[str] = mapped_column(
        Enum("pending", "approved", "rejected", name="approval_status"), default="pending"
    )
    decided_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_approval_requests_status", "status"),)


class AgentRun(OpsBase):
    """Audit record of one full agent graph execution."""

    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    thread_id: Mapped[str] = mapped_column(String(64), unique=True)
    query: Mapped[str] = mapped_column(Text)
    intent: Mapped[str] = mapped_column(String(32), default="")
    plan: Mapped[dict] = mapped_column(JSON, default=dict)
    steps_trace: Mapped[dict] = mapped_column(JSON, default=list)
    # succeeded | failed | needs_human
    status: Mapped[str] = mapped_column(
        Enum("succeeded", "failed", "needs_human", "running", name="agent_run_status")
    )
    final_answer: Mapped[str] = mapped_column(Text)
    duration_ms: Mapped[float] = mapped_column(Numeric(10, 1), default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_agent_runs_status", "status"),)
