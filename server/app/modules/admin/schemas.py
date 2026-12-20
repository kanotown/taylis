from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.users.models import User
from app.modules.users.schemas import USERNAME_PATTERN as USERNAME_PATTERN

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
# guest (M13e): restricted to their channels; manager (M142, docs/ROLES.md): 「運営」, daily
# operations. app/core/roles.py ASSIGNABLE_ROLES is the same list.
Role = Literal["admin", "manager", "member", "guest"]
# M214 (docs/SIGN_IN.md §5.8): the kinds of sign-in method in the administrators' list.
SignInMethodKind = Literal["password", "google_organization", "google_personal", "apple"]


class AdminUserCreate(BaseModel):
    username: str = Field(pattern=USERNAME_PATTERN)
    display_name: str = Field(min_length=1, max_length=80)
    email: str | None = Field(default=None, max_length=254, pattern=EMAIL_PATTERN)
    role: Role = "member"


class AdminUserUpdate(BaseModel):
    role: Role | None = None
    deactivated: bool | None = None
    # M96: rename anyone (bots too), without the self-service limit; 409 username_taken /
    # username_reserved.
    username: str | None = Field(default=None, pattern=USERNAME_PATTERN)
    # M142 (docs/ROLES.md §5): someone else's display name and title. The fields above need
    # users.manage (administrators); these users.edit_profile (managers too, for members and
    # guests only). title: null clears it; omitted keeps it.
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    title: str | None = Field(default=None, max_length=80)


class AdminUserOut(BaseModel):
    id: UUID
    username: str
    display_name: str
    # M142: the title (profile card), which managers may edit too.
    title: str | None = None
    # Null for a manager's list (docs/ROLES.md §4.4), as are the times below.
    email: str | None
    role: str
    must_change_password: bool
    totp_enabled: bool = False  # M12i
    deactivated_at: datetime | None
    created_at: datetime
    updated_at: datetime
    # M116 (docs/ANALYTICS.md §2): the last sign-in and the last use of an app (null = never).
    last_login_at: datetime | None = None
    last_active_at: datetime | None = None
    # M214 (docs/SIGN_IN.md §5.8), administrators (users.manage) only: the kinds of sign-in
    # method the account has (password / google_organization / google_personal / apple, in that
    # order) and whether any of them signs in on this server now. Null for anyone else.
    sign_in_methods: list[SignInMethodKind] | None = None
    can_sign_in: bool | None = None
    # M242 (docs/SIGN_IN.md §16.6), administrators only (null for anyone else): made by accepting
    # an invite link (not a recovery link); only such an account can be merged into an old one.
    joined_by_invite: bool | None = None


class AccountMergeRequest(BaseModel):
    """M242 (docs/SIGN_IN.md §16.6): the old account (B) the new one in the path merges into."""

    target_id: UUID


class MergeChannelOut(BaseModel):
    id: UUID
    name: str


class AccountMergePreviewOut(BaseModel):
    """M242 (docs/SIGN_IN.md §16.6): what merging `source` (the new account, A) into `target`
    (the old one, B) would do; nothing is written."""

    source: AdminUserOut
    target: AdminUserOut
    # The source's role: the target takes it (and is active again).
    role_after: Role
    # The kinds of sign-in method that move to the target, in the administrators' list's order.
    sign_in_methods: list[SignInMethodKind]
    # The source's password (and second factor) replaces the target's.
    password_moves: bool
    # Public and private channels the target joins; those it leaves (only when it becomes a
    # guest: the ones the source is not in, except its own times), by name.
    channels_joined: list[MergeChannelOut]
    channels_left: list[MergeChannelOut]
    # The source's DMs and group DMs that move, and those that stay with it (the target already
    # has one with the same people, or is in it).
    dms_moved: int
    dms_kept: int
    # The source's live posts and reactions that become the target's.
    messages: int
    reactions: int


class AdminUserCreated(BaseModel):
    user: AdminUserOut
    temporary_password: str


class TemporaryPasswordOut(BaseModel):
    temporary_password: str


def to_admin_out(user: User, *, totp_enabled: bool = False, private: bool = True) -> AdminUserOut:
    """`private` False (a manager, docs/ROLES.md §4.4): no e-mail, sign-in / activity times or
    second-factor state."""
    return AdminUserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        title=user.title,
        email=user.email if private else None,
        role=user.role,
        must_change_password=user.must_change_password,
        totp_enabled=totp_enabled and private,
        deactivated_at=user.deactivated_at,
        created_at=user.created_at,
        updated_at=user.updated_at,
        last_login_at=user.last_login_at if private else None,
        last_active_at=user.last_active_at if private else None,
    )


class DesktopPlacesReset(BaseModel):
    """POST /admin/desktop-places/reset (2026-12-20, docs/MOBILE_UI.md §35.7)."""

    model_config = ConfigDict(extra="forbid")

    # True: only count whose placements would go back (the confirmation), change nothing.
    dry_run: bool = False


class DesktopPlacesResetOut(BaseModel):
    # The accounts that had placed something themselves (and, unless a dry run, no longer have).
    count: int
