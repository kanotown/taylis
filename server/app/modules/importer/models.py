"""Where imported rows came from (M18): one row per source object, so an import can run again.

M212 (docs/NOTION_SYNC.md): the scheduled sync from the Notion API keeps its settings and its runs
here too, next to the references it shares with the zip import (M125)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base
from app.core.ids import uuid7
from app.core.time import utcnow


class ImportRef(Base):
    """A source object (e.g. a Mattermost post id) and the ChikuwaChat row made from it.

    A second run of the same import finds these and skips what already exists: moving a team over
    can be tried with --dry-run, run, and repeated just before the switch to pick up newer posts.
    """

    __tablename__ = "import_refs"

    source: Mapped[str] = mapped_column(String(32), primary_key=True)  # "mattermost"
    kind: Mapped[str] = mapped_column(
        String(16), primary_key=True
    )  # user, channel, post, file, emoji
    source_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    target_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # M212 (docs/NOTION_SYNC.md N6): the object's version when the Notion sync last read it
    # (Notion's last_edited_time; `deleted` once a sync reported it gone). NULL: written by an
    # import, so the next sync reads it again.
    source_version: Mapped[str | None] = mapped_column(String(40))


ROOT_ACCESS = ("workspace-edit", "workspace-view", "private")
SCHEDULE_KINDS = ("daily", "hourly", "off")
DEFAULT_TIME = "04:00"
DEFAULT_TZ = "Asia/Tokyo"


class NotionSync(Base):
    """The Notion sync's settings (one row; a missing row reads as the defaults: daily at 04:00 in
    the lab's zone, at the top level, shared with the workspace to edit). docs/NOTION_SYNC.md."""

    __tablename__ = "notion_sync"

    singleton: Mapped[bool] = mapped_column(Boolean, primary_key=True, default=True)
    # Where the pages that are at the top of what Notion shares go (NULL: the top level).
    parent_page_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="SET NULL")
    )
    # The sharing of the first pages a sync makes at the top (the zip import's --access).
    root_access: Mapped[str] = mapped_column(
        String(16), default="workspace-edit", server_default="workspace-edit"
    )
    schedule_kind: Mapped[str] = mapped_column(String(8), default="daily", server_default="daily")
    schedule_time: Mapped[str | None] = mapped_column(
        String(5), default=DEFAULT_TIME, server_default=DEFAULT_TIME
    )
    tz: Mapped[str] = mapped_column(String(64), default=DEFAULT_TZ, server_default=DEFAULT_TZ)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What the last check of the token (or the last run) said: the workspace's name and how many
    # pages and databases the integration can read (at most a search page; shared_more beyond).
    workspace_name: Mapped[str | None] = mapped_column(String(200))
    shared_count: Mapped[int | None] = mapped_column(Integer)
    shared_more: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Runs that failed in a row (the administrators are told at 3, N12).
    failures: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # The administrator who last saved these settings: the author of what a scheduled run writes.
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("singleton", name="singleton"),
        CheckConstraint(
            "root_access IN ('workspace-edit', 'workspace-view', 'private')", name="root_access"
        ),
        CheckConstraint("schedule_kind IN ('daily', 'hourly', 'off')", name="schedule_kind"),
    )


class NotionSyncRun(Base):
    """One run of the Notion sync (the last 20 are kept). `running` with no lease is waiting for
    the loop; a lease that ran out means the process died (the run is closed as failed and the
    next one goes on from where the pages' versions say)."""

    __tablename__ = "notion_sync_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    trigger: Mapped[str] = mapped_column(String(8))  # schedule | manual
    status: Mapped[str] = mapped_column(String(8))  # running | done | failed
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    added: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    updated: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    skipped_edited: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    deleted_in_notion: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    failed: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # Stopped at the 30-minute cap: the rest comes with the next run.
    incomplete: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    items: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # A short code (notion_unauthorized, notion_unavailable, …), never Notion's text.
    error: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        CheckConstraint("trigger IN ('schedule', 'manual')", name="trigger"),
        CheckConstraint("status IN ('running', 'done', 'failed')", name="status"),
    )
