"""Claim tickets (M214, docs/SIGN_IN.md §1 and §5.5): spending them, and linking the account.

A claim ticket says only "whoever holds the verifier signed in with this Google / Apple account
a moment ago". It is spent by the API that does something with it — the invite's acceptance, a
recovery link, the settings' link, a re-authentication — never by the callback, so an attacker who
started a sign-in that the victim completed still holds nothing usable (the verifier is theirs,
the ticket went to the victim's device).

Every use spends the ticket first and commits (a failed check included), then checks: a claim,
not expired, SHA-256(verifier) = challenge, the same platform. Any mismatch is `invalid_ticket`
only: 401 without a session, 422 with one (a 401 would sign the client out, SECURITY.md §2.7).
"""

import hmac
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, conflict, forbidden, not_found, unauthorized
from app.core.security import hash_token
from app.core.time import utcnow
from app.modules.audit import service as audit
from app.modules.sso import repository as repo
from app.modules.sso.config import SignInConfig
from app.modules.sso.models import SsoTicket, UserIdentity
from app.modules.sso.service import TOKEN_PATTERN, s256
from app.modules.users.models import User

# One password and at most this many external accounts per person (SIGN_IN.md §2).
MAX_IDENTITIES = 5
IDENTITY_UNIQUE = "user_identities_provider_subject_uniq"


@dataclass(frozen=True)
class Claim:
    provider: str
    subject: str
    email: str | None
    kind: str
    hosted_domain: str | None
    is_private_email: bool
    name: str | None


def invalid_ticket(status: int = 401) -> AppError:
    if status == 401:
        return unauthorized("invalid_ticket", "Invalid or expired sign-in ticket")
    return AppError(422, "invalid_ticket", "Invalid or expired sign-in ticket")


async def spend(
    db: AsyncSession, ticket: str, verifier: str, platform: str, *, status: int = 401
) -> Claim:
    """The claim a ticket carries; the ticket is spent and committed whatever the outcome."""
    if not TOKEN_PATTERN.match(ticket):
        raise invalid_ticket(status)
    row = await repo.get_ticket(db, hash_token(ticket))
    if row is None:
        raise invalid_ticket(status)
    now = utcnow()
    first_use = row.used_at is None
    if first_use:
        row.used_at = now
    ok = (
        first_use
        and row.purpose == "claim"
        and row.subject is not None
        and row.kind is not None
        and row.expires_at > now
        and hmac.compare_digest(row.challenge.encode(), s256(verifier).encode())
        and row.platform == platform
    )
    claim = _claim_of(row) if ok else None
    await db.commit()  # spent, whatever happens next
    if claim is None:
        raise invalid_ticket(status)
    return claim


async def peek(db: AsyncSession, ticket: str, verifier: str) -> Claim:
    """POST /auth/sso/ticket-info: the account an unspent claim ticket proves (not spent)."""
    if not TOKEN_PATTERN.match(ticket):
        raise invalid_ticket()
    row = await repo.peek_ticket(db, hash_token(ticket))
    if (
        row is None
        or row.used_at is not None
        or row.purpose != "claim"
        or row.subject is None
        or row.expires_at <= utcnow()
        or not hmac.compare_digest(row.challenge.encode(), s256(verifier).encode())
    ):
        raise invalid_ticket()
    return _claim_of(row)


def _claim_of(row: SsoTicket) -> Claim:
    assert row.subject is not None
    return Claim(
        provider=row.provider,
        subject=row.subject,
        email=row.email,
        kind=row.kind or "personal",
        hosted_domain=row.hosted_domain,
        is_private_email=bool(row.is_private_email),
        name=row.name,
    )


def check_allowed(claim: Claim, config: SignInConfig) -> None:
    """The server still takes such an account (a setting may have changed since the claim)."""
    if claim.provider == "apple":
        if not config.apple:
            raise not_found("apple_sign_in_disabled", "Sign in with Apple is not enabled here")
        return
    if not config.google:
        raise not_found("sso_disabled", "Google sign-in is not enabled on this server")
    if not config.identity_usable(claim.provider, claim.kind, claim.hosted_domain):
        # A personal account while those are off, or a domain no longer allowed.
        raise forbidden("domain_not_allowed", "This server does not take this Google account")


async def link_in_tx(
    db: AsyncSession,
    user: User,
    claim: Claim,
    via: str,
    now: datetime,
    *,
    actor_id: uuid.UUID | None = None,
) -> UserIdentity | None:
    """Link the claimed account to `user` (whose row the caller locked), in the caller's
    transaction. None when it is already theirs (nothing to do); 409 identity_in_use when it is
    someone else's (never said whose), 409 too_many_identities past five. A concurrent link of the
    same account surfaces at commit as an IntegrityError on IDENTITY_UNIQUE (the caller's 409)."""
    existing = await repo.get_identity(db, claim.provider, claim.subject)
    if existing is not None:
        if existing.user_id == user.id:
            return None
        raise conflict("identity_in_use", "This account is already linked to another account")
    if await repo.count_identities(db, user.id) >= MAX_IDENTITIES:
        raise conflict(
            "too_many_identities",
            f"At most {MAX_IDENTITIES} external accounts",
            details={"max": MAX_IDENTITIES},
        )
    identity = UserIdentity(
        user_id=user.id,
        provider=claim.provider,
        subject=claim.subject,
        email=claim.email,
        kind=claim.kind,
        hosted_domain=claim.hosted_domain,
        is_private_email=claim.is_private_email,
        linked_via=via,
        created_at=now,
        # Linking proves the person just signed in with it; a sign-in later moves it again.
        last_login_at=now if via in ("invite", "recovery") else None,
    )
    db.add(identity)
    await db.flush()
    # Review v0.1.105-main: an explicit link undoes an earlier unlink of the account.
    await repo.clear_link_exclusions(db, user.id, claim.provider, claim.subject, claim.email)
    await audit.record_in_tx(
        db,
        actor_id=actor_id or user.id,
        action="auth.identity_linked",
        target_type="user",
        target_id=user.id,
        details={
            "provider": claim.provider,
            "kind": claim.kind,
            "email": claim.email,
            "via": via,
        },
    )
    return identity


def is_identity_conflict(exc: Exception) -> bool:
    return IDENTITY_UNIQUE in str(getattr(exc, "orig", exc))
