"""M195-2: OAuth for the MCP server (docs/MCP.md §11)

Revision ID: 0135
Revises: 0134
Create Date: 2026-11-29

mcp_oauth_clients: the OAuth clients (a Client ID Metadata Document's URL, or a client registered
at /oauth/register). mcp_oauth_requests: authorization requests waiting for the person's answer,
then their one-time codes (SHA-256 only). mcp_oauth_tokens: the access and refresh tokens issued
(SHA-256 only), one row per pair.

mcp_tokens gains kind 'oauth' (one row per connection, listed with the personal tokens and revoked
by the same events): token_hash becomes NULL for it, with the client and the resource (the MCP URL
the tokens were issued for).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0135"
down_revision: str | None = "0134"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mcp_oauth_clients",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.String(512), nullable=False, unique=True),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("redirect_uris", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("metadata_expires_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("kind IN ('cimd', 'dcr')", name="kind"),
    )
    op.execute(
        "CREATE INDEX mcp_oauth_clients_unused_idx ON mcp_oauth_clients (created_at) "
        "WHERE kind = 'dcr'"
    )

    op.alter_column("mcp_tokens", "token_hash", existing_type=sa.LargeBinary(32), nullable=True)
    op.add_column(
        "mcp_tokens",
        sa.Column(
            "client_pk",
            sa.Uuid(),
            sa.ForeignKey(
                "mcp_oauth_clients.id",
                ondelete="CASCADE",
                name="fk_mcp_tokens_client_pk_mcp_oauth_clients",
            ),
        ),
    )
    op.add_column("mcp_tokens", sa.Column("resource", sa.String(512)))
    op.execute("ALTER TABLE mcp_tokens DROP CONSTRAINT ck_mcp_tokens_kind")
    op.execute(
        "ALTER TABLE mcp_tokens ADD CONSTRAINT ck_mcp_tokens_kind "
        "CHECK (kind IN ('personal', 'oauth'))"
    )
    op.execute(
        "ALTER TABLE mcp_tokens ADD CONSTRAINT ck_mcp_tokens_kind_fields CHECK ("
        "(kind = 'personal' AND token_hash IS NOT NULL AND client_pk IS NULL) OR "
        "(kind = 'oauth' AND token_hash IS NULL AND client_pk IS NOT NULL "
        "AND resource IS NOT NULL))"
    )

    op.create_table(
        "mcp_oauth_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "client_pk",
            sa.Uuid(),
            sa.ForeignKey("mcp_oauth_clients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column("state", sa.Text()),
        sa.Column("code_challenge", sa.String(64), nullable=False),
        sa.Column("resource", sa.String(512), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("decision", sa.String(8)),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column("granted_scope", sa.String(16)),
        sa.Column("code_hash", sa.LargeBinary(32), unique=True),
        sa.Column("code_expires_at", sa.DateTime(timezone=True)),
        sa.Column("code_used_at", sa.DateTime(timezone=True)),
        sa.Column("token_id", sa.Uuid(), sa.ForeignKey("mcp_tokens.id", ondelete="SET NULL")),
    )
    op.create_index("mcp_oauth_requests_created_idx", "mcp_oauth_requests", ["created_at"])

    op.create_table(
        "mcp_oauth_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "token_id",
            sa.Uuid(),
            sa.ForeignKey("mcp_tokens.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("access_hash", sa.LargeBinary(32), nullable=False, unique=True),
        sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("refresh_hash", sa.LargeBinary(32), nullable=False, unique=True),
        sa.Column("refresh_used_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("mcp_oauth_tokens_token_idx", "mcp_oauth_tokens", ["token_id"])


def downgrade() -> None:
    # An older server knows personal tokens only: the OAuth connections go with their tables.
    op.drop_table("mcp_oauth_tokens")
    op.drop_table("mcp_oauth_requests")
    op.execute("DELETE FROM mcp_tokens WHERE kind = 'oauth'")
    op.execute("ALTER TABLE mcp_tokens DROP CONSTRAINT ck_mcp_tokens_kind_fields")
    op.execute("ALTER TABLE mcp_tokens DROP CONSTRAINT ck_mcp_tokens_kind")
    op.execute(
        "ALTER TABLE mcp_tokens ADD CONSTRAINT ck_mcp_tokens_kind CHECK (kind IN ('personal'))"
    )
    op.drop_column("mcp_tokens", "resource")
    op.drop_column("mcp_tokens", "client_pk")
    op.alter_column("mcp_tokens", "token_hash", existing_type=sa.LargeBinary(32), nullable=False)
    op.drop_table("mcp_oauth_clients")
