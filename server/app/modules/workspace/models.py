import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base
from app.core.time import utcnow


class WorkspaceIdentity(Base):
    """The one row naming this deployment (WORKSPACES.md §3): clients route pushes by its id."""

    __tablename__ = "workspace_identity"

    singleton: Mapped[bool] = mapped_column(Boolean, primary_key=True, default=True)
    id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )

    __table_args__ = (CheckConstraint("singleton", name="workspace_identity_singleton"),)


class WorkspaceSettings(Base):
    """Workspace-wide switches an administrator sets (M88, docs/MEMBERSHIP.md §3). One row; a
    missing row reads as the defaults (a database restored from before M88, the tests)."""

    __tablename__ = "workspace_settings"

    singleton: Mapped[bool] = mapped_column(Boolean, primary_key=True, default=True)
    # 「参加・退出の表示」: join / leave lines in public and private channels.
    show_membership_messages: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    # 「参加前にチャンネルの中を見られる」: M27's preview of a public channel before joining.
    preview_before_join: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    # 「既定のチャンネル」 (M90, MEMBERSHIP.md §6): public channels every new non-guest account
    # joins, in order. None = never set (SSO_DEFAULT_CHANNELS still applies to Google sign-in).
    default_channel_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(Uuid))
    # M93 (WORKSPACES.md §3.4): the workspace's icon, a 256px square PNG in the object store
    # (`workspace-icon/<uuid7>`). The key's last part is the version clients cache by. None: the
    # clients draw the letter tile.
    icon_key: Mapped[str | None] = mapped_column(Text)
    # M117's meeting service, retired by M130 (docs/CALLS.md §11): always NULL and never read; the
    # column goes in M136.
    meeting_base_url: Mapped[str | None] = mapped_column(Text)
    # M130 (docs/CALLS.md §5.1): the administrator's 「アプリ内通話」 switch. It only works on a
    # server with LiveKit configured.
    in_app_calls_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    # M163 (docs/DRIVE.md §9): the drive's external share links. Off: every link stops (none is
    # removed, so they work again when it is turned back on). The longest expiry a new link may
    # have, in days (NULL: links without an expiry are allowed). Whether a password is required.
    drive_external_links_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    drive_link_max_days: Mapped[int | None] = mapped_column(
        Integer, default=90, server_default=text("90")
    )
    drive_link_password_required: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # M241 (docs/AI.md §15.14): 「メンバーも定期のしごとを作れる」. Off: members' scheduled AI tasks
    # are not planned, and members cannot make, change or run them (they can pause and delete).
    ai_member_tasks_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    # M236 (docs/WIKI.md §34.25): Docs pages' public links 「リンクで公開」, the same three as the
    # drive's: off stops every link (none is removed), the longest expiry in days (NULL: links
    # without an expiry are allowed), whether a password is required.
    wiki_links_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    wiki_link_max_days: Mapped[int | None] = mapped_column(
        Integer, default=90, server_default=text("90")
    )
    wiki_link_password_required: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # CF1 (docs/CHANNEL_FILES.md §9): files posted in public and private channels go into the
    # channel's drive (a channel's own channels.files_to_drive overrides it).
    channel_files_to_drive: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    # M195-1 (docs/MCP.md §2): 「Claude などの AI とつなぐ（MCP）」. Off: /mcp refuses every call
    # and no token can be made (the tokens stay and work again when it is turned back on).
    mcp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Private channels, DMs and group DMs reach the AI through /mcp only when this is on.
    mcp_allow_private: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # M258 (docs/MOBILE_UI.md §35.6): the workspace's own default placement of the desktop's places
    # ({"items": [{key, place}]}, like users.desktop_places' items). null: the clients' default.
    # A person's own placement of a place wins; the places they never placed follow this.
    default_desktop_places: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (CheckConstraint("singleton", name="workspace_settings_singleton"),)
