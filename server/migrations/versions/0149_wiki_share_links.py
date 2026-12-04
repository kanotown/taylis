"""Docs pages' public links 「リンクで公開」 (M236, docs/WIKI.md §34.3-17, §34.25)

Revision ID: 0149
Revises: 0148
Create Date: 2026-12-04

- wiki_share_links: a link that shows one page (and, with `subtree`, the pages below it that its
  creator has full access to) to anyone holding its token, read only. Only the SHA-256 of the
  token is kept (the token, `p.` and 43 base64url characters, is shown once); an optional
  Argon2id password; an expiry; revocation; a note (who it is for). Whether it works is decided on
  every request (app/modules/wiki/shares.py link_state): the workspace's switch, not revoked or
  expired, the page a live page (not a database, a row or a template) and its creator an active
  person with full access to it now.
- wiki_share_events: how the public side used a link (open, password_failed, refused), kept 180
  days (WIKI_SHARE_EVENTS_DAYS).
- workspace_settings: the administrator's switch for the links, the longest expiry (NULL: links
  without one allowed) and whether a password is required, like the drive's (M163).

Downgrade drops the tables and the columns (every link with them).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0149"
down_revision: str | None = "0147"  # DEV: 0148 in the final commit
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "wiki_share_links",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "page_id",
            sa.Uuid(),
            sa.ForeignKey("wiki_pages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text()),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("subtree", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("note", sa.String(80)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_by", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.execute(
        "CREATE INDEX wiki_share_links_page_idx ON wiki_share_links (page_id) "
        "WHERE revoked_at IS NULL"
    )
    op.create_index("wiki_share_links_created_by_idx", "wiki_share_links", ["created_by"])
    op.create_table(
        "wiki_share_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "link_id",
            sa.Uuid(),
            sa.ForeignKey("wiki_share_links.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("page_id", sa.Uuid()),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("ip", postgresql.INET()),
        sa.Column("user_agent", sa.String(200)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("kind IN ('open', 'password_failed', 'refused')", name="kind_values"),
    )
    op.create_index("wiki_share_events_link_idx", "wiki_share_events", ["link_id", "created_at"])
    op.create_index("wiki_share_events_created_idx", "wiki_share_events", ["created_at"])
    op.add_column(
        "workspace_settings",
        sa.Column("wiki_links_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "workspace_settings",
        sa.Column("wiki_link_max_days", sa.Integer(), server_default="90"),
    )
    op.add_column(
        "workspace_settings",
        sa.Column(
            "wiki_link_password_required", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )


def downgrade() -> None:
    op.drop_column("workspace_settings", "wiki_link_password_required")
    op.drop_column("workspace_settings", "wiki_link_max_days")
    op.drop_column("workspace_settings", "wiki_links_enabled")
    op.drop_table("wiki_share_events")
    op.drop_table("wiki_share_links")
