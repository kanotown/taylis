"""M195-1: the MCP server's personal access tokens and its two workspace switches (docs/MCP.md)

Revision ID: 0134
Revises: 0133
Create Date: 2026-11-29

mcp_tokens: a person's tokens for the MCP endpoint (/mcp), only the SHA-256 of the secret, with a
name, a scope (read / read_write), an expiry, the last use and the revocation. `kind` is
'personal' for now; M195-2 (OAuth) may add its own kind of row here.

workspace_settings.mcp_enabled (default off) and mcp_allow_private (default off): the
administrator's switches. Off: /mcp refuses every call and no token can be made.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0134"
down_revision: str | None = "0133"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workspace_settings",
        sa.Column("mcp_enabled", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "workspace_settings",
        sa.Column("mcp_allow_private", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.create_table(
        "mcp_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("kind", sa.String(16), nullable=False, server_default="personal"),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(32), nullable=False, unique=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("revoke_reason", sa.String(32)),
        sa.CheckConstraint("kind IN ('personal')", name="kind"),
        sa.CheckConstraint("scope IN ('read', 'read_write')", name="scope"),
    )
    op.execute(
        "CREATE INDEX mcp_tokens_user_active_idx ON mcp_tokens (user_id) WHERE revoked_at IS NULL"
    )


def downgrade() -> None:
    # An older server has no /mcp: the tokens are dropped with the table.
    op.drop_table("mcp_tokens")
    op.drop_column("workspace_settings", "mcp_allow_private")
    op.drop_column("workspace_settings", "mcp_enabled")
