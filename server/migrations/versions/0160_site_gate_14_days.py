"""Site gate sign-ins may last up to 14 days (docs/SITE_GATE.md)

Revision ID: 0160
Revises: 0159
Create Date: 2026-12-19

- site_gate_settings.session_hours: 1-336 hours (was 1-168).

Downgrade brings longer settings back to 168 hours, then restores the old range.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0160"
down_revision: str | None = "0159"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("session_hours_range", "site_gate_settings", type_="check")
    op.create_check_constraint(
        "session_hours_range", "site_gate_settings", "session_hours BETWEEN 1 AND 336"
    )


def downgrade() -> None:
    op.execute("UPDATE site_gate_settings SET session_hours = 168 WHERE session_hours > 168")
    op.drop_constraint("session_hours_range", "site_gate_settings", type_="check")
    op.create_check_constraint(
        "session_hours_range", "site_gate_settings", "session_hours BETWEEN 1 AND 168"
    )
