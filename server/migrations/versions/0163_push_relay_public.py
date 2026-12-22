"""The open push relay (docs/PUSH_RELAY.md §4)

Revision ID: 0163
Revises: 0162
Create Date: 2026-12-22

- devices.push_relay_tag: set when push_token holds a relay handle instead of the device's token;
  it names the device, so that a new sign-in there takes the handle from the old row.
- push_relay_revocations: on the relay, the (server, device) pairs a sign-out ended, as hashes.

Downgrade clears the handles (no server before this could send to them) and drops both.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0163"
down_revision: str | None = "0162"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("push_relay_tag", sa.String(64), nullable=True))
    op.create_index(
        "devices_push_relay_tag_idx",
        "devices",
        ["push_relay_tag"],
        postgresql_where=sa.text("push_relay_tag IS NOT NULL"),
    )
    op.create_table(
        "push_relay_revocations",
        sa.Column("tag_hash", sa.LargeBinary(32), primary_key=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("push_relay_revocations")
    op.execute(
        "UPDATE devices SET push_token = NULL, push_provider = 'none' "
        "WHERE push_relay_tag IS NOT NULL"
    )
    op.drop_index("devices_push_relay_tag_idx", table_name="devices")
    op.drop_column("devices", "push_relay_tag")
