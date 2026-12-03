"""Invite links (M12h, SECURITY.md §2.5).

An administrator issues a link; whoever opens it chooses a username, a display name and a
password and becomes a member (or an admin, if the invite says so). There is still no public
registration: without a live token the endpoints only answer 404 / 410. The token is random,
travels only in the URL and is stored hashed; the response of `create` is the one time it is
shown.

M214 (docs/SIGN_IN.md §5.6): one may join with a Google / Apple account instead of a password (a
claim ticket: the invite token itself never passes through a browser or Google), and an
administrator's recovery link (`target_user_id`) sets a password or links an external account of
one existing account, for someone who lost every way in (a graduate's university account).
"""

import logging
import re
import secrets
import uuid
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, bad_request, conflict, forbidden, not_found
from app.core.roles import ASSIGNABLE_ROLES, has_capability
from app.core.security import hash_password, hash_token
from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.admin import service as admin
from app.modules.admin.schemas import AdminUserCreate
from app.modules.audit import service as audit
from app.modules.auth import service as auth
from app.modules.auth.schemas import LoginRequest, TokenResponse
from app.modules.channels import service as channels
from app.modules.channels.models import Channel
from app.modules.invites import repository as repo
from app.modules.invites.models import Invite
from app.modules.invites.schemas import (
    InviteAccept,
    InviteAccountOut,
    InviteCreate,
    InviteLabPreview,
    InviteMethodsOut,
    InviteOut,
    InvitePreviewOut,
    InviteRecover,
    status_of,
    to_invite_out,
)
from app.modules.lab import service as lab
from app.modules.lab.schemas import LabPreset
from app.modules.sso import claims as claim_tickets
from app.modules.sso import notices
from app.modules.sso import repository as sso_repo
from app.modules.sso.config import SignInConfig
from app.modules.sso.schemas import RecoveryInviteCreate
from app.modules.users import service as users
from app.modules.users.models import User

log = logging.getLogger(__name__)

TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{20,128}$")


async def _invite_channels(db: AsyncSession, actor: User, ids: list[uuid.UUID]) -> list[Channel]:
    """Channels an invite may hand out: public ones, or private ones the issuer belongs to."""
    result: list[Channel] = []
    for channel_id in dict.fromkeys(ids):
        channel = await channels.require_channel(db, channel_id)
        if channel.is_dm:
            raise bad_request("invalid_channel", "Direct messages cannot be joined by invite")
        if channel.is_archived:
            raise conflict("channel_archived", "Channel is archived")
        if (
            channel.type == "private"
            and await channels.membership_of(db, actor.id, channel.id) is None
        ):
            raise forbidden("not_a_member", "You are not a member of this channel")
        result.append(channel)
    return result


async def create(db: AsyncSession, actor: User, data: InviteCreate) -> tuple[InviteOut, str]:
    if data.role in ("admin", "manager") and not has_capability(actor, "users.manage"):
        # M142 (docs/ROLES.md §2): giving a role above member is a role change.
        raise forbidden("admin_required", "Only an administrator invites admins and managers")
    selected = await _invite_channels(db, actor, data.channel_ids)
    if data.lab is not None:
        if data.lab.times and data.role == "guest":
            raise bad_request("guest_restricted", "A guest cannot have a times channel")
        if data.lab.supervisor_id is not None:
            await lab.check_supervisor(db, data.lab.supervisor_id)
        # REVIEW-v0.1.43 #1: a manager presets only roster groups they are in (ROLES.md §4.2).
        await lab.check_grant(db, actor, None, data.lab.as_put())
    token = secrets.token_urlsafe(32)
    now = utcnow()
    invite = Invite(
        token_hash=hash_token(token),
        created_by=actor.id,
        role=data.role,
        channel_ids=[c.id for c in selected],
        note=(data.note or "").strip() or None,
        max_uses=data.max_uses,
        use_count=0,
        used_by=[],
        expires_at=now + timedelta(hours=data.expires_in_hours),
        created_at=now,
        lab_preset=data.lab.model_dump(mode="json") if data.lab else None,
    )
    db.add(invite)
    await db.flush()
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="admin.invite_created",
        target_type="invite",
        target_id=invite.id,
        details={
            "role": invite.role,
            "channel_ids": [str(c.id) for c in selected],
            "max_uses": invite.max_uses,
            "expires_at": invite.expires_at.isoformat(),
            "lab": invite.lab_preset,
        },
    )
    await db.commit()
    return to_invite_out(invite, now), token


async def list_invites(db: AsyncSession) -> list[InviteOut]:
    now = utcnow()
    return [to_invite_out(row, now) for row in await repo.list_all(db)]


async def revoke(db: AsyncSession, actor: User, invite_id: uuid.UUID) -> None:
    invite = await repo.get(db, invite_id)
    if invite is None:
        raise not_found("invite_not_found", "Invite not found")
    if invite.revoked_at is None:
        invite.revoked_at = utcnow()
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="admin.invite_revoked",
            target_type="invite",
            target_id=invite.id,
        )
        await db.commit()


async def _require_live(
    db: AsyncSession, token: str, now: datetime, *, for_update: bool = False
) -> Invite:
    if not TOKEN_PATTERN.match(token):
        raise not_found("invite_not_found", "Invite not found")
    invite = await repo.get_by_token_hash(db, hash_token(token), for_update=for_update)
    if invite is None:
        raise not_found("invite_not_found", "Invite not found")
    status = status_of(invite, now)
    if status != "active":
        raise AppError(410, f"invite_{status}", f"Invite is {status}", details={"status": status})
    return invite


async def _apply_lab_preset(db: AsyncSession, invite: Invite, user: User) -> None:
    """L7: the roster line, the managed groups and (for members) a times, in the acceptance's
    transaction. A supervisor who is no longer faculty is dropped rather than failing the join."""
    preset = LabPreset.model_validate(invite.lab_preset)
    put = preset.as_put()
    if put.supervisor_id is not None:
        try:
            await lab.check_supervisor(db, put.supervisor_id)
        except AppError:
            put = put.model_copy(update={"supervisor_id": None})
    if preset.times and user.role != "guest":
        followers = [put.supervisor_id] if put.supervisor_id else []
        await channels.create_times_in_tx(db, user, followers)
    issuer = await users.get_user(db, invite.created_by)
    if issuer is not None:
        # The issuer's right to give these groups is checked again (their role or own line may
        # have changed since): without it the account is made without the roster line, for an
        # administrator to set (REVIEW-v0.1.43 #1, ROLES.md §4.2).
        try:
            await lab.check_grant(db, issuer, None, put)
        except AppError:
            log.warning("invite %s: the issuer can no longer give this roster line", invite.id)
            return
    await lab.put_in_tx(db, issuer, user.id, put)


def _methods(config: SignInConfig) -> InviteMethodsOut:
    return InviteMethodsOut(password=True, google=config.google, apple=config.apple)


def _kind_mismatch() -> AppError:
    return conflict("invite_kind_mismatch", "This link is for another use")


def _disabled() -> AppError:
    return forbidden("account_disabled", "Account disabled")


async def _issuer_may_recover(db: AsyncSession, invite: Invite) -> bool:
    """A recovery link is a takeover-level credential: it works only while whoever made it is
    still an active administrator (users.manage)."""
    issuer = await users.get_user(db, invite.created_by)
    return issuer is not None and issuer.is_active and has_capability(issuer, "users.manage")


def _issuer_gone() -> AppError:
    return AppError(410, "invite_revoked", "Invite is revoked", details={"status": "revoked"})


async def preview(
    db: AsyncSession, token: str, settings: Settings, config: SignInConfig
) -> InvitePreviewOut:
    invite = await _require_live(db, token, utcnow())
    issuer = await users.get_user(db, invite.created_by)
    invited_by = issuer.display_name if issuer else "管理者"
    if invite.target_user_id is not None:
        # M214: a recovery link names the account it sets a sign-in method of.
        target = await users.get_user(db, invite.target_user_id)
        if target is None or not target.is_active or target.role == "bot":
            raise _disabled()
        if not await _issuer_may_recover(db, invite):
            raise _issuer_gone()
        return InvitePreviewOut(
            invited_by=invited_by,
            role=target.role,
            channels=[],
            expires_at=invite.expires_at,
            password_min_length=settings.password_min_length,
            kind="recover",
            account=InviteAccountOut(username=target.username, display_name=target.display_name),
            methods=_methods(config),
        )
    names: list[str] = []
    for channel_id in invite.channel_ids or []:
        channel = await channels.find_channel(db, channel_id)
        if channel is not None and channel.name and not channel.is_archived:
            names.append(channel.name)
    lab_preview = None
    if invite.lab_preset:
        preset = LabPreset.model_validate(invite.lab_preset)
        supervisor = (
            await users.get_user(db, preset.supervisor_id) if preset.supervisor_id else None
        )
        lab_preview = InviteLabPreview(
            affiliation=preset.affiliation,
            rank=preset.rank,
            grade=preset.grade,
            supervisor_name=supervisor.display_name if supervisor else None,
            times=preset.times and invite.role != "guest",
        )
    return InvitePreviewOut(
        invited_by=invited_by,
        role=invite.role,
        channels=names,
        expires_at=invite.expires_at,
        password_min_length=settings.password_min_length,
        lab=lab_preview,
        kind="join",
        methods=_methods(config),
    )


def _check_password(password: str, settings: Settings) -> None:
    if len(password) < settings.password_min_length:
        raise AppError(
            422,
            "password_too_short",
            f"Password must be at least {settings.password_min_length} characters",
            details={"min_length": settings.password_min_length},
        )


async def _join_in_tx(db: AsyncSession, invite: Invite, user: User) -> None:
    """The invite's channels and roster line for the new account, and the use counted."""
    for channel_id in invite.channel_ids or []:
        channel = await channels.find_channel(db, channel_id)
        if channel is None or channel.is_archived or channel.is_dm:
            continue  # the invite outlived the channel
        if (
            channel.type == "private"
            and await channels.membership_of(db, invite.created_by, channel.id) is None
        ):
            continue  # made private since, or the issuer left: not theirs to hand out
        await channels.add_member_in_tx(db, channel, user.id, announce=True)
    if invite.lab_preset:
        await _apply_lab_preset(db, invite, user)
    invite.use_count += 1
    invite.used_by = [*(invite.used_by or []), user.id]


def _role(invite: Invite) -> str:
    return invite.role if invite.role in ASSIGNABLE_ROLES else "member"


async def accept(
    db: AsyncSession,
    token: str,
    data: InviteAccept,
    settings: Settings,
    ip: str | None,
    *,
    config: SignInConfig,
    locale: str | None = None,
) -> TokenResponse:
    """Create the account (one transaction), then log it in like any other login."""
    if data.sso is not None:
        return await _accept_with_account(db, token, data, settings, ip, config, locale)
    assert data.password is not None
    _check_password(data.password, settings)
    password_hash = await hash_password(data.password)
    now = utcnow()
    invite = await _require_live(db, token, now, for_update=True)
    if invite.is_recovery:
        raise _kind_mismatch()
    try:
        user = await admin.create_user_in_tx(
            db,
            AdminUserCreate(
                username=data.username,
                display_name=data.display_name,
                role=_role(invite),  # type: ignore[arg-type]
            ),
            password_hash=password_hash,
            must_change_password=False,
            actor_id=invite.created_by,
            details={"invite_id": str(invite.id), "method": "password"},
        )
        await _join_in_tx(db, invite, user)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise conflict("username_taken", "Username is already in use") from exc
    # A separate transaction: the account exists even if this login fails, and the invitee can
    # simply log in with the password they chose.
    request = LoginRequest(username=data.username, password=data.password, device=data.device)
    return await auth.login(db, request, settings, ip, locale=locale)


async def _accept_with_account(
    db: AsyncSession,
    token: str,
    data: InviteAccept,
    settings: Settings,
    ip: str | None,
    config: SignInConfig,
    locale: str | None,
) -> TokenResponse:
    """M214: join with the Google / Apple account a claim ticket proves (SIGN_IN.md §5.6). The
    ticket is spent first (even if what follows fails); the invite is then read again under lock
    and the account, its link and the invite's use are one transaction. No password: the account
    signs in with that external account (and may set a password later in 「ログイン方法」)."""
    assert data.sso is not None
    now = utcnow()
    invite = await _require_live(db, token, now)
    if invite.is_recovery:
        raise _kind_mismatch()
    claim = await claim_tickets.spend(db, data.sso.ticket, data.sso.verifier, data.device.platform)
    claim_tickets.check_allowed(claim, config)
    if await sso_repo.get_identity(db, claim.provider, claim.subject) is not None:
        await db.rollback()
        raise conflict("identity_in_use", "This account is already linked to another account")
    invite = await _require_live(db, token, now, for_update=True)
    if invite.is_recovery:
        raise _kind_mismatch()
    # An organisation's address is the profile's (M48 links by it); a personal one never is.
    email = claim.email.lower() if claim.kind == "organization" and claim.email else None
    try:
        user = await admin.create_user_in_tx(
            db,
            AdminUserCreate(
                username=data.username,
                display_name=data.display_name,
                email=email,
                role=_role(invite),  # type: ignore[arg-type]
            ),
            password_hash=None,
            must_change_password=False,
            actor_id=invite.created_by,
            details={"invite_id": str(invite.id), "method": claim.provider},
        )
        await claim_tickets.link_in_tx(db, user, claim, "invite", now, actor_id=user.id)
        await _join_in_tx(db, invite, user)
        await db.commit()
    except AppError:
        await db.rollback()
        raise
    except IntegrityError as exc:
        await db.rollback()
        if claim_tickets.is_identity_conflict(exc):
            raise conflict(
                "identity_in_use", "This account is already linked to another account"
            ) from exc
        if "uq_users_email" in str(exc.orig):
            raise conflict("email_taken", "Email is already in use") from exc
        raise conflict("username_taken", "Username is already in use") from exc
    return await auth.open_session(
        db, user, data.device, settings, ip, utcnow(), locale=locale, auth_method=claim.provider
    )


async def recover(
    db: AsyncSession,
    token: str,
    data: InviteRecover,
    settings: Settings,
    ip: str | None,
    *,
    config: SignInConfig,
    locale: str | None = None,
) -> TokenResponse:
    """M214: a recovery link sets the account's password, or links the external account a claim
    ticket proves (SIGN_IN.md §5.6), and signs in. The person gets a DM; audited as
    auth.recovered."""
    now = utcnow()
    invite = await _require_live(db, token, now)
    if not invite.is_recovery:
        raise _kind_mismatch()
    claim = None
    password_hash = None
    if data.password is not None:
        _check_password(data.password, settings)
        password_hash = await hash_password(data.password)
    else:
        assert data.sso is not None
        claim = await claim_tickets.spend(
            db, data.sso.ticket, data.sso.verifier, data.device.platform
        )
        claim_tickets.check_allowed(claim, config)
    invite = await _require_live(db, token, now, for_update=True)
    if invite.target_user_id is None:
        raise _kind_mismatch()
    target = await users.get_user(db, invite.target_user_id, for_update=True)
    if target is None or not target.is_active or target.role == "bot":
        await db.rollback()
        raise _disabled()
    if not await _issuer_may_recover(db, invite):
        await db.rollback()
        raise _issuer_gone()
    method = claim.provider if claim is not None else "password"
    try:
        if password_hash is not None:
            # The person's own password now (no forced change); the second factor stays.
            users.change_password_in_tx(target, password_hash, now)
        else:
            assert claim is not None
            await claim_tickets.link_in_tx(db, target, claim, "recovery", now, actor_id=target.id)
            if target.must_change_password:
                # An administrator's temporary password was never the person's own (SSO.md §4).
                target.password_hash = None
                target.must_change_password = False
                target.updated_at = now
        invite.use_count += 1
        invite.used_by = [*(invite.used_by or []), target.id]
        await audit.record_in_tx(
            db,
            actor_id=target.id,
            action="auth.recovered",
            target_type="user",
            target_id=target.id,
            details={"method": method, "invite_id": str(invite.id)},
        )
        await db.commit()
    except AppError:
        await db.rollback()
        raise
    except IntegrityError as exc:
        await db.rollback()
        if claim_tickets.is_identity_conflict(exc):
            raise conflict(
                "identity_in_use", "This account is already linked to another account"
            ) from exc
        raise
    tokens = await auth.open_session(
        db, target, data.device, settings, ip, utcnow(), locale=locale, auth_method=method
    )
    await notices.send(
        db,
        target.id,
        "recovered",
        provider=method,
        email=claim.email if claim is not None else None,
        is_private_email=claim.is_private_email if claim is not None else False,
        platform=data.device.platform,
    )
    return tokens


async def create_recovery(
    db: AsyncSession, actor: User, user_id: uuid.UUID, data: RecoveryInviteCreate
) -> tuple[InviteOut, str]:
    """M214: an administrator's recovery link for one account (one use, 1-168 hours). The
    person's earlier unused links are revoked: only the newest works."""
    # Locked: two links made at once would each revoke only the older ones and both stay live.
    target = await users.get_user(db, user_id, for_update=True)
    if target is None or target.role == "bot":
        raise not_found("user_not_found", "User not found")
    now = utcnow()
    for revoked_id in await repo.revoke_recovery_in_tx(db, target.id, now):
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="admin.invite_revoked",
            target_type="invite",
            target_id=revoked_id,
            details={"replaced": True},
        )
    token = secrets.token_urlsafe(32)
    invite = Invite(
        token_hash=hash_token(token),
        created_by=actor.id,
        role="member",  # unused: the account keeps its own
        channel_ids=[],
        note=None,
        max_uses=1,
        use_count=0,
        used_by=[],
        expires_at=now + timedelta(hours=data.expires_in_hours),
        created_at=now,
        target_user_id=target.id,
    )
    db.add(invite)
    await db.flush()
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="admin.recovery_invite_created",
        target_type="invite",
        target_id=invite.id,
        details={"target_user_id": str(target.id), "expires_at": invite.expires_at.isoformat()},
    )
    await db.commit()
    return to_invite_out(invite, now), token
