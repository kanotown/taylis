import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base
from app.core.ids import uuid7
from app.core.time import utcnow

MAX_NAME_LENGTH = 80  # the bot's display name (users.display_name)
MAX_CHARACTER_LENGTH = 4000
# docs/AI.md §12: Anthropic and OpenAI models; the provider follows from the model (llm.py).
# docs/AI.md §14 (2026-10-10): claude-fable-5-1 and gpt-6-astra added.
MODELS = (
    "claude-fable-5-1",
    "claude-opus-5-5",
    "claude-sonnet-5-5",
    "claude-haiku-4-5",
    "gpt-6-astra",
    "gpt-6.1-sol",
    "gpt-6-luna",
)
EFFORTS = ("low", "medium", "high")


class AiAgent(Base):
    """An AI bot (docs/AI.md §2.1): a `bot` user that answers mentions with the character and
    model set here. Deleting is logical (the bot's posts keep its name)."""

    __tablename__ = "ai_agents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    bot_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), unique=True)
    name: Mapped[str] = mapped_column(String(MAX_NAME_LENGTH))
    character: Mapped[str] = mapped_column(Text, default="", server_default="")
    model: Mapped[str] = mapped_column(String(32))
    effort: Mapped[str] = mapped_column(String(8), default="medium", server_default="medium")
    allow_private: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    # docs/AI.md §14: mention replies may use the provider's web search tool (admin's choice).
    web_search: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # docs/AI.md §14: the bot summaries and questions use when the conversation has none (one).
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(f"char_length(character) <= {MAX_CHARACTER_LENGTH}", name="character_len"),
        CheckConstraint(
            "model IN ('claude-fable-5-1', 'claude-opus-5-5', 'claude-sonnet-5-5', "
            "'claude-haiku-4-5', 'gpt-6-astra', 'gpt-6.1-sol', 'gpt-6-luna')",
            name="model_values",
        ),
        CheckConstraint("effort IN ('low', 'medium', 'high')", name="effort_values"),
        Index(
            "ai_agents_default_uniq",
            "is_default",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )


class AiRun(Base):
    """One call to the model (docs/AI.md §2.2-§2.3, §13): a mention's reply, a summary, an
    answer to a question about past conversations (ask), or the minutes of a recorded meeting
    (docs/RECORDING.md, M208). Kept for audit and cost; `input` (the prompt text) is dropped after
    90 days."""

    __tablename__ = "ai_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    # mention | summary | ask | paper_digest (a scheduled task's choice, docs/AI.md §15) |
    # minutes (docs/RECORDING.md: thread_id is the message whose transcript it summarises)
    kind: Mapped[str] = mapped_column(String(16))
    # pending | running | done | failed
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    agent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ai_agents.id"))
    requester_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    # NULL only for a question (ask) not narrowed to one conversation (docs/AI.md §13).
    channel_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("channels.id"))
    thread_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("messages.id"))
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("messages.id"))
    scope: Mapped[str | None] = mapped_column(String(16))  # unread | thread | recent
    days: Mapped[int | None] = mapped_column(SmallInteger)
    input: Mapped[str | None] = mapped_column(Text)
    # ask (docs/AI.md §13): the question as typed, and the numbered messages sent with it
    # ([{n, message_id, channel_id, parent_id, sender_id, created_at, excerpt}]).
    question: Mapped[str | None] = mapped_column(Text)
    sources: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # M202 (docs/AI.md §17, migration 0138): the numbered pages and drive files sent with it
    # ([{n, kind, title, path, page_id, file_id, location_id, page_number, updated_at, excerpt,
    # private}]; `private`: not readable by every member but a guest when it was sent).
    doc_sources: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # M208 (docs/RECORDING.md §4, migration 0140): the minutes' transcript, the `.md` / `.txt`
    # file attached to the message (NULL once the file itself is gone).
    attachment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("attachments.id", ondelete="SET NULL")
    )
    output: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    omitted_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), default=Decimal(0), server_default="0"
    )
    # docs/AI.md §14: whether the run may search the web (fixed when it is made, from the bot), and
    # how many searches the provider ran (priced apart, in cost_usd).
    web_search: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    web_search_requests: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # The target, fixed when the run is created (review v0.1.18 #2): the worker calls this model
    # of this provider or fails the run, it never switches.
    model: Mapped[str | None] = mapped_column(String(64))
    provider: Mapped[str | None] = mapped_column(String(16))  # anthropic | openai
    # The budget held while the run is open (docs/AI.md §3); 0 once it ends (cost_usd is actual).
    reserved_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), default=Decimal(0), server_default="0"
    )
    # A mention's reply (or notice) is posted apart from getting it (review v0.1.18 #11):
    # pending (to post, again at reply_next_at) | posted | failed. NULL for summaries.
    reply_state: Mapped[str | None] = mapped_column(String(8))
    reply_attempts: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    reply_next_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "kind IN ('mention', 'summary', 'ask', 'paper_digest', 'minutes', 'job')",
            name="kind_values",
        ),
        CheckConstraint("status IN ('pending', 'running', 'done', 'failed')", name="status_values"),
        CheckConstraint(
            "reply_state IN ('pending', 'posted', 'failed')", name="reply_state_values"
        ),
        Index(
            "ai_runs_source_uniq",
            "kind",
            "source_message_id",
            unique=True,
            postgresql_where=text("source_message_id IS NOT NULL"),
        ),
        # The worker's pick: open runs only.
        Index(
            "ai_runs_open_idx",
            "created_at",
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
        # The month's cost and the per-person count of the last day.
        Index("ai_runs_created_idx", "created_at"),
        Index("ai_runs_requester_idx", "requester_id", text("created_at DESC")),
        # The input purge.
        Index("ai_runs_input_idx", "created_at", postgresql_where=text("input IS NOT NULL")),
        # Replies to post (again).
        Index(
            "ai_runs_reply_due_idx",
            "reply_next_at",
            postgresql_where=text("reply_state = 'pending'"),
        ),
        # M208: the attachment GC deletes rows; their minutes runs are found without a scan.
        Index(
            "ai_runs_attachment_idx",
            "attachment_id",
            postgresql_where=text("attachment_id IS NOT NULL"),
        ),
    )


class AiMentionInbox(Base):
    """A mention whose handling failed in the outbox relay (review v0.1.18 #10): the AI worker
    tries it again later, with a pause, and tells the thread when it gives up."""

    __tablename__ = "ai_mention_inbox"

    message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )

    __table_args__ = (Index("ai_mention_inbox_due_idx", "next_attempt_at"),)


# --- scheduled tasks (定期のしごと, docs/AI.md §15, M196) -----------------------------------------

MAX_TASK_NAME_LENGTH = 80
MAX_INSTRUCTIONS_LENGTH = 4000


class AiTask(Base):
    """A scheduled task of an AI bot: a paper digest (docs/AI.md §15: find recent papers, let the
    bot's model pick the relevant ones, post them to a channel), or (M252, §18) a job: anyone's
    request in their own words, done with the connector's tools, its result posted to the maker's
    DM with the bot or to a channel."""

    __tablename__ = "ai_tasks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_agents.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16), default="paper_digest")
    name: Mapped[str] = mapped_column(String(MAX_TASK_NAME_LENGTH))
    channel_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"))
    # The lab's interests in its own words (themes, what to leave out): sent to the model.
    instructions: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Search phrases for the paper sources (["dental 3D model", "intraoral scan"]).
    keywords: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # {"kind": "daily", "time": "HH:MM"} | {"kind": "weekly", "weekdays": [0..6], "time": "HH:MM"};
    # a job also {"kind": "monthly", "day": 1..31, "time"} or
    # {"kind": "once", "at": "YYYY-MM-DDTHH:MM"}
    schedule: Mapped[dict[str, Any]] = mapped_column(JSONB)
    tz: Mapped[str] = mapped_column(String(64), default="Asia/Tokyo")
    max_items: Mapped[int] = mapped_column(SmallInteger, default=5, server_default="5")
    # {"arxiv", "openalex", "crossref", "pubmed", "jstage", "web_search"}: each on or off.
    sources: Mapped[dict[str, Any]] = mapped_column(JSONB)
    arxiv_categories: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # Watched journals / conferences: [{"name", "issn", "openalex_id"}] (the last two optional).
    venues: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # Journals' own RSS / Atom feeds of new articles: [{"url", "name"}].
    feeds: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    language: Mapped[str] = mapped_column(String(8), default="ja", server_default="ja")
    post_when_empty: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # posted | empty | failed: the last run that ended (previews not counted).
    last_status: Mapped[str | None] = mapped_column(String(16))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_run_id: Mapped[uuid.UUID | None] = mapped_column()
    # The end of the period the last successful run looked through (the next one starts there).
    covered_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # M241 (docs/AI.md §15.14): the member who made it from a channel's screen. NULL: a task an
    # administrator made in the admin screen.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # M248 (docs/AI.md §15.15): a database of the Docs the posted papers also go to (a row each,
    # made by the task's maker). NULL when the database goes.
    database_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="SET NULL")
    )
    # M250 (docs/AI.md §15.16): false for a task that only adds its papers to its database (then
    # required), posting nothing in its channel (still the task's home).
    post_to_channel: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    # M252 (docs/AI.md §18): a job may make tasks, events and reminders (its maker allowed it).
    can_write: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("kind IN ('paper_digest', 'job')", name="kind_values"),
        CheckConstraint("kind <> 'job' OR owner_id IS NOT NULL", name="job_owner"),
        CheckConstraint(
            f"char_length(name) BETWEEN 1 AND {MAX_TASK_NAME_LENGTH}", name="name_length"
        ),
        CheckConstraint(
            f"char_length(instructions) <= {MAX_INSTRUCTIONS_LENGTH}", name="instructions_length"
        ),
        CheckConstraint("max_items BETWEEN 1 AND 10", name="max_items_range"),
        CheckConstraint("last_status IN ('posted', 'empty', 'failed')", name="last_status_values"),
        Index("ai_tasks_due_idx", "next_run_at", postgresql_where=text("enabled")),
        Index("ai_tasks_agent_idx", "agent_id"),
        Index("ai_tasks_channel_idx", "channel_id"),
        Index("ai_tasks_owner_idx", "owner_id", postgresql_where=text("owner_id IS NOT NULL")),
    )


class AiTaskRun(Base):
    """One run of a task (docs/AI.md §15): planned for a schedule slot (one per task and slot, a
    unique index), or asked for by an administrator (今すぐ投稿 / 今すぐ試す). Carried out by the
    task loop under a lease; the post's client_msg_id comes from the task and the slot."""

    __tablename__ = "ai_task_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_tasks.id", ondelete="CASCADE"))
    trigger: Mapped[str] = mapped_column(String(16))  # schedule | manual | preview
    # The schedule slot (trigger = schedule), else when it was asked for.
    slot: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # pending | running | posted | empty | preview | failed
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_runs.id", ondelete="SET NULL")
    )
    # The period looked through.
    since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # While the run is open: the candidates (a retry does not fetch again); emptied when it ends
    # (J-STAGE's terms: no copy of its data kept for 24 hours or more).
    candidates: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    candidate_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Per source: {"arxiv": {"found": 12, "error": null}, ...}
    source_counts: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    picked_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # The text to post, kept before posting (a crash does not call the model again), or the
    # would-be post of a preview (dropped after a day).
    body: Mapped[str | None] = mapped_column(Text)
    # The picked papers to remember once posted ([{"key", "keys", "source", "title", "url"}]).
    picks: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL")
    )
    error: Mapped[str | None] = mapped_column(Text)
    # M248 (docs/AI.md §15.15): the rows for the task's database. pending: posted, not written
    # yet (the loop writes them, idempotently); done; failed (database_error says why).
    # database_rows: what to write, from before the post until written (never J-STAGE's).
    database_state: Mapped[str | None] = mapped_column(String(16))
    database_rows: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    database_added: Mapped[int | None] = mapped_column(Integer)
    database_merged: Mapped[int | None] = mapped_column(Integer)
    database_error: Mapped[str | None] = mapped_column(Text)
    # M252 (docs/AI.md §18): what a job's run made, or a preview would have made
    # ([{tool, kind, title, when, link, dry_run, error}]), and how many tools it used.
    actions: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("trigger IN ('schedule', 'manual', 'preview')", name="trigger_values"),
        CheckConstraint(
            "database_state IN ('pending', 'done', 'failed')", name="database_state_values"
        ),
        Index(
            "ai_task_runs_database_pending_idx",
            "finished_at",
            postgresql_where=text("database_state = 'pending'"),
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'posted', 'empty', 'preview', 'failed')",
            name="status_values",
        ),
        # One run per schedule slot, whatever restarts or workers there are.
        Index(
            "ai_task_runs_slot_uniq",
            "task_id",
            "slot",
            unique=True,
            postgresql_where=text("trigger = 'schedule'"),
        ),
        Index(
            "ai_task_runs_open_idx",
            "created_at",
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
        Index("ai_task_runs_task_idx", "task_id", text("created_at DESC")),
    )


class AiTaskItem(Base):
    """A paper a task has posted (docs/AI.md §15): never posted again by that task. `keys` are
    all its identities (doi:…, arxiv:…, pmid:…, title:<hash>); `key` the first of them."""

    __tablename__ = "ai_task_items"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_tasks.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(300))
    keys: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # arxiv | openalex | crossref | pubmed | jstage | feed | web
    source: Mapped[str] = mapped_column(String(16))
    # NULL for J-STAGE (its terms: no copy of its data kept for 24 hours or more).
    title: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL")
    )
    posted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )

    __table_args__ = (Index("ai_task_items_key_uniq", "task_id", "key", unique=True),)
