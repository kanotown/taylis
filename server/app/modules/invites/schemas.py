from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.admin.schemas import USERNAME_PATTERN, Role
from app.modules.auth.schemas import DeviceCreate
from app.modules.invites.models import Invite
from app.modules.lab.schemas import Affiliation, Grade, LabPreset, Rank
from app.modules.sso.schemas import SsoClaim

InviteStatus = Literal["active", "expired", "exhausted", "revoked"]
# M214 (docs/SIGN_IN.md §5.6): a join link makes an account; a recovery link sets a sign-in method
# of one existing account.
InviteKind = Literal["join", "recover"]


class InviteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role = "member"
    # Joined on acceptance: public channels, or private ones the issuing admin belongs to.
    channel_ids: list[UUID] = Field(default_factory=list, max_length=20)
    note: str | None = Field(default=None, max_length=80, description="Who it is for")
    max_uses: int | None = Field(default=1, ge=1, le=100, description="null = unlimited")
    expires_in_hours: int = Field(default=168, ge=1, le=720)
    # L7: put the new account on the lab roster (and make its times); e.g. 「2027 年度 B4」.
    lab: LabPreset | None = None


class InviteOut(BaseModel):
    id: UUID
    created_by: UUID
    role: str
    channel_ids: list[UUID]
    note: str | None
    max_uses: int | None
    use_count: int
    used_by: list[UUID]
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime
    status: InviteStatus
    lab: LabPreset | None = None
    # M214: "recover" = an administrator's recovery link for `target_user_id` (the list shows
    # 「復帰：@taro」); its role, channels and roster line are unused.
    kind: InviteKind = "join"
    target_user_id: UUID | None = None


class InviteCreated(BaseModel):
    """The token is shown once; clients build `<server>/invite/<token>` from it."""

    invite: InviteOut
    token: str = Field(repr=False)


class InviteLabPreview(BaseModel):
    """L7: the roster line the invitee will get, for the acceptance screen."""

    affiliation: Affiliation
    rank: Rank | None
    grade: Grade | None
    supervisor_name: str | None
    times: bool


class InviteAccountOut(BaseModel):
    """M214: the account a recovery link sets a sign-in method of."""

    username: str
    display_name: str


class InviteMethodsOut(BaseModel):
    """M214: how one can join (or recover) on this server. Apple only shows in the iOS app."""

    password: bool = True
    google: bool
    apple: bool


class InvitePreviewOut(BaseModel):
    """What an invitee sees before choosing a username (no login)."""

    invited_by: str
    role: str
    channels: list[str]
    expires_at: datetime
    password_min_length: int
    lab: InviteLabPreview | None = None
    # M214 (docs/SIGN_IN.md §5.6): join or recover (the latter names the account, has no role,
    # channels or roster line), and the ways to do it here.
    kind: InviteKind = "join"
    account: InviteAccountOut | None = None
    methods: InviteMethodsOut = Field(
        default_factory=lambda: InviteMethodsOut(google=False, apple=False)
    )


class InviteAccept(BaseModel):
    """`password` or `sso` (a claim ticket of Google / Apple; M214), exactly one."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(pattern=USERNAME_PATTERN)
    display_name: str = Field(min_length=1, max_length=80)
    # The minimum length is a server setting (password_min_length) checked in the service.

    @field_validator("display_name")
    @classmethod
    def _display_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("display_name must not be blank")
        return cleaned

    password: str | None = Field(default=None, min_length=1, max_length=128, repr=False)
    sso: SsoClaim | None = None
    device: DeviceCreate

    @model_validator(mode="after")
    def _one_method(self) -> "InviteAccept":
        if (self.password is None) == (self.sso is None):
            raise ValueError("give either password or sso")
        return self


class InviteRecover(BaseModel):
    """M214: a recovery link's new password, or the claim ticket of the account to link."""

    model_config = ConfigDict(extra="forbid")

    password: str | None = Field(default=None, min_length=1, max_length=128, repr=False)
    sso: SsoClaim | None = None
    device: DeviceCreate

    @model_validator(mode="after")
    def _one_method(self) -> "InviteRecover":
        if (self.password is None) == (self.sso is None):
            raise ValueError("give either password or sso")
        return self


def status_of(invite: Invite, now: datetime) -> InviteStatus:
    if invite.revoked_at is not None:
        return "revoked"
    if invite.expires_at <= now:
        return "expired"
    if invite.max_uses is not None and invite.use_count >= invite.max_uses:
        return "exhausted"
    return "active"


def to_invite_out(invite: Invite, now: datetime) -> InviteOut:
    return InviteOut(
        id=invite.id,
        created_by=invite.created_by,
        role=invite.role,
        channel_ids=list(invite.channel_ids or []),
        note=invite.note,
        max_uses=invite.max_uses,
        use_count=invite.use_count,
        used_by=list(invite.used_by or []),
        expires_at=invite.expires_at,
        revoked_at=invite.revoked_at,
        created_at=invite.created_at,
        status=status_of(invite, now),
        lab=LabPreset.model_validate(invite.lab_preset) if invite.lab_preset else None,
        kind="recover" if invite.is_recovery else "join",
        target_user_id=invite.target_user_id,
    )
