"""The Notion sync's admin API (M212, docs/NOTION_SYNC.md §2)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.modules.provider_keys.schemas import ProviderKeyOut
from app.modules.recurring.schedule import TIME_PATTERN

ScheduleKind = Literal["daily", "hourly", "off"]
RootAccess = Literal["workspace-edit", "workspace-view", "private"]
RunTrigger = Literal["schedule", "manual"]
RunStatus = Literal["running", "done", "failed"]
ItemKind = Literal["page", "database", "row", "file"]
# added / updated: written; skipped_edited: changed in Taylis, left (N14 can overwrite it);
# skipped_trashed: in Taylis' trash or deleted there, not made again; deleted_in_notion: gone from
# Notion (deleted, archived, in its trash or no longer shared), left in Taylis (N10); failed: could
# not be read or written (`reason`).
ItemResult = Literal[
    "added", "updated", "skipped_edited", "skipped_trashed", "deleted_in_notion", "failed"
]


class NotionSyncSchedule(BaseModel):
    """daily at `time` (HH:MM in the lab's zone), hourly (on the hour), or off."""

    kind: ScheduleKind
    time: str | None = None

    @model_validator(mode="after")
    def _time_fits(self) -> "NotionSyncSchedule":
        if self.kind == "daily":
            if self.time is None or not TIME_PATTERN.match(self.time):
                raise ValueError("A daily schedule needs a time HH:MM (00:00 to 23:59)")
        elif self.time is not None:
            raise ValueError("Only a daily schedule has a time")
        return self


class NotionSyncItemOut(BaseModel):
    kind: ItemKind
    title: str
    # The Notion id (32 hex digits); null for a file.
    notion_id: str | None
    # The Taylis page (null when there is none: not made, or gone from Taylis).
    page_id: uuid.UUID | None
    result: ItemResult
    # A short code: edited_in_taylis, in_taylis_trash, deleted_in_taylis, deleted_or_unshared,
    # in_notion_trash, archived_in_notion, too_large, empty, fetch_failed[:<why>], too_many_files,
    # not_readable, too_many_rows, too_deep, parent_not_in_taylis, more_data_sources[:<n>],
    # overwritten (N14).
    reason: str | None = None


class NotionSyncDroppedExample(BaseModel):
    title: str
    # The Notion id (32 hex digits) of the page, database or row.
    notion_id: str | None
    # The Taylis page (null when there is none).
    page_id: uuid.UUID | None


class NotionSyncDroppedOut(BaseModel):
    """M220 (docs/NOTION_SYNC.md §4.9): something the Docs cannot hold, in what this run read."""

    # A short code, `<what>[:<detail>]`: text_color:<colour>, background:<colour> (a background
    # colour that is not the one yellow highlight), underline, block_color:<colour>,
    # block_background:<colour>, columns, synced_block, synced_block_unreadable, embed:<host>,
    # external_file:<block type>, date_range (M233), template_mention, block:<type> (left out),
    # nested_callout, nested_toggle, toc_in_list, deep_nesting, unresolved_link,
    # icon:<image|custom_emoji|…>, cover:<external|not_image|…>, property:<type>:<stored as>
    # (stored as text / number / checkbox / date / select / body / none), formula_fn:<name>,
    # rollup_fn:<function>, views, views_unreadable, comments_unreadable (no Read comments
    # capability), comments_failed, file:<reason> (as the items' reasons). M227 (the comments
    # are brought over: NotionSyncRunOut.comments): comment_unplaced (a thread on a block the
    # body does not have, put on the whole page), comment_attachments (files of comments, not
    # fetched), comment_skipped:<too_many_threads | too_many_comments | deleted_in_taylis |
    # edited_in_taylis>. Runs before M227 may have `comments` (the open comments counted).
    kind: str
    # How many (blocks, text runs, properties, views, comments …); 0 for a note
    # (views_unreadable, comments_unreadable, comments_failed).
    count: int
    # How many pages (databases for property:, formula_fn:, rollup_fn:, views) have it.
    pages: int
    # Those with the most first (at most 5).
    examples: list[NotionSyncDroppedExample]


class NotionSyncCommentsOut(BaseModel):
    """M227 (docs/NOTION_SYNC.md §4.12): Notion's open comments of the pages this run read,
    brought over as the pages' comment threads (nobody is told of them)."""

    # Threads made (a Notion discussion each).
    threads: int
    # Comments added (each new thread's first one included).
    comments: int
    # Comments rewritten because their text changed in Notion (nobody changed them in Taylis).
    updated: int
    # Threads resolved because Notion no longer lists them (resolved or deleted there), when
    # nobody replied in Taylis.
    resolved: int
    # Threads the sync had resolved that Notion lists again, reopened.
    reopened: int
    # Comments not brought over (why: `dropped` comment_skipped:<reason>).
    skipped: int


class NotionSyncRunOut(BaseModel):
    id: uuid.UUID
    trigger: RunTrigger
    # running: waiting for the loop or under way.
    status: RunStatus
    started_at: datetime | None
    finished_at: datetime | None
    added: int
    updated: int
    skipped_edited: int
    deleted_in_notion: int
    failed: int
    # Stopped at the 30-minute cap: the rest comes with the next run (N11).
    incomplete: bool
    items: list[NotionSyncItemOut]
    # M220: what could not be brought over, most first (empty before M220 and for runs that read
    # nothing new).
    dropped: list[NotionSyncDroppedOut] = Field(default_factory=list)
    # M227: what was done with the comments (null before M227, and when the run read none: no
    # page read, or the integration cannot read comments: `dropped` comments_unreadable).
    comments: NotionSyncCommentsOut | None = None
    # notion_unauthorized / notion_unavailable / notion_sync_not_configured /
    # notion_sync_parent_unavailable / notion_sync_no_admin / notion_sync_interrupted /
    # notion_sync_failed, else null.
    error: str | None


class NotionSyncOut(BaseModel):
    # A token is set (in the admin screen, or the server's file) and can be read.
    configured: bool
    # The server can store a token (it has a SECRET_KEY of its own: docs/AI.md §16.3).
    can_store: bool
    # The token's status (never the token): as GET /admin/ai/keys has it for `notion`.
    token: ProviderKeyOut
    # What the last check of the token (or the last run) said.
    workspace_name: str | None
    shared_count: int | None
    shared_more: bool
    checked_at: datetime | None
    # Where the pages at the top of what Notion shares go (null: the top level).
    parent_page_id: uuid.UUID | None
    parent_title: str | None
    root_access: RootAccess
    schedule: NotionSyncSchedule
    next_run_at: datetime | None
    running: bool
    # Runs that failed in a row (the administrators are told at 3).
    failures: int
    last_run: NotionSyncRunOut | None


class NotionSyncIn(BaseModel):
    """Only what is sent changes. `parent_page_id: null` puts the next new top pages at the top
    level (pages synced before stay where they are)."""

    parent_page_id: uuid.UUID | None = None
    root_access: RootAccess | None = None
    schedule: NotionSyncSchedule | None = None


class NotionOverwriteIn(BaseModel):
    """N14 (「Notion の内容で上書き」): the Taylis page (or row) to write again from Notion."""

    page_id: uuid.UUID = Field(description="A page or row the sync made or updated")
