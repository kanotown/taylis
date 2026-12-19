"""AI のしごと：自然言語で頼む (M252, docs/AI.md §18)

Revision ID: 0158
Revises: 0157
Create Date: 2026-12-19

- ai_tasks.kind gains 'job': anyone's request in their own words (instructions), run by an AI bot
  with the connector's tools at the schedule, its result posted to the maker's DM with the bot or
  to a channel. A job always has its maker (owner_id).
- ai_tasks.can_write: a job may make tasks, events and reminders (off unless the maker allows it).
- ai_task_runs.actions / tool_calls: what a job's run made (or a preview would have made) and how
  many tools it used.
- ai_runs.kind gains 'job' (the model run of a job's run).

Downgrade deletes the jobs (and their runs) and drops the columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0158"
down_revision: str | None = "0157"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RUN_KINDS = "'mention', 'summary', 'ask', 'paper_digest', 'minutes'"


def upgrade() -> None:
    op.drop_constraint("kind_values", "ai_tasks", type_="check")
    op.create_check_constraint("kind_values", "ai_tasks", "kind IN ('paper_digest', 'job')")
    op.create_check_constraint("job_owner", "ai_tasks", "kind <> 'job' OR owner_id IS NOT NULL")
    op.add_column(
        "ai_tasks",
        sa.Column("can_write", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "ai_task_runs",
        sa.Column("actions", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "ai_task_runs",
        sa.Column("tool_calls", sa.Integer(), nullable=False, server_default="0"),
    )
    op.drop_constraint("kind_values", "ai_runs", type_="check")
    op.create_check_constraint("kind_values", "ai_runs", f"kind IN ({_RUN_KINDS}, 'job')")


def downgrade() -> None:
    op.execute("DELETE FROM ai_runs WHERE kind = 'job'")
    op.drop_constraint("kind_values", "ai_runs", type_="check")
    op.create_check_constraint("kind_values", "ai_runs", f"kind IN ({_RUN_KINDS})")
    op.execute("DELETE FROM ai_tasks WHERE kind = 'job'")
    op.drop_column("ai_task_runs", "tool_calls")
    op.drop_column("ai_task_runs", "actions")
    op.drop_column("ai_tasks", "can_write")
    op.drop_constraint("job_owner", "ai_tasks", type_="check")
    op.drop_constraint("kind_values", "ai_tasks", type_="check")
    op.create_check_constraint("kind_values", "ai_tasks", "kind IN ('paper_digest')")
