"""M212: the scheduled one-way sync from the Notion API into the Docs (docs/NOTION_SYNC.md)

Revision ID: 0141
Revises: 0139
Create Date: 2026-12-03

- provider_keys: `notion` joins the services whose key (here: an internal integration's token) an
  administrator enters (docs/AI.md §16).
- import_refs.source_version: what the source said the object's version was when a sync last
  read it (Notion's last_edited_time of a page, a row or a database; `deleted` once a sync reported
  it gone from Notion). NULL for what the zip import (M125) and the other importers wrote: such a
  page is read again by the next sync.
- notion_sync: the one settings row (where the synced pages go, the first pages' sharing, the
  schedule and its next time, what the last check of the token said, the failures in a row).
- notion_sync_runs: one row per run (the last 20 are kept): its trigger, state, lease, counts and
  the list of what was added, updated, left or could not be read.

Downgrade drops the two tables and the column, and removes a stored Notion token (the CHECK of
provider_keys goes back to the four services).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0141"
down_revision: str | None = "0139"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_PROVIDERS = "provider IN ('anthropic', 'openai', 'openalex', 'ncbi')"
NEW_PROVIDERS = "provider IN ('anthropic', 'openai', 'openalex', 'ncbi', 'notion')"


def upgrade() -> None:
    op.drop_constraint("provider_values", "provider_keys", type_="check")
    op.create_check_constraint("provider_values", "provider_keys", NEW_PROVIDERS)
    op.add_column("import_refs", sa.Column("source_version", sa.String(40)))
    op.create_table(
        "notion_sync",
        sa.Column("singleton", sa.Boolean(), primary_key=True, server_default=sa.text("true")),
        sa.Column(
            "parent_page_id", sa.Uuid(), sa.ForeignKey("wiki_pages.id", ondelete="SET NULL")
        ),
        sa.Column(
            "root_access", sa.String(16), nullable=False, server_default="workspace-edit"
        ),
        sa.Column("schedule_kind", sa.String(8), nullable=False, server_default="daily"),
        sa.Column("schedule_time", sa.String(5), server_default="04:00"),
        sa.Column("tz", sa.String(64), nullable=False, server_default="Asia/Tokyo"),
        sa.Column("next_run_at", sa.DateTime(timezone=True)),
        sa.Column("workspace_name", sa.String(200)),
        sa.Column("shared_count", sa.Integer()),
        sa.Column("shared_more", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.Column("failures", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("singleton", name="singleton"),
        sa.CheckConstraint(
            "root_access IN ('workspace-edit', 'workspace-view', 'private')", name="root_access"
        ),
        sa.CheckConstraint("schedule_kind IN ('daily', 'hourly', 'off')", name="schedule_kind"),
    )
    op.create_table(
        "notion_sync_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("trigger", sa.String(8), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("requested_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("locked_until", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("added", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("skipped_edited", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("deleted_in_notion", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("failed", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("incomplete", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "items",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("error", sa.String(64)),
        sa.CheckConstraint("trigger IN ('schedule', 'manual')", name="trigger"),
        sa.CheckConstraint("status IN ('running', 'done', 'failed')", name="status"),
    )
    # One run at a time (NOTION_SYNC.md N11): a second running row cannot be written.
    op.create_index(
        "notion_sync_runs_one_running",
        "notion_sync_runs",
        ["status"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index("notion_sync_runs_created_idx", "notion_sync_runs", [sa.text("created_at DESC")])


def downgrade() -> None:
    op.drop_index("notion_sync_runs_created_idx", table_name="notion_sync_runs")
    op.drop_index("notion_sync_runs_one_running", table_name="notion_sync_runs")
    op.drop_table("notion_sync_runs")
    op.drop_table("notion_sync")
    op.drop_column("import_refs", "source_version")
    op.execute("DELETE FROM provider_keys WHERE provider = 'notion'")
    op.drop_constraint("provider_values", "provider_keys", type_="check")
    op.create_check_constraint("provider_values", "provider_keys", OLD_PROVIDERS)
