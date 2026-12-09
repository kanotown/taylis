"""メンバーの定期のしごと (M241, docs/AI.md §15.14): a scheduled AI task's owner, the switch

Revision ID: 0153
Revises: 0152
Create Date: 2026-12-09

- ai_tasks.owner_id: the member who made the task from a channel's screen (they, the channel's
  owners and administrators manage it; it stops when they leave the channel). NULL = a task an
  administrator made in the admin screen, as every task before M241. Gone with the person.
- ai_tasks indexes on channel_id (a channel's list) and owner_id (3 per person).
- workspace_settings.ai_member_tasks_enabled: 「メンバーも定期のしごとを作れる」 (default on). Off:
  members' tasks are not planned and members cannot make or change them.

Downgrade drops them: the older server would run the members' tasks as administrators' ones (the
administrators see them in the admin screen and can delete them).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0153"
down_revision: str | None = "0152"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "ai_tasks",
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True
        ),
    )
    op.create_index("ai_tasks_channel_idx", "ai_tasks", ["channel_id"])
    op.create_index(
        "ai_tasks_owner_idx",
        "ai_tasks",
        ["owner_id"],
        postgresql_where=sa.text("owner_id IS NOT NULL"),
    )
    op.add_column(
        "workspace_settings",
        sa.Column(
            "ai_member_tasks_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
    )


def downgrade() -> None:
    op.drop_column("workspace_settings", "ai_member_tasks_enabled")
    op.drop_index("ai_tasks_owner_idx", table_name="ai_tasks")
    op.drop_index("ai_tasks_channel_idx", table_name="ai_tasks")
    op.drop_column("ai_tasks", "owner_id")
