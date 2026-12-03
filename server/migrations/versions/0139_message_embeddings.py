"""M204: message vectors for semantic search (docs/SEMANTIC_SEARCH.md)

Revision ID: 0139
Revises: 0138
Create Date: 2026-12-03

message_embeddings: one row per message the indexing loop has looked at (only when
SEMANTIC_SEARCH_ENABLED): the model's id, the unit vector as int8 bytes (NULL for a message too
short to embed) and the version of the body it was made from (the message's edited_at, else
created_at). Rows go with their message (ON DELETE CASCADE); the loop removes those of deleted
messages. Downgrade drops the table: a later upgrade embeds everything again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0139"
down_revision: str | None = "0138"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "message_embeddings",
        sa.Column(
            "message_id",
            sa.Uuid(),
            sa.ForeignKey("messages.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("vec", sa.LargeBinary(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("message_embeddings")
