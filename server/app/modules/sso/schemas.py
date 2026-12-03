from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.auth.schemas import DeviceCreate

# base64url without padding: a verifier is 43-128 characters (RFC 7636), its SHA-256 is 43.
VERIFIER_PATTERN = r"^[A-Za-z0-9_-]{43,128}$"
CHALLENGE_PATTERN = r"^[A-Za-z0-9_-]{43}$"
SsoPlatform = Literal["web", "desktop", "ios", "android"]
# M214 (docs/SIGN_IN.md §5.2): `login` signs in; `claim` only proves which external account the
# person signed in with, for an invite, a recovery link, the settings or a re-authentication.
SsoPurpose = Literal["login", "claim"]
SsoProvider = Literal["google", "apple"]
IdentityKind = Literal["organization", "personal"]
# The codes a failed sign-in returns to the app with (docs/SSO.md §3; M214 the last two).
SsoErrorCode = Literal[
    "cancelled",
    "expired",
    "domain_not_allowed",
    "email_not_verified",
    "not_registered",
    "account_disabled",
    "provider_error",
    "identity_not_linked",
    "app_update_required",
]


class ProviderMethod(BaseModel):
    enabled: bool
    # The Workspace domains the server accepts (SSO_GOOGLE_ALLOWED_DOMAINS); empty when disabled.
    # The login button names the organisation from these (App Store guideline 4.8: an
    # organisational-account login, not a consumer social login).
    domains: list[str] = Field(default_factory=list)
    # The administrator's name for the organisation (SSO_GOOGLE_LABEL), shown instead of the domain.
    label: str | None = None
    # M214 (docs/SIGN_IN.md §5.1): "invite" = personal Google accounts that an invite, a recovery
    # link or the settings linked sign in too (the button reads 「Google でログイン」, and the iOS
    # app shows Sign in with Apple beside it). Older servers have no such field (= "off").
    personal: Literal["off", "invite"] = "off"


class AppleMethod(BaseModel):
    """M214: Sign in with Apple, for the iOS / iPadOS app only (docs/SIGN_IN.md §5.3)."""

    enabled: bool


class AuthMethodsOut(BaseModel):
    """Which sign-in buttons the login screen shows (M48; M214 `apple`, `google.personal`)."""

    password: bool = True
    google: ProviderMethod
    apple: AppleMethod = Field(default_factory=lambda: AppleMethod(enabled=False))


class SsoExchange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket: str = Field(min_length=1, max_length=128, repr=False)
    verifier: str = Field(pattern=VERIFIER_PATTERN, repr=False)
    device: DeviceCreate


class SsoClaim(BaseModel):
    """A claim ticket (M214, docs/SIGN_IN.md §5.5) and the verifier of the app that started it."""

    model_config = ConfigDict(extra="forbid")

    ticket: str = Field(min_length=1, max_length=128, repr=False)
    verifier: str = Field(pattern=VERIFIER_PATTERN, repr=False)


class TicketInfoOut(BaseModel):
    """Which external account a claim ticket proves, for the invite screen
    「Google（taro@gmail.com）で参加します」 and the display name's first value (`name`: Apple
    gives it only on the first consent)."""

    provider: SsoProvider
    kind: IdentityKind
    email: str | None
    is_private_email: bool
    name: str | None


class AppleNonceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: SsoPlatform
    challenge: str = Field(pattern=CHALLENGE_PATTERN)
    purpose: SsoPurpose = "login"


class AppleNonceOut(BaseModel):
    """The app checks `iss` is the server it is connected to, then hands Apple
    hex(SHA-256("taylis-apple-v1|" + iss + "|" + nonce)) as the request's nonce."""

    request_id: str
    nonce: str = Field(repr=False)
    iss: str
    expires_in: int


class AppleVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1, max_length=128)
    identity_token: str = Field(min_length=1, max_length=8192, repr=False)
    # Apple names the person on the first consent only; the app formats it
    # (PersonNameComponentsFormatter). Only a claim ticket keeps it (the display name's first
    # value).
    full_name: str | None = Field(default=None, max_length=200)


class TicketOut(BaseModel):
    """A login ticket (POST /auth/sso/exchange) or a claim ticket, as the request asked."""

    ticket: str = Field(repr=False)


# --- sign-in methods (M214, docs/SIGN_IN.md §5.7 and §5.8) ----------------------------------


class PasswordMethodOut(BaseModel):
    set: bool
    totp: bool  # two-factor authentication (the password's only: SIGN_IN.md §12 3)


class IdentityOut(BaseModel):
    id: UUID
    provider: SsoProvider
    kind: IdentityKind
    email: str | None
    is_private_email: bool = False
    # Apple's user ID, in the person's own list only: the iOS app compares it with the device's
    # Apple ID before it revokes (§6.2). Never in the administrator's.
    subject: str | None = None
    created_at: datetime
    last_login_at: datetime | None
    # Whether this server signs in with it now (§2): Google / Apple on, the domain still allowed.
    usable: bool


class SignInMethodsOut(BaseModel):
    password: PasswordMethodOut
    identities: list[IdentityOut]
    # Until when this session may link and unlink without proving who it is again (POST
    # /auth/reauth); null = it has to first. Always null in the administrator's view.
    reauth_until: datetime | None = None


class ReauthRequest(BaseModel):
    """`{password, totp_code?}` or `{sso: {ticket, verifier}}` (a claim of an external account
    linked to me)."""

    model_config = ConfigDict(extra="forbid")

    password: str | None = Field(default=None, max_length=128, repr=False)
    totp_code: str | None = Field(default=None, max_length=16, repr=False)
    sso: SsoClaim | None = None

    @model_validator(mode="after")
    def _one(self) -> "ReauthRequest":
        if (self.password is None) == (self.sso is None):
            raise ValueError("give either password or sso")
        return self


class ReauthOut(BaseModel):
    reauth_until: datetime


class PasswordRemove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(max_length=128, repr=False)
    totp_code: str | None = Field(default=None, max_length=16, repr=False)


class RecoveryInviteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expires_in_hours: int = Field(default=72, ge=1, le=168)


class SignInReminder(BaseModel):
    """The rollover's 「ログイン方法を追加するよう DM で知らせる」 (§5.8)."""

    model_config = ConfigDict(extra="forbid")

    user_ids: list[UUID] = Field(min_length=1, max_length=200)


class SignInReminderOut(BaseModel):
    sent: int  # DMs sent now
    skipped: int  # not (or no longer) able to sign in only with an organisation's Google account
