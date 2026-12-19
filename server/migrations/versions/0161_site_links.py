"""外部サイトの共有リンク (M256, docs/SITE_GATE.md §11)

Revision ID: 0161
Revises: 0160
Create Date: 2026-12-19

- site_links: a site's share links (who each is for, when it expires). The links themselves are
  not stored: each is its row's id signed with the gate's key.

Downgrade drops the table (every share link stops working).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0161"
down_revision: str | None = "0160"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "site_links",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "site_id", sa.Uuid(), sa.ForeignKey("sites.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("label", sa.String(60), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
    )
    op.create_index("ix_site_links_site_id", "site_links", ["site_id"])


def downgrade() -> None:
    op.drop_index("ix_site_links_site_id", table_name="site_links")
    op.drop_table("site_links")
