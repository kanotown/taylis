"""チャンネルの統合 (M245, docs/MEMBERSHIP.md §7): channels.merged_into_id

Revision ID: 0155
Revises: 0154
Create Date: 2026-12-13

- channels.merged_into_id: the channel an administrator merged this one into (its members, guests
  too, were added there; this one was archived with its history kept). The clients show 「#A に統合
  されました」 with a way there. Cleared when the channel is unarchived; NULL when the target goes.

Downgrade drops it: the merged channels stay archived (their history and the lines say where).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0155"
down_revision: str | None = "0154"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "channels",
        sa.Column(
            "merged_into_id",
            sa.Uuid(),
            sa.ForeignKey("channels.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("channels", "merged_into_id")
