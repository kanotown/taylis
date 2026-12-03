"""「AI に聞く」 also over wiki pages and drive files (M202)

Revision ID: 0138
Revises: 0137
Create Date: 2026-12-03

docs/AI.md §17: `ai_runs.doc_sources` (jsonb), the numbered pages and drive files sent with a
question, beside `sources` (its messages), whose shape stays as it was so older apps keep reading
it. Downgrade drops the column: the answers' [n] for pages and files are then plain text.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0138"
down_revision: str | None = "0137"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "ai_runs",
        sa.Column("doc_sources", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("ai_runs", "doc_sources")
