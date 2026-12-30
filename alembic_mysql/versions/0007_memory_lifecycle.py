"""为新记忆增加冲突键和 UTC 到期时间。"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.add_column("personal_memories", sa.Column("slot", sa.String(64)))
    op.add_column("personal_memories", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.create_index("uq_memory_slot", "personal_memories", ["owner", "slot"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_memory_slot", table_name="personal_memories")
    op.drop_column("personal_memories", "expires_at")
    op.drop_column("personal_memories", "slot")
