"""simulated ERP tables and tool-call audit

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0002"
down_revision: str = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "erp_orders",
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, primary_key=True),
        sa.Column("order_no", sa.String(32), nullable=False, unique=True),
        sa.Column("item", sa.String(255), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", mysql.DECIMAL(12, 2), nullable=False),
        sa.Column("total_amount", mysql.DECIMAL(14, 2), nullable=False),
        sa.Column("department", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending_approval"),
        sa.Column("created_by", sa.String(64), nullable=False, server_default="agent"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_erp_orders_department", "erp_orders", ["department"])

    op.create_table(
        "erp_budgets",
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, primary_key=True),
        sa.Column("department", sa.String(64), nullable=False, unique=True),
        sa.Column("annual_budget", mysql.DECIMAL(14, 2), nullable=False),
        sa.Column("used_amount", mysql.DECIMAL(14, 2), nullable=False, server_default="0"),
        sa.Column("fiscal_year", sa.Integer(), nullable=False, server_default="2026"),
    )

    op.create_table(
        "tool_calls",
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, primary_key=True),
        sa.Column("tool", sa.String(64), nullable=False),
        sa.Column("caller", sa.String(32), nullable=False, server_default="api"),
        sa.Column("args", mysql.JSON, nullable=False),
        sa.Column("result", mysql.JSON, nullable=False),
        sa.Column("status", sa.Enum("ok", "error", name="tool_status"), nullable=False, server_default="ok"),
        sa.Column("duration_ms", mysql.DECIMAL(10, 1), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_tool_calls_tool_created", "tool_calls", ["tool", "created_at"])


def downgrade() -> None:
    op.drop_table("tool_calls")
    op.drop_table("erp_budgets")
    op.drop_table("erp_orders")
