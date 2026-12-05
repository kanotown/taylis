"""Review v0.1.105-main: an unlinked Google account stays unlinked (docs/SIGN_IN.md §5.4)

Revision ID: 0150
Revises: 0149
Create Date: 2026-12-05

- sso_link_exclusions: a Google account (`provider`, `subject`, the address it had) that its
  person or an administrator unlinked from them (DELETE /users/me/identities/{id}, DELETE
  /admin/users/{id}/identities/{identity_id}). An organisation's account used to be linked again
  by its address at its next sign-in (M48's rule), which undid the unlink; while a row is here it
  is not (`identity_not_linked`). An explicit link from 「ログイン方法」 or a recovery link removes
  it. Unique per (user, provider, subject).

Downgrade drops the table: the older server links such an account by its address again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0150"
down_revision: str | None = "0149"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sso_link_exclusions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("email", postgresql.CITEXT(), nullable=True),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "sso_link_exclusions_user_provider_subject_uniq",
        "sso_link_exclusions",
        ["user_id", "provider", "subject"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("sso_link_exclusions")
