from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.auth.models import Device, UserSession
from app.modules.users.schemas import UserMe

Platform = Literal["ios", "android", "desktop", "web"]  # web (M12j): the browser build
PushProvider = Literal["apns", "fcm", "none"]
PushEnvironment = Literal["sandbox", "production"]


class DeviceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_name: str | None = Field(default=None, max_length=80)
    app_version: str | None = Field(default=None, max_length=40)
    # Push registration (PUSH_NOTIFICATIONS.md §3). Sending push_token = null removes the token.
    push_provider: PushProvider | None = None
    push_token: str | None = Field(default=None, min_length=1, max_length=4096)
    push_environment: PushEnvironment | None = None
    # docs/PUSH_RELAY.md §4: instead of push_token on a server whose GET /server has `push_relay`:
    # the handle and tag the relay made for this device and that server's key. Such a server
    # ignores push_token, and every other server ignores these.
    push_relay_handle: str | None = Field(
        default=None, max_length=2600, pattern=r"^trh1\.[A-Za-z0-9_-]+$", repr=False
    )
    push_relay_tag: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{20,64}$")

    @model_validator(mode="after")
    def _handle_with_its_tag(self) -> "DeviceUpdate":
        if (self.push_relay_handle is None) != (self.push_relay_tag is None):
            raise ValueError("push_relay_handle and push_relay_tag go together")
        if self.push_relay_handle is not None and self.push_provider not in ("apns", "fcm"):
            raise ValueError("push_relay_handle needs push_provider")
        return self


class DeviceCreate(DeviceUpdate):
    platform: Platform


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=32)
    password: str = Field(max_length=128, repr=False)
    device: DeviceCreate
    # M12i: the authenticator (or recovery) code when the account has 2FA; 401 totp_required asks
    # for it after the password was accepted.
    totp_code: str | None = Field(default=None, max_length=16, repr=False)


class RefreshRequest(BaseModel):
    # Omitted by the browser client, whose token is the HttpOnly cookie (auth.web_session, M12j).
    refresh_token: str | None = Field(default=None, min_length=1, max_length=256, repr=False)


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # M214 (docs/SIGN_IN.md §5.7): omitted by an account without a password, which sets one
    # instead (within the re-authentication window); required (422 invalid_password) otherwise.
    current_password: str | None = Field(default=None, max_length=128, repr=False)
    # The minimum length is a server setting (password_min_length) checked in the service.
    new_password: str = Field(min_length=1, max_length=128, repr=False)


class DeviceOut(BaseModel):
    id: UUID
    platform: str
    device_name: str | None
    app_version: str | None
    enabled: bool
    disabled_reason: str | None
    push_provider: str
    push_environment: str | None
    push_registered: bool
    last_seen_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TokenResponse(BaseModel):
    access_token: str = Field(repr=False)
    refresh_token: str = Field(repr=False)
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    session_id: UUID
    device: DeviceOut
    user: UserMe


class SessionOut(BaseModel):
    id: UUID
    device: DeviceOut
    current: bool
    last_ip: str | None
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime


def to_device_out(device: Device) -> DeviceOut:
    return DeviceOut(
        id=device.id,
        platform=device.platform,
        device_name=device.device_name,
        app_version=device.app_version,
        enabled=device.enabled,
        disabled_reason=device.disabled_reason,
        push_provider=device.push_provider,
        push_environment=device.push_environment,
        push_registered=device.push_registered,
        last_seen_at=device.last_seen_at,
        created_at=device.created_at,
        updated_at=device.updated_at,
    )


def to_session_out(session: UserSession, device: Device, current_id: UUID) -> SessionOut:
    return SessionOut(
        id=session.id,
        device=to_device_out(device),
        current=session.id == current_id,
        last_ip=session.last_ip,
        created_at=session.created_at,
        last_used_at=session.last_used_at,
        expires_at=session.expires_at,
    )
