"""AI の定期のしごとを、投稿せずにデータベースにだけ足す (M250, docs/AI.md §15.16)

Revision ID: 0157
Revises: 0156
Create Date: 2026-12-18

- ai_tasks.post_to_channel: false for a task that only adds its papers to its database (M248's
  database_id, required then), posting nothing in its channel. The channel stays the task's home
  (who may see and manage it, 見つけた times).

Downgrade drops it: such tasks post again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0157"
down_revision: str | None = "0156"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "ai_tasks",
        sa.Column("post_to_channel", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    op.drop_column("ai_tasks", "post_to_channel")
