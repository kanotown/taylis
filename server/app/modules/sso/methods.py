"""「ログイン方法」: a person's password and external accounts (M214, docs/SIGN_IN.md §5.7, §5.8).

- The person lists them, links one (a claim ticket), unlinks one, sets a password when there is
  none, removes the password. Linking, unlinking and setting a password need the session to have
  proved who it is within 10 minutes (`sessions.reauth_at`: the sign-in itself, or POST
  /auth/reauth); outside it `403 reauth_required` names the ways this account can prove it.
- The last usable method cannot be taken away by the person (`409 last_sign_in_method`).
  「使えるログイン方法」(§2): the password, or an external account this server signs in with now.
- Every change is audited and noticed to the person by DM (notices.py) after the commit.
- The administrator (users.manage) sees anyone's methods and may remove an external account,
  even the last one; never link one (that needs the person's own sign-in).
- An unlinked Google account stays unlinked (review v0.1.105-main): its address no longer links
  it at sign-in (sso_link_exclusions) until the person links it here or through a recovery link.
"""

import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, conflict, not_found, unauthorized
from app.core.security import hash_password, verify_password
from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.audit import service as audit
from app.modules.auth import repository as auth_repo
from app.modules.auth.models import UserSession
from app.modules.auth.service import AuthContext
from app.modules.sso import claims as claim_tickets
from app.modules.sso import notices
from app.modules.sso import repository as repo
from app.modules.sso.config import SignInConfig
from app.modules.sso.models import UserIdentity
from app.modules.sso.schemas import (
    IdentityOut,
    PasswordMethodOut,
    PasswordRemove,
    ReauthOut,
    ReauthRequest,
    SignInMethodsOut,
    SignInReminderOut,
    SsoClaim,
)
from app.modules.totp import service as totp
from app.modules.users import service as users
from app.modules.users.models import User

log = logging.getLogger("app.sso")

REAUTH_WINDOW = timedelta(minutes=10)
# The administrators' list (§5.8), in this order.
SUMMARY_ORDER = ("password", "google_organization", "google_personal", "apple")


# --- what is usable -----------------------------------------------------------------------------


def usable(identity: UserIdentity, config: SignInConfig) -> bool:
    return config.identity_usable(identity.provider, identity.kind, identity.hosted_domain)


def usable_count(
    user: User,
    identities: list[UserIdentity],
    config: SignInConfig,
    *,
    without_identity: uuid.UUID | None = None,
    without_password: bool = False,
) -> int:
    count = 1 if user.password_hash is not None and not without_password else 0
    return count + sum(1 for i in identities if i.id != without_identity and usable(i, config))


def summary(
    user: User, identities: list[UserIdentity], config: SignInConfig
) -> tuple[list[str], bool]:
    """`sign_in_methods` and `can_sign_in` of the administrators' list (§5.8). A bot signs in
    with none."""
    if user.role == "bot":
        return [], False
    found = {"password"} if user.password_hash is not None else set()
    for identity in identities:
        found.add("apple" if identity.provider == "apple" else f"google_{identity.kind}")
    return [m for m in SUMMARY_ORDER if m in found], usable_count(user, identities, config) > 0


def organisation_google_only(
    user: User, identities: list[UserIdentity], config: SignInConfig
) -> bool:
    """Every usable method is an organisation's Google account (lost at graduation; §5.8)."""
    if user.role == "bot" or user.password_hash is not None:
        return False
    live = [i for i in identities if usable(i, config)]
    return bool(live) and all(i.provider == "google" and i.kind == "organization" for i in live)


def reauth_methods(user: User, identities: list[UserIdentity], config: SignInConfig) -> list[str]:
    """The ways this account can prove who it is (`reauth_required`'s details.methods)."""
    found = ["password"] if user.password_hash is not None else []
    for provider in ("google", "apple"):
        if any(i.provider == provider and usable(i, config) for i in identities):
            found.append(provider)
    return found


def reauth_until(session: UserSession, now: datetime | None = None) -> datetime | None:
    if session.reauth_at is None:
        return None
    until = session.reauth_at + REAUTH_WINDOW
    return until if until > (now or utcnow()) else None


def _require_reauth(
    session: UserSession, user: User, identities: list[UserIdentity], config: SignInConfig
) -> None:
    if reauth_until(session) is None:
        raise AppError(
            403,
            "reauth_required",
            "Confirm who you are first",
            details={"methods": reauth_methods(user, identities, config)},
        )


def _identity_out(identity: UserIdentity, config: SignInConfig, *, own: bool) -> IdentityOut:
    return IdentityOut(
        id=identity.id,
        provider=identity.provider,  # type: ignore[arg-type]
        kind=identity.kind,  # type: ignore[arg-type]
        email=identity.email,
        is_private_email=identity.is_private_email,
        subject=identity.subject if own and identity.provider == "apple" else None,
        created_at=identity.created_at,
        last_login_at=identity.last_login_at,
        usable=usable(identity, config),
    )


async def overview(
    db: AsyncSession,
    user: User,
    config: SignInConfig,
    *,
    session: UserSession | None = None,
) -> SignInMethodsOut:
    """The person's own list (`session` given: Apple's `subject` and `reauth_until`), or the
    administrator's view of someone (neither)."""
    identities = await repo.identities_of(db, user.id)
    own = session is not None
    return SignInMethodsOut(
        password=PasswordMethodOut(
            set=user.password_hash is not None,
            totp=user.password_hash is not None and await totp.is_enabled(db, user.id),
        ),
        identities=[_identity_out(i, config, own=own) for i in identities],
        reauth_until=reauth_until(session) if session is not None else None,
    )


async def _exclude(db: AsyncSession, identity: UserIdentity, *, actor_id: uuid.UUID) -> None:
    """Review v0.1.105-main (SIGN_IN.md §5.4): an unlinked Google account is not linked again by
    its address at its next sign-in (an organisation's account was, which undid the unlink). Any
    Google account: one that gains a Workspace later would be matched by its address too. Apple
    and personal accounts are never linked by address anyway."""
    if identity.provider != "google":
        return
    await repo.exclude_link(
        db,
        identity.user_id,
        identity.provider,
        identity.subject,
        identity.email,
        actor_id=actor_id,
        now=utcnow(),
    )


# --- the person ---------------------------------------------------------------------------------


Who = tuple[uuid.UUID, uuid.UUID]  # the person's and the session's ids


def _who(context: AuthContext) -> Who:
    """Taken before anything rolls back (a rollback expires the context's objects)."""
    return context.user.id, context.session.id


async def _lock(db: AsyncSession, who: Who) -> tuple[User, UserSession, str]:
    """The person and the session, locked (user first, as everywhere), and the session's
    platform (a claim ticket must come from the same kind of app)."""
    user = await users.get_user(db, who[0], for_update=True)
    session = await auth_repo.get_session(db, who[1], for_update=True)
    if session is None:
        raise unauthorized("invalid_token", "Invalid session")
    # Revoked, expired or deactivated meanwhile (a request may lock twice around a commit).
    if session.revoked_at is not None or user is None or not user.is_active:
        raise unauthorized("session_revoked", "Session revoked")
    if session.expires_at <= utcnow():
        raise unauthorized("session_expired", "Session expired")
    device = await auth_repo.get_device(db, session.device_id)
    return user, session, device.platform if device is not None else ""


async def link(
    db: AsyncSession, context: AuthContext, data: SsoClaim, config: SignInConfig
) -> SignInMethodsOut:
    """POST /users/me/identities: link the account a claim ticket proves (§5.7)."""
    who = _who(context)
    user, session, platform = await _lock(db, who)
    _require_reauth(session, user, await repo.identities_of(db, user.id), config)
    await db.rollback()  # the locks go: spending the ticket commits on its own
    claim = await claim_tickets.spend(db, data.ticket, data.verifier, platform, status=422)
    claim_tickets.check_allowed(claim, config)
    user, session, platform = await _lock(db, who)
    _require_reauth(session, user, await repo.identities_of(db, user.id), config)  # still
    now = utcnow()
    try:
        identity = await claim_tickets.link_in_tx(db, user, claim, "settings", now)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if claim_tickets.is_identity_conflict(exc):
            raise conflict(
                "identity_in_use", "This account is already linked to another account"
            ) from exc
        raise
    if identity is not None:
        await notices.send(
            db,
            who[0],
            "linked",
            provider=claim.provider,
            email=claim.email,
            is_private_email=claim.is_private_email,
            platform=platform,
        )
    fresh = await users.get_user(db, who[0])
    session_row = await auth_repo.get_session(db, who[1])
    assert fresh is not None and session_row is not None
    return await overview(db, fresh, config, session=session_row)


async def unlink(
    db: AsyncSession, context: AuthContext, identity_id: uuid.UUID, config: SignInConfig
) -> None:
    """DELETE /users/me/identities/{id}: never the last usable method (§5.7)."""
    user, session, platform = await _lock(db, _who(context))
    identities = await repo.identities_of(db, user.id)
    identity = next((i for i in identities if i.id == identity_id), None)
    if identity is None:
        raise not_found("identity_not_found", "No such sign-in method")
    _require_reauth(session, user, identities, config)
    if usable_count(user, identities, config, without_identity=identity.id) == 0:
        raise conflict("last_sign_in_method", "This is the last way to sign in to this account")
    provider, email, private, kind = (
        identity.provider,
        identity.email,
        identity.is_private_email,
        identity.kind,
    )
    await _exclude(db, identity, actor_id=user.id)
    await db.delete(identity)
    await audit.record_in_tx(
        db,
        actor_id=user.id,
        action="auth.identity_unlinked",
        target_type="user",
        target_id=user.id,
        details={"provider": provider, "kind": kind, "email": email},
    )
    await db.commit()
    await notices.send(
        db,
        user.id,
        "unlinked",
        provider=provider,
        email=email,
        is_private_email=private,
        platform=platform,
    )


def check_password_length(password: str, settings: Settings) -> None:
    if len(password) < settings.password_min_length:
        raise AppError(
            422,
            "password_too_short",
            f"Password must be at least {settings.password_min_length} characters",
            details={"min_length": settings.password_min_length},
        )


async def set_password(
    db: AsyncSession,
    context: AuthContext,
    new_password: str,
    settings: Settings,
    config: SignInConfig,
) -> None:
    """PUT /users/me/password for an account without one: re-authenticated, not the (missing)
    current password. Other sessions stay: this is not the clean-up after a leak (§5.7)."""
    check_password_length(new_password, settings)
    user, session, platform = await _lock(db, _who(context))
    if user.password_hash is not None:
        raise AppError(422, "invalid_password", "Invalid current password")
    _require_reauth(session, user, await repo.identities_of(db, user.id), config)
    password_hash = await hash_password(new_password)
    now = utcnow()
    users.change_password_in_tx(user, password_hash, now)
    await audit.record_in_tx(
        db, actor_id=user.id, action="auth.password_set", target_type="user", target_id=user.id
    )
    await db.commit()
    await notices.send(db, user.id, "password_set", platform=platform)


async def remove_password(
    db: AsyncSession, context: AuthContext, data: PasswordRemove, config: SignInConfig
) -> None:
    """DELETE /users/me/password: proved by the password itself (and the second factor, which goes
    with it); never the last usable method."""
    user, _, platform = await _lock(db, _who(context))
    if user.password_hash is None:
        raise conflict("password_not_set", "This account has no password")
    if not await verify_password(user.password_hash, data.current_password):
        raise AppError(422, "invalid_password", "Invalid password")
    now = utcnow()
    await totp.check_login(db, user.id, data.totp_code, now, in_session=True)
    identities = await repo.identities_of(db, user.id)
    if usable_count(user, identities, config, without_password=True) == 0:
        raise conflict("last_sign_in_method", "This is the last way to sign in to this account")
    user.password_hash = None
    user.must_change_password = False
    user.updated_at = now
    await totp.remove_in_tx(db, user.id)
    await audit.record_in_tx(
        db,
        actor_id=user.id,
        action="auth.password_removed",
        target_type="user",
        target_id=user.id,
    )
    await db.commit()
    await notices.send(db, user.id, "password_removed", platform=platform)


async def reauth(
    db: AsyncSession, context: AuthContext, data: ReauthRequest, config: SignInConfig
) -> ReauthOut:
    """POST /auth/reauth: the password (and code), or a claim of an account linked to me, opens
    the 10-minute window on this session. Wrong answers are 422 (the session stays)."""
    who = _who(context)
    user, session, platform = await _lock(db, who)
    now = utcnow()
    if data.password is not None:
        if user.password_hash is None or not await verify_password(
            user.password_hash, data.password
        ):
            raise AppError(422, "invalid_password", "Invalid password")
        await totp.check_login(db, user.id, data.totp_code, now, in_session=True)
    else:
        assert data.sso is not None
        await db.rollback()  # the locks go: spending the ticket commits on its own
        claim = await claim_tickets.spend(
            db, data.sso.ticket, data.sso.verifier, platform, status=422
        )
        claim_tickets.check_allowed(claim, config)  # the server still takes such an account
        user, session, platform = await _lock(db, who)
        identity = await repo.get_identity(db, claim.provider, claim.subject)
        if identity is None or identity.user_id != user.id:
            raise AppError(
                422, "identity_not_linked", "This account is not one of your sign-in methods"
            )
        identity.last_login_at = now
    session.reauth_at = now
    await db.commit()
    return ReauthOut(reauth_until=now + REAUTH_WINDOW)


# --- the administrator --------------------------------------------------------------------------


async def admin_remove(
    db: AsyncSession, actor: User, user_id: uuid.UUID, identity_id: uuid.UUID
) -> None:
    """DELETE /admin/users/{id}/identities/{identity_id}: even the last one (the screen warns
    and suggests a recovery link)."""
    person = await users.get_user(db, user_id, for_update=True)
    if person is None:
        raise not_found("user_not_found", "User not found")
    identity = await repo.get_identity_by_id(db, identity_id, for_update=True)
    if identity is None or identity.user_id != person.id:
        raise not_found("identity_not_found", "No such sign-in method")
    provider, email, private, kind = (
        identity.provider,
        identity.email,
        identity.is_private_email,
        identity.kind,
    )
    await _exclude(db, identity, actor_id=actor.id)
    await db.delete(identity)
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="admin.identity_removed",
        target_type="user",
        target_id=person.id,
        details={"provider": provider, "kind": kind, "email": email},
    )
    await db.commit()
    await notices.send(
        db, person.id, "removed_by_admin", provider=provider, email=email, is_private_email=private
    )


async def org_google_only_ids(
    db: AsyncSession, user_ids: list[uuid.UUID], config: SignInConfig
) -> set[uuid.UUID]:
    """Of these people, the ones who sign in only with an organisation's Google account."""
    people = await users.get_users(db, user_ids)
    identities = await repo.identities_by_user(db, list(people))
    return {
        user_id
        for user_id, person in people.items()
        if organisation_google_only(person, identities.get(user_id, []), config)
    }


async def remind(
    db: AsyncSession, user_ids: list[uuid.UUID], config: SignInConfig
) -> SignInReminderOut:
    """The rollover's reminder (§5.8): one DM per person who still signs in only with an
    organisation's Google account, each time an administrator presses it."""
    wanted = list(dict.fromkeys(user_ids))
    # Decided before any DM: a failed one rolls back, which expires the loaded rows.
    eligible = [
        user_id
        for user_id in await org_google_only_ids(db, wanted, config)
        if (person := await users.get_user(db, user_id)) is not None and person.is_active
    ]
    methods = "all" if config.personal_google and config.apple else "password"
    sent = 0
    for user_id in wanted:
        if user_id in eligible and await notices.send(db, user_id, "reminder", methods=methods):
            sent += 1
    return SignInReminderOut(sent=sent, skipped=len(wanted) - sent)
