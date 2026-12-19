"""アイコン列の既定 (M258, docs/MOBILE_UI.md §35.6)

Revision ID: 0162
Revises: 0161
Create Date: 2026-12-19

- workspace_settings.default_desktop_places: the administrator's default spot of each desktop
  place ({"items": [{key, place}]}); null keeps the clients' own default.

Downgrade drops the column (everyone falls back to the clients' default).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0162"
down_revision: str | None = "0161"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workspace_settings",
        sa.Column("default_desktop_places", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("workspace_settings", "default_desktop_places")
