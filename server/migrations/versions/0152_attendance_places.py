"""部屋ごとの在室 (M240, docs/PRESENCE.md §12): a place on the workspace's states, a home place

Revision ID: 0152
Revises: 0151
Create Date: 2026-12-06

- attendance_states.place: a short name of the room or campus a workspace state belongs to
  (「日立」「水戸」; at most 20 characters, NULL = none). The board above counts the people in the
  room per place when the in_room states have two places or more (§12.1 P2-P4). Personal states
  keep NULL.
- attendance_prefs: one row per person who chose their usual room (`home_place`, a place's name or
  NULL); the other places' states go after the rest of their buttons (P5). Gone with the person.

Downgrade drops both: the older server counts the total only and keeps the administrator's order
of the buttons (what an older client does anyway, P6).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0152"
down_revision: str | None = "0151"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("attendance_states", sa.Column("place", sa.String(20), nullable=True))
    op.create_table(
        "attendance_prefs",
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("home_place", sa.String(20), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def downgrade() -> None:
    op.drop_table("attendance_prefs")
    op.drop_column("attendance_states", "place")
