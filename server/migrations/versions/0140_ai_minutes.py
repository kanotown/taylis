"""AI minutes of a recorded meeting (M208)

Revision ID: 0140
Revises: 0138
Create Date: 2026-12-03

docs/RECORDING.md §2, §4: `ai_runs.kind` gains 'minutes' (an AI bot summarises the transcript
attached to a message and replies in that message's thread), and `ai_runs.attachment_id` records
the `.md` / `.txt` file it read (SET NULL when the attachment row is purged). Downgrade drops the
minutes runs (their cost goes with them) and the column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0140"
down_revision: str | None = "0138"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("kind_values", "ai_runs", type_="check")
    op.create_check_constraint(
        "kind_values",
        "ai_runs",
        "kind IN ('mention', 'summary', 'ask', 'paper_digest', 'minutes')",
    )
    op.add_column(
        "ai_runs",
        sa.Column(
            "attachment_id",
            sa.Uuid(),
            sa.ForeignKey("attachments.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    # The attachment GC deletes rows: their runs are found without a scan.
    op.create_index(
        "ai_runs_attachment_idx",
        "ai_runs",
        ["attachment_id"],
        postgresql_where=sa.text("attachment_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute("DELETE FROM ai_runs WHERE kind = 'minutes'")
    op.drop_index("ai_runs_attachment_idx", table_name="ai_runs")
    op.drop_column("ai_runs", "attachment_id")
    op.drop_constraint("kind_values", "ai_runs", type_="check")
    op.create_check_constraint(
        "kind_values", "ai_runs", "kind IN ('mention', 'summary', 'ask', 'paper_digest')"
    )
