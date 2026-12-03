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
