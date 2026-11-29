"""M196: scheduled tasks of AI bots, first the paper digest (docs/AI.md §15)

Revision ID: 0136
Revises: 0135
Create Date: 2026-11-29

ai_tasks: a task an administrator gives an AI bot (定期のしごと): what to look for (instructions,
search phrases, sources, watched journals, journal feeds), where to post, when (daily / weekly in a
zone), how many papers at most.
ai_task_runs: one run per schedule slot (a unique index on (task_id, slot) for scheduled runs),
or one an administrator asked for (今すぐ投稿 / 今すぐ試す); carried out under a lease.
ai_task_items: the papers a task has posted (every identity of each: DOI, arXiv id, PMID,
normalised-title hash), so none is posted twice.
ai_runs.kind gains 'paper_digest' (the model call of a run, for the budget and the usage).
Downgrade drops the three tables and the paper_digest runs (their cost goes with them).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0136"
down_revision: str | None = "0135"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _now() -> sa.TextClause:
    return sa.text("now()")


def upgrade() -> None:
    op.drop_constraint("kind_values", "ai_runs", type_="check")
    op.create_check_constraint(
        "kind_values", "ai_runs", "kind IN ('mention', 'summary', 'ask', 'paper_digest')"
    )
    op.create_table(
        "ai_tasks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "agent_id",
            sa.Uuid(),
            sa.ForeignKey("ai_agents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column(
            "channel_id",
            sa.Uuid(),
            sa.ForeignKey("channels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("instructions", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "keywords",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("schedule", postgresql.JSONB(), nullable=False),
        sa.Column("tz", sa.String(64), nullable=False),
        sa.Column("max_items", sa.SmallInteger(), nullable=False, server_default="5"),
        sa.Column("sources", postgresql.JSONB(), nullable=False),
        sa.Column(
            "arxiv_categories",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "venues", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column(
            "feeds", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("language", sa.String(8), nullable=False, server_default="ja"),
        sa.Column("post_when_empty", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_run_at", sa.DateTime(timezone=True)),
        sa.Column("last_status", sa.String(16)),
        sa.Column("last_error", sa.Text()),
        sa.Column("last_run_id", sa.Uuid()),
        sa.Column("covered_until", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.CheckConstraint("kind IN ('paper_digest')", name="kind_values"),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 80", name="name_length"),
        sa.CheckConstraint("char_length(instructions) <= 4000", name="instructions_length"),
        sa.CheckConstraint("max_items BETWEEN 1 AND 10", name="max_items_range"),
        sa.CheckConstraint(
            "last_status IN ('posted', 'empty', 'failed')", name="last_status_values"
        ),
    )
    op.create_index(
        "ai_tasks_due_idx", "ai_tasks", ["next_run_at"], postgresql_where=sa.text("enabled")
    )
    op.create_index("ai_tasks_agent_idx", "ai_tasks", ["agent_id"])
    op.create_table(
        "ai_task_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey("ai_tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("slot", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("requested_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("attempts", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("locked_until", sa.DateTime(timezone=True)),
        sa.Column("ai_run_id", sa.Uuid(), sa.ForeignKey("ai_runs.id", ondelete="SET NULL")),
        sa.Column("since", sa.DateTime(timezone=True)),
        sa.Column("until", sa.DateTime(timezone=True)),
        sa.Column("candidates", postgresql.JSONB()),
        sa.Column("candidate_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("source_counts", postgresql.JSONB()),
        sa.Column("picked_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("body", sa.Text()),
        sa.Column("picks", postgresql.JSONB()),
        sa.Column("message_id", sa.Uuid(), sa.ForeignKey("messages.id", ondelete="SET NULL")),
        sa.Column("error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("trigger IN ('schedule', 'manual', 'preview')", name="trigger_values"),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'posted', 'empty', 'preview', 'failed')",
            name="status_values",
        ),
    )
    op.create_index(
        "ai_task_runs_slot_uniq",
        "ai_task_runs",
        ["task_id", "slot"],
        unique=True,
        postgresql_where=sa.text("trigger = 'schedule'"),
    )
    op.create_index(
        "ai_task_runs_open_idx",
        "ai_task_runs",
        ["created_at"],
        postgresql_where=sa.text("status IN ('pending', 'running')"),
    )
    op.create_index(
        "ai_task_runs_task_idx", "ai_task_runs", ["task_id", sa.text("created_at DESC")]
    )
    op.create_table(
        "ai_task_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey("ai_tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("key", sa.String(300), nullable=False),
        sa.Column("keys", postgresql.JSONB(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("title", sa.Text()),
        sa.Column("url", sa.Text()),
        sa.Column("message_id", sa.Uuid(), sa.ForeignKey("messages.id", ondelete="SET NULL")),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
    )
    op.create_index("ai_task_items_key_uniq", "ai_task_items", ["task_id", "key"], unique=True)


def downgrade() -> None:
    op.drop_table("ai_task_items")
    op.drop_table("ai_task_runs")
    op.drop_table("ai_tasks")
    op.execute("DELETE FROM ai_runs WHERE kind = 'paper_digest'")
    op.drop_constraint("kind_values", "ai_runs", type_="check")
    op.create_check_constraint("kind_values", "ai_runs", "kind IN ('mention', 'summary', 'ask')")
