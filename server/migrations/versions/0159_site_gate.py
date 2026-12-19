"""外部サイトの門番 (M255, docs/SITE_GATE.md)

Revision ID: 0159
Revises: 0158
Create Date: 2026-12-19

- site_gate_settings: one row, the gate's switch, its address, the id its key is derived from
  (never the key), whether guests may read, and how long a sign-in lasts.
- sites: the guarded folders, each with its owner and whether it is open to everyone.

Downgrade drops both tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0159"
down_revision: str | None = "0158"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "site_gate_settings",
        sa.Column("singleton", sa.Boolean(), primary_key=True, server_default=sa.text("true")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("base_url", sa.String(200), nullable=True),
        sa.Column("key_id", sa.String(64), nullable=True),
        sa.Column("key_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("allow_guests", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("session_hours", sa.Integer(), nullable=False, server_default="24"),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.CheckConstraint("singleton", name="site_gate_settings_singleton"),
        sa.CheckConstraint("session_hours BETWEEN 1 AND 168", name="session_hours_range"),
    )
    op.create_table(
        "sites",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("folder", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "owner_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("public", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
    )
    op.create_index("ix_sites_owner_id", "sites", ["owner_id"])


def downgrade() -> None:
    op.drop_index("ix_sites_owner_id", table_name="sites")
    op.drop_table("sites")
    op.drop_table("site_gate_settings")
