from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.notifications.schemas import NotificationPreferenceOut
from app.modules.reads.schemas import ReadStateOut

ChannelType = Literal["public", "private", "dm", "group_dm"]
CHANNEL_NAME_PATTERN = r"^[^\s#@/]{1,80}$"


class ChannelCreate(BaseModel):
    type: Literal["public", "private"] = "public"
    name: str = Field(min_length=1, max_length=80, pattern=CHANNEL_NAME_PATTERN)
    topic: str | None = Field(default=None, max_length=250)
    purpose: str | None = Field(default=None, max_length=250)


PostingPolicy = Literal["everyone", "owners"]


class ChannelUpdate(BaseModel):
    name: str | None = Field(
        default=None, min_length=1, max_length=80, pattern=CHANNEL_NAME_PATTERN
    )
    topic: str | None = Field(default=None, max_length=250)
    purpose: str | None = Field(default=None, max_length=250)
    # M15a: who may start top-level posts (thread replies stay open to every member).
    posting_policy: PostingPolicy | None = None
    # M15b: public → private (owner or admin), private → public (admin only).
    type: Literal["public", "private"] | None = None
    # M24: administrators mark a channel as someone's times, or null to unmark it.
    times_owner_id: UUID | None = None
    # CF1 (docs/CHANNEL_FILES.md §9): whether files posted here go into the channel's drive:
    # true / false, or null to follow the workspace (sent explicitly). Owners and those who
    # manage the channel; it applies to later posts only.
    files_to_drive: bool | None = None
    # M244 (docs/SECURITY.md §3.1): whether guests may find and join this public channel
    # themselves. Administrators and managers (channels.manage); public channels only, a times
    # too since M249 (409 guest_joinable_invalid).
    guest_joinable: bool | None = None


class MembershipOut(BaseModel):
    role: str
    joined_at: datetime


class LastMessageOut(BaseModel):
    """M49: a conversation's newest message as one line (MOBILE_UI.md §7.1, the DM list's
    preview). Only top-level messages and replies also sent to the channel count; deleted ones
    do not. The clients put the prefix (あなた: / the sender's name) in front."""

    id: UUID
    sender_id: UUID
    type: str  # "user" | "system" (a system message's text goes without a prefix)
    seq: int
    # notification_text() with mention names, else attachment_text(): the push body's rule.
    excerpt: str
    has_attachments: bool
    created_at: datetime


class ChannelOut(BaseModel):
    id: UUID
    type: ChannelType
    name: str | None
    topic: str | None
    purpose: str | None
    archived: bool
    created_by: UUID | None
    last_seq: int
    last_message_at: datetime | None
    created_at: datetime
    updated_at: datetime
    membership: MembershipOut | None
    dm_user_ids: list[UUID] | None
    # Filled by the sync module for the requesting user (bootstrap); None elsewhere.
    notification: NotificationPreferenceOut | None = None
    read_state: ReadStateOut | None = None
    # M11h: how many people are in the channel (browser, intro); None where not computed.
    member_count: int | None = None
    # M15a: "owners" = an announcement channel (only owners / admins start top-level posts).
    posting_policy: PostingPolicy = "everyone"
    # M24: whose times this is; others see it as quiet unread (SYNC_PROTOCOL.md §10.5).
    times_owner_id: UUID | None = None
    # M41: the conversation's canvas tab (CANVAS.md §4.3). Filled by bootstrap only (null
    # elsewhere); afterwards the canvas.* events carry is_channel_tab.
    canvas_tab_id: UUID | None = None
    # CF1 (docs/CHANNEL_FILES.md §9): the owner's choice whether posted files go into the
    # channel's drive (null: the workspace's channel_files_to_drive decides; always null for a
    # DM). files_to_drive_effective is what applies now; filled in GET /channels/{id} and the
    # answer of PATCH /channels/{id} (null elsewhere: files_to_drive ?? the workspace setting).
    files_to_drive: bool | None = None
    files_to_drive_effective: bool | None = None
    # M244 (docs/SECURITY.md §3.1): guests find this channel in their browser and join it
    # themselves (always false for a private channel, a DM and a times).
    guest_joinable: bool = False
    # M245 (docs/MEMBERSHIP.md §7): the channel this archived one was merged into (null otherwise).
    merged_into_id: UUID | None = None
    # M49: only in answers to a member (bootstrap, GET /channels, GET /channels/{id}, POST /dms);
    # null there = no message yet. Always null elsewhere (other responses, channel.* events,
    # non-members): clients keep the one they hold (SYNC_PROTOCOL.md §7.8).
    last_message: LastMessageOut | None = None


class ChannelMerge(BaseModel):
    """M245 (docs/MEMBERSHIP.md §7): merge these channels into the one in the path. `dry_run`
    answers what would happen and changes nothing."""

    model_config = ConfigDict(extra="forbid")

    source_ids: list[UUID] = Field(min_length=1, max_length=20)
    dry_run: bool = False


class ChannelMergeOut(BaseModel):
    """The channel merged into, the merged ones (archived unless a dry run), and the people added
    to it (their number and how many are guests)."""

    channel: ChannelOut
    sources: list[ChannelOut]
    added_count: int
    guest_count: int
    dry_run: bool


class MemberOut(BaseModel):
    user_id: UUID
    role: str
    joined_at: datetime


class MemberAdd(BaseModel):
    user_id: UUID


class MembersAdd(BaseModel):
    """M88: POST /channels/{id}/members/batch — several people in one action (one line
    「A が B、C を追加しました」 instead of one per person)."""

    model_config = ConfigDict(extra="forbid")

    user_ids: list[UUID] = Field(min_length=1, max_length=50)


class MemberRoleUpdate(BaseModel):
    """L4: PATCH /channels/{id}/members/{user_id}."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["owner", "member"]


class DmCreate(BaseModel):
    user_ids: list[UUID] = Field(min_length=1, max_length=9)


class ChannelReadStateOut(BaseModel):
    """One channel's read state after POST /channels/read-all (M12a)."""

    channel_id: UUID
    last_read_seq: int
    unread_count: int
    mention_count: int
    first_unread_at: datetime | None = None
