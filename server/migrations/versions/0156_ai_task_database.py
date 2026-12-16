"""AI の定期のしごとの論文をデータベースにも足す (M248, docs/AI.md §15.15)

Revision ID: 0156
Revises: 0155
Create Date: 2026-12-17

- ai_tasks.database_id: a database of the Docs (a wiki page of kind database) the task's posted
  papers also go to, one row each, made by the task's maker. NULL when the database goes.
- ai_task_runs.database_state (pending | done | failed): whether the run's rows were written;
  database_rows: what to write (kept from before the post until written, J-STAGE's never);
  database_added / database_merged: rows made / existing rows the channel was added to;
  database_error: why it failed, or how many rows could not be written.

Downgrade drops them: the rows already written stay in the database.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0156"
down_revision: str | None = "0155"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "ai_tasks",
        sa.Column(
            "database_id",
            sa.Uuid(),
            sa.ForeignKey("wiki_pages.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column("ai_task_runs", sa.Column("database_state", sa.String(16), nullable=True))
    op.add_column(
        "ai_task_runs",
        sa.Column("database_rows", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("ai_task_runs", sa.Column("database_added", sa.Integer(), nullable=True))
    op.add_column("ai_task_runs", sa.Column("database_merged", sa.Integer(), nullable=True))
    op.add_column("ai_task_runs", sa.Column("database_error", sa.Text(), nullable=True))
    op.create_check_constraint(
        "database_state_values",
        "ai_task_runs",
        "database_state IN ('pending', 'done', 'failed')",
    )
    op.create_index(
        "ai_task_runs_database_pending_idx",
        "ai_task_runs",
        ["finished_at"],
        postgresql_where=sa.text("database_state = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index("ai_task_runs_database_pending_idx", table_name="ai_task_runs")
    op.drop_constraint("database_state_values", "ai_task_runs", type_="check")
    for column in (
        "database_error",
        "database_merged",
        "database_added",
        "database_rows",
        "database_state",
    ):
        op.drop_column("ai_task_runs", column)
    op.drop_column("ai_tasks", "database_id")
