"""旧版本随当前记忆一起删除。"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade() -> None:
    op.add_column("personal_memories", sa.Column("revisions", sa.JSON()))


def downgrade() -> None:
    op.drop_column("personal_memories", "revisions")
