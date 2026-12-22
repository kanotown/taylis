from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.users.schemas import MAX_NAV_ITEMS, DesktopPlace


class PushRelayOut(BaseModel):
    """docs/PUSH_RELAY.md §4: this server pushes through the open relay. The app has a handle made
    there for `server_key`, if `url` is the relay it was built with, and registers that instead of
    its push token."""

    url: str
    server_key: str


class ServerInfoOut(BaseModel):
    # Always "chikuwachat": the add-workspace dialog tells our server from any other site.
    product: Literal["chikuwachat"] = "chikuwachat"
    # Also in every push payload, so a notification opens the right workspace.
    workspace_id: UUID
    # The name for the switcher (WORKSPACE_NAME, else the application name).
    name: str
    api_version: str
    # M93 (WORKSPACES.md §3.4): the icon's version, or null when there is none (the letter tile).
    # The picture is GET /server/icon?v=<icon_version>, public like this answer.
    icon_version: str | None = None
    push_relay: PushRelayOut | None = None


class InAppCallsOut(BaseModel):
    """M130 (docs/CALLS.md §5.1). `enabled`: the administrator's switch is on and this server has
    LiveKit configured. `video` / `screen_share` follow `enabled` in v1 (kept apart so that an
    administrator can turn them off later)."""

    enabled: bool = False
    video: bool = False
    screen_share: bool = False


class WorkspaceDesktopPlaces(BaseModel):
    """M258 (docs/MOBILE_UI.md §35.6): the workspace's default spot of each desktop place (the
    places rail, a sidebar row, or only under 「その他」). Keys not listed take the clients' own
    default; a person's own placement of a key wins over this."""

    model_config = ConfigDict(extra="forbid")

    items: list[DesktopPlace] = Field(default_factory=list, max_length=MAX_NAV_ITEMS)

    @field_validator("items")
    @classmethod
    def place_keys_are_distinct(cls, value: list[DesktopPlace]) -> list[DesktopPlace]:
        if len({item.key for item in value}) != len(value):
            raise ValueError("Place keys must be distinct")
        return value


class WorkspaceSettingsOut(BaseModel):
    """M88 (docs/MEMBERSHIP.md §3): the switches every client needs (bootstrap, and the event
    workspace.settings_updated)."""

    # 「参加・退出の表示」: new join / leave lines are written (existing ones always stay).
    show_membership_messages: bool = True
    # 「参加前にチャンネルの中を見られる」: a public channel's messages, threads and files can be
    # read before joining it (M27). False: 403 preview_disabled, search keeps to one's channels.
    preview_before_join: bool = True
    # M93 (WORKSPACES.md §3.4): the workspace icon's version (null: none); a change reaches the
    # signed-in devices through workspace.settings_updated, so the rail follows at once.
    icon_version: str | None = None
    # M130 (docs/CALLS.md §5.1): in-app calls (LiveKit). New clients show 🎧 when `enabled`.
    in_app_calls: InAppCallsOut = InAppCallsOut()
    # M117's meeting links, retired by M130 (docs/CALLS.md §11): always false and null, so that
    # the released M117 clients hide their 📞. New clients do not read them.
    calls_enabled: bool = False
    meeting_base_url: str | None = None
    # CF1 (docs/CHANNEL_FILES.md §9): files posted in public and private channels go into the
    # channel's drive (「投稿のファイル」), unless the channel's owner chose otherwise
    # (ChannelOut.files_to_drive).
    channel_files_to_drive: bool = True
    # M195-1 (docs/MCP.md §2): 「Claude などの AI とつなぐ（MCP）」 is on (people can make tokens
    # and /mcp answers), and whether private channels, DMs and group DMs reach it too.
    mcp_enabled: bool = False
    mcp_allow_private: bool = False
    # M258 (docs/MOBILE_UI.md §35.6): the administrator's default placement of the desktop's
    # places, null while none was set (the clients' own default).
    default_desktop_places: WorkspaceDesktopPlaces | None = None


# M90: at most this many default channels (a long list would bury a newcomer's sidebar).
MAX_DEFAULT_CHANNELS = 20


class DefaultChannelOut(BaseModel):
    id: UUID
    name: str


class AdminWorkspaceSettingsOut(WorkspaceSettingsOut):
    """GET / PATCH /admin/workspace-settings: the settings and who changed them last."""

    updated_at: datetime | None = None
    updated_by: UUID | None = None
    # M130: the administrator's 「アプリ内通話」 switch as saved (in_app_calls.enabled also needs
    # LiveKit on the server).
    in_app_calls_enabled: bool = True
    # M90 「既定のチャンネル」 (docs/MEMBERSHIP.md §6): the public channels every new non-guest
    # account joins, in order. Only channels that are still public and not archived are listed.
    default_channel_ids: list[UUID] = []
    default_channels: list[DefaultChannelOut] = []
    # False until an administrator saves the list once (even empty): until then Google sign-in's
    # auto-provisioned accounts still join SSO_DEFAULT_CHANNELS (deprecated), shown here.
    default_channels_set: bool = False
    legacy_sso_default_channels: list[str] = []
    # M241 (docs/AI.md §15.14): 「メンバーも定期の仕事を作れる」 (clients read
    # /ai/status's member_tasks).
    ai_member_tasks_enabled: bool = True


class WorkspaceSettingsUpdate(BaseModel):
    """PATCH /admin/workspace-settings: only the fields sent change."""

    model_config = ConfigDict(extra="forbid")

    show_membership_messages: bool | None = None
    preview_before_join: bool | None = None
    # M90: the whole ordered list (send [] to clear). Each must be a public, non-archived channel
    # (422 default_channel_not_found / default_channel_not_public / default_channel_archived);
    # repeats are dropped.
    default_channel_ids: list[UUID] | None = Field(default=None, max_length=MAX_DEFAULT_CHANNELS)
    # M130 (docs/CALLS.md §5.1): 「アプリ内通話」. Turning it off ends no call in progress; it
    # only stops new ones.
    in_app_calls_enabled: bool | None = None
    # CF1 (docs/CHANNEL_FILES.md §9): 「チャンネルに投稿したファイルをチャンネルのドライブに
    # 保存する」; later posts only.
    channel_files_to_drive: bool | None = None
    # M195-1 (docs/MCP.md §2): turning MCP off stops /mcp at once (tokens stay, unusable until it
    # is on again); turning private off hides private channels, DMs and group DMs from the next
    # call on.
    mcp_enabled: bool | None = None
    mcp_allow_private: bool | None = None
    # M241 (docs/AI.md §15.14): off stops members' scheduled AI tasks (none is removed).
    ai_member_tasks_enabled: bool | None = None
    # M258 (docs/MOBILE_UI.md §35.6): 「アイコン列の既定」, the whole list; `{"items": []}` goes
    # back to the clients' own default.
    default_desktop_places: WorkspaceDesktopPlaces | None = None
    # M117's meeting service, retired (docs/CALLS.md §11): sending it at all (an M117 desktop's
    # admin screen) is refused with 409 meeting_links_retired rather than silently dropped.
    meeting_base_url: str | None = None


class DefaultChannelsApply(BaseModel):
    """POST /admin/workspace-settings/apply-default-channels (M90)."""

    model_config = ConfigDict(extra="forbid")

    # True: only count who would be added (the confirmation), change nothing.
    dry_run: bool = False


class DefaultChannelApplied(BaseModel):
    id: UUID
    name: str
    # People added to this channel (or who would be, with dry_run).
    added: int


class DefaultChannelsApplyOut(BaseModel):
    dry_run: bool
    # Distinct people added to at least one channel, and the memberships made in all.
    users: int
    memberships: int
    channels: list[DefaultChannelApplied]
