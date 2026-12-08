"""agent run audit table

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0003"
down_revision: str = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_runs",
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, primary_key=True),
        sa.Column("thread_id", sa.String(64), nullable=False, unique=True),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("intent", sa.String(32), nullable=False, server_default=""),
        sa.Column("plan", mysql.JSON, nullable=False),
        sa.Column("steps_trace", mysql.JSON, nullable=False),
        sa.Column(
            "status",
            sa.Enum("succeeded", "failed", "needs_human", name="agent_run_status"),
            nullable=False,
        ),
        sa.Column("final_answer", sa.Text(), nullable=False),
        sa.Column("duration_ms", mysql.DECIMAL(10, 1), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_agent_runs_status", "agent_runs", ["status"])


def downgrade() -> None:
    op.drop_table("agent_runs")
