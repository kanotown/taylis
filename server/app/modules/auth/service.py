"""Device-bound authentication, token rotation and session revocation (SECURITY.md §2)."""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, conflict, not_found, unauthorized
from app.core.security import (
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.audit import service as audit
from app.modules.auth import repository as repo
from app.modules.auth.models import Device, UserSession
from app.modules.auth.schemas import (
    DeviceCreate,
    DeviceOut,
    DeviceUpdate,
    LoginRequest,
    PasswordChange,
    SessionOut,
    TokenResponse,
    to_device_out,
    to_session_out,
)
from app.modules.mcp import tokens as mcp_tokens
from app.modules.totp import service as totp
from app.modules.users import service as users
from app.modules.users.models import User
from app.modules.users.schemas import to_user_me

log = logging.getLogger("app.auth")

_MARK_LOGIN = text(
    "UPDATE users SET last_login_at = :now, "
    "last_active_at = GREATEST(COALESCE(last_active_at, :now), :now) WHERE id = :id"
)


@dataclass(frozen=True)
class AuthContext:
    user: User
    session: UserSession


def _require_valid(session: UserSession, user: User | None, now: datetime) -> None:
    if session.revoked_at is not None or user is None or not user.is_active:
        raise unauthorized("session_revoked", "Session revoked")
    if session.expires_at <= now:
        raise unauthorized("session_expired", "Session expired")


async def authenticate(db: AsyncSession, token: str, settings: Settings) -> AuthContext:
    claims = decode_access_token(token, settings.secret_key)
    session = await repo.get_session(db, claims.session_id)
    if session is None or session.user_id != claims.user_id:
        raise unauthorized("invalid_token", "Invalid access token")
    user = await users.get_user(db, session.user_id)
    _require_valid(session, user, utcnow())
    assert user is not None
    return AuthContext(user=user, session=session)


def _token_response(
    user: User,
    session: UserSession,
    device: Device,
    refresh_token: str,
    settings: Settings,
    now: datetime,
) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(
            user_id=user.id,
            session_id=session.id,
            secret=settings.secret_key,
            ttl_seconds=settings.access_token_ttl_seconds,
            now=now,
        ),
        refresh_token=refresh_token,
        expires_in=settings.access_token_ttl_seconds,
        session_id=session.id,
        device=to_device_out(device),
        user=to_user_me(user),
    )


async def login(
    db: AsyncSession,
    data: LoginRequest,
    settings: Settings,
    ip: str | None,
    *,
    locale: str | None = None,
) -> TokenResponse:
    # All mutations lock user before sessions, so login cannot race a password reset.
    user = await users.get_by_username(db, data.username, for_update=True)
    valid_password = await verify_password(user.password_hash if user else None, data.password)
    if not valid_password or user is None or not user.is_active or user.role == "bot":
        log.warning("login failed", extra={"ip": ip})  # bots (M13a) only post via their webhook
        raise unauthorized("invalid_credentials", "Invalid username or password")
    now = utcnow()
    await totp.check_login(
        db, user.id, data.totp_code, now
    )  # M12i: 401 totp_required / invalid_totp
    return await open_session(
        db, user, data.device, settings, ip, now, locale=locale, auth_method="password"
    )


async def open_session(
    db: AsyncSession,
    user: User,
    device_data: DeviceCreate,
    settings: Settings,
    ip: str | None,
    now: datetime,
    *,
    locale: str | None = None,
    auth_method: str | None = None,
    proven: bool = True,
) -> TokenResponse:
    """A new device and session for an authenticated user, committed (password login, M48 SSO).
    `locale`: the app's language (Accept-Language, M115), for pushes to the device.

    M214 (docs/SIGN_IN.md §5.7): `auth_method` (password | google | apple | device) is recorded,
    and a session the person opened by proving who they are (`proven`: every sign-in but M219's
    approval from another device) may link and unlink sign-in methods for 10 minutes."""
    device = Device(
        user_id=user.id,
        platform=device_data.platform,
        device_name=device_data.device_name,
        app_version=device_data.app_version,
        locale=locale,
        last_seen_at=now,
        created_at=now,
        updated_at=now,
    )
    db.add(device)
    await db.flush()
    refresh_token = generate_refresh_token()
    session = UserSession(
        user_id=user.id,
        device_id=device.id,
        refresh_token_hash=hash_token(refresh_token),
        last_ip=ip,
        created_at=now,
        last_used_at=now,
        expires_at=now
        + timedelta(days=min(settings.refresh_token_ttl_days, settings.refresh_token_max_days)),
        auth_method=auth_method,
        reauth_at=now if proven else None,
    )
    db.add(session)
    # M116 (docs/ANALYTICS.md §2): a sign-in is a new session; refreshing one is not.
    # Plain SQL: the ORM would also move updated_at (the profile's version) for it.
    await db.execute(_MARK_LOGIN, {"id": user.id, "now": now})
    await db.commit()
    return _token_response(user, session, device, refresh_token, settings, now)


async def refresh(
    db: AsyncSession,
    token: str,
    settings: Settings,
    ip: str | None,
    *,
    locale: str | None = None,
) -> TokenResponse:
    token_hash = hash_token(token)
    candidate = await repo.get_by_refresh_hash(db, token_hash)
    if candidate is None:
        raise unauthorized("invalid_token", "Invalid refresh token")
    user = await users.get_user(db, candidate.user_id, for_update=True)
    session = await repo.get_session(db, candidate.id, for_update=True)
    if session is None:
        raise unauthorized("invalid_token", "Invalid refresh token")
    now = utcnow()
    _require_valid(session, user, now)
    assert user is not None
    # Another refresh may have rotated while we waited for the locks.
    if token_hash != session.refresh_token_hash:
        if token_hash != session.prev_token_hash:
            raise unauthorized("invalid_token", "Invalid refresh token")
        if session.rotated_at is None or now - session.rotated_at > timedelta(
            seconds=settings.refresh_grace_seconds
        ):
            await repo.revoke_sessions(db, user.id, "reuse_detected", now, session_id=session.id)
            # Persist revocation before the error response rolls back the request transaction.
            await db.commit()
            log.warning(
                "refresh token reuse detected",
                extra={"user_id": str(user.id), "session_id": str(session.id)},
            )
            raise unauthorized("session_revoked", "Session revoked")
    expires_at = min(
        now + timedelta(days=settings.refresh_token_ttl_days),
        session.created_at + timedelta(days=settings.refresh_token_max_days),
    )
    if expires_at <= now:
        raise unauthorized("session_expired", "Session expired")
    device = await _require_device(db, session)
    refresh_token = generate_refresh_token()
    session.prev_token_hash = session.refresh_token_hash
    session.refresh_token_hash = hash_token(refresh_token)
    session.rotated_at = now
    session.last_used_at = now
    session.last_ip = ip
    session.expires_at = expires_at
    device.last_seen_at = now
    device.updated_at = now
    if locale is not None:  # M115: the language the app asks in now
        device.locale = locale
    await db.commit()
    return _token_response(user, session, device, refresh_token, settings, now)


async def _lock_current(db: AsyncSession, context: AuthContext) -> AuthContext:
    user = await users.get_user(db, context.user.id, for_update=True)
    session = await repo.get_session(db, context.session.id, for_update=True)
    if session is None:
        raise unauthorized("invalid_token", "Invalid session")
    _require_valid(session, user, utcnow())
    assert user is not None
    return AuthContext(user=user, session=session)


async def _require_device(db: AsyncSession, session: UserSession) -> Device:
    device = await repo.get_device(db, session.device_id)
    if device is None or device.user_id != session.user_id or not device.enabled:
        raise unauthorized("session_revoked", "Session revoked")
    return device


async def logout(db: AsyncSession, context: AuthContext) -> None:
    context = await _lock_current(db, context)
    await repo.revoke_sessions(
        db, context.user.id, "logout", utcnow(), session_id=context.session.id
    )
    await db.commit()


async def list_sessions(db: AsyncSession, context: AuthContext) -> list[SessionOut]:
    return [
        to_session_out(session, device, context.session.id)
        for session, device in await repo.list_sessions(db, context.user.id, utcnow())
    ]


async def revoke_session(db: AsyncSession, context: AuthContext, session_id: uuid.UUID) -> None:
    context = await _lock_current(db, context)
    session = await repo.get_session(db, session_id)
    if session is None or session.user_id != context.user.id:
        raise not_found("session_not_found", "Session not found")
    await repo.revoke_sessions(db, context.user.id, "logout", utcnow(), session_id=session.id)
    await db.commit()


async def update_device(
    db: AsyncSession,
    context: AuthContext,
    data: DeviceUpdate,
    *,
    locale: str | None = None,
    base_url: str | None = None,
    push_relay_public: bool = False,
) -> DeviceOut:
    context = await _lock_current(db, context)
    device = await _require_device(db, context.session)
    if locale is not None:  # M115
        device.locale = locale
    if base_url is not None:  # PUSH_NOTIFICATIONS.md §16
        device.base_url = base_url
    if "device_name" in data.model_fields_set:
        device.device_name = data.device_name
    if "app_version" in data.model_fields_set:
        device.app_version = data.app_version
    if push_relay_public:
        await _register_relay_handle(db, device, data)
    elif "push_token" in data.model_fields_set or "push_provider" in data.model_fields_set:
        provider = data.push_provider or (
            device.push_provider if device.push_provider != "none" else "apns"
        )
        if data.push_token is None:
            device.push_token = None
        else:
            # The same physical device registered again (new login): move the token here.
            await repo.release_push_token(db, provider, data.push_token, except_device_id=device.id)
            device.push_token = data.push_token
            device.push_token_invalid_reason = None
        device.push_relay_tag = None
        device.push_provider = provider if device.push_token is not None else "none"
    if "push_environment" in data.model_fields_set:
        device.push_environment = data.push_environment
    device.last_seen_at = utcnow()
    device.updated_at = device.last_seen_at
    await db.commit()
    return to_device_out(device)


async def _register_relay_handle(db: AsyncSession, device: Device, data: DeviceUpdate) -> None:
    """docs/PUSH_RELAY.md §4: this server pushes through the open relay. It takes the handle the
    device had made for it; the device's own token (an app that knows no handles) is not kept."""
    if data.push_relay_handle is not None and data.push_relay_tag is not None:
        await repo.release_push_relay_tag(db, data.push_relay_tag, except_device_id=device.id)
        device.push_token = data.push_relay_handle
        device.push_relay_tag = data.push_relay_tag
        device.push_provider = data.push_provider or "none"
        device.push_token_invalid_reason = None
    elif data.model_fields_set & {"push_relay_handle", "push_token", "push_provider"}:
        device.push_token = None
        device.push_relay_tag = None
        device.push_provider = "none"


async def change_password(
    db: AsyncSession, context: AuthContext, data: PasswordChange, settings: Settings
) -> None:
    if len(data.new_password) < settings.password_min_length:
        raise AppError(
            422,
            "password_too_short",
            f"Password must be at least {settings.password_min_length} characters",
            details={"min_length": settings.password_min_length},
        )
    context = await _lock_current(db, context)
    if context.user.password_hash is None:
        # M48: no password to change; M214's router sets one instead (sso.methods.set_password).
        raise conflict("password_not_set", "This account has no password")
    if data.current_password is None or not await verify_password(
        context.user.password_hash, data.current_password
    ):
        # 422, not 401: clients end the session on any other 401 during an authenticated call.
        raise AppError(422, "invalid_password", "Invalid current password")
    password_hash = await hash_password(data.new_password)
    now = utcnow()
    users.change_password_in_tx(context.user, password_hash, now)
    await repo.revoke_sessions(
        db, context.user.id, "password_changed", now, except_session_id=context.session.id
    )
    # M195-1 (docs/MCP.md §4.3): the MCP tokens go with the other sessions.
    await mcp_tokens.revoke_all_in_tx(db, context.user.id, "password_changed", now)
    await audit.record_in_tx(
        db,
        actor_id=context.user.id,
        action="auth.password_changed",
        target_type="user",
        target_id=context.user.id,
    )
    await db.commit()


async def revoke_all_sessions(
    db: AsyncSession, user_id: uuid.UUID, reason: str, now: datetime
) -> int:
    """Revoke all unrevoked sessions and disable their devices, and (M195-1) the person's MCP
    tokens; the caller commits. Returns the number of sessions."""
    await users.get_user(db, user_id, for_update=True)
    await mcp_tokens.revoke_all_in_tx(db, user_id, reason, now)
    return await repo.revoke_sessions(db, user_id, reason, now)


async def has_live_session(db: AsyncSession, device_id: uuid.UUID, now: datetime) -> bool:
    """For the push sender: a device whose sessions all expired must not get message content."""
    return await repo.has_live_session(db, device_id, now)


async def has_session_used_since(db: AsyncSession, user_id: uuid.UUID, since: datetime) -> bool:
    """M242 (docs/SIGN_IN.md §16.4): someone may still be using the account."""
    return await repo.used_since(db, user_id, since)


async def disable_expired_devices(db: AsyncSession, now: datetime) -> int:
    """The hourly sweep (app.main): devices without a live session are disabled; the caller
    commits. A new login makes a new device row, so nothing has to be re-enabled."""
    return await repo.disable_devices_without_session(db, now)
