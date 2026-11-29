"""M197: API keys an administrator enters in the admin screen (docs/AI.md §16)

Revision ID: 0137
Revises: 0136
Create Date: 2026-11-29

provider_keys: one row per service (anthropic, openai, openalex, ncbi) whose key was entered in
管理 → AI → API キー: the key AES-256-GCM encrypted with a key derived from SECRET_KEY (ciphertext,
12-byte nonce), its last 4 characters, who set it and when, and the last check's result (a short
code). A non-empty secret file on the server still wins over a row here.
Downgrade drops the table: the entered keys are gone (the secret files keep working).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0137"
down_revision: str | None = "0136"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "provider_keys",
        sa.Column("provider", sa.String(16), primary_key=True),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("nonce", sa.LargeBinary(), nullable=False),
        sa.Column("key_hint", sa.String(4), nullable=False),
        sa.Column("set_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "set_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("last_checked_at", sa.DateTime(timezone=True)),
        sa.Column("last_check_ok", sa.Boolean()),
        sa.Column("last_check_error", sa.String(32)),
        sa.CheckConstraint(
            "provider IN ('anthropic', 'openai', 'openalex', 'ncbi')", name="provider_values"
        ),
        sa.CheckConstraint("octet_length(nonce) = 12", name="nonce_length"),
    )


def downgrade() -> None:
    op.drop_table("provider_keys")
