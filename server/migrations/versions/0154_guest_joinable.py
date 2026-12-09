"""ゲストも参加できるチャンネル (M244, docs/SECURITY.md §3.1): channels.guest_joinable

Revision ID: 0154
Revises: 0153
Create Date: 2026-12-10

- channels.guest_joinable: an administrator or a manager opens a public channel to guests, who then
  find it in their channel browser and join it themselves (no preview before joining). Only public
  channels that are not someone's times; a channel made private or marked as a times loses it.

Downgrade drops it: the older server keeps guests out of channels they were not added to (those
who joined stay members).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0154"
down_revision: str | None = "0153"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "channels",
        sa.Column("guest_joinable", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("channels", "guest_joinable")
