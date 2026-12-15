"""Reserve a thread before executing its side effects."""

from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE agent_runs MODIFY status "
        "ENUM('succeeded','failed','needs_human','running') NOT NULL"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE agent_runs MODIFY status "
        "ENUM('succeeded','failed','needs_human') NOT NULL"
    )
