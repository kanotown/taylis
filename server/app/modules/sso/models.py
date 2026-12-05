import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base
from app.core.ids import uuid7
from app.core.time import utcnow


class UserIdentity(Base):
    """An external account (Google's or Apple's `sub`) that signs in as a user (M48, docs/SSO.md
    §5; M214, docs/SIGN_IN.md §2 and §4)."""

    __tablename__ = "user_identities"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(16))  # google | apple (checked in code)
    subject: Mapped[str] = mapped_column(String(255))
    # As the provider reported it (at link time, then at each sign-in). A record only: a personal
    # account's address never goes to users.email (SIGN_IN.md §2).
    email: Mapped[str | None] = mapped_column(CITEXT)
    # M214: organization (an allowed Workspace domain) | personal (any other Google account, Apple).
    kind: Mapped[str] = mapped_column(
        String(16), default="organization", server_default="organization"
    )
    # Google's `hd` (updated at each sign-in); None for consumer accounts and Apple.
    hosted_domain: Mapped[str | None] = mapped_column(CITEXT)
    # Apple's 「メールを非公開」 (…@privaterelay.appleid.com).
    is_private_email: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # sso (M48's address link or auto-provision) | invite | recovery | settings.
    linked_via: Mapped[str] = mapped_column(String(16), default="sso", server_default="sso")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("user_identities_provider_subject_uniq", "provider", "subject", unique=True),
        Index("user_identities_user_idx", "user_id"),
    )


class SsoLinkExclusion(Base):
    """Review v0.1.105-main (docs/SIGN_IN.md §5.4): a Google account its person or an
    administrator unlinked from them. An organisation's account is otherwise linked again by its
    address at its next sign-in (§5.4 2), which undid the unlink; while this row is here it is
    not, and the sign-in answers identity_not_linked. Only an explicit link (「ログイン方法」, a
    recovery link) takes it away (claims.link_in_tx)."""

    __tablename__ = "sso_link_exclusions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(16))  # google
    subject: Mapped[str] = mapped_column(String(255))
    # The account's address when it was unlinked: another account with the same address (made
    # again in the Workspace) is not linked by it either.
    email: Mapped[str | None] = mapped_column(CITEXT)
    # Who unlinked it: the person, or the administrator (None once they are deleted).
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )

    __table_args__ = (
        Index(
            "sso_link_exclusions_user_provider_subject_uniq",
            "user_id",
            "provider",
            "subject",
            unique=True,
        ),
    )


class SsoRequest(Base):
    """One started sign-in: what the callback needs, bound to the browser by the state cookie
    (Google), or the nonce an iOS app hands to Apple (M214; `state` is the request id)."""

    __tablename__ = "sso_requests"

    state: Mapped[str] = mapped_column(Text, primary_key=True)
    nonce: Mapped[str] = mapped_column(Text)
    code_verifier: Mapped[str | None] = mapped_column(Text)  # PKCE with Google; None for Apple
    challenge: Mapped[str] = mapped_column(Text)  # the app's, copied onto the ticket
    platform: Mapped[str] = mapped_column(String(16))
    # M214 (docs/SIGN_IN.md §4): google | apple; login | claim; whether the iOS app that started
    # shows the Apple button (App Store guideline 4.8, §8).
    provider: Mapped[str] = mapped_column(String(16), default="google", server_default="google")
    purpose: Mapped[str] = mapped_column(String(16), default="login", server_default="login")
    apple_shown: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("sso_requests_expires_idx", "expires_at"),)


class SsoTicket(Base):
    """A one-time ticket; only its SHA-256 is kept. A `login` ticket names the person the app
    exchanges it for (2 minutes); a `claim` ticket (M214, 10 minutes) only proves an external
    account (`subject` …) that an invite, a recovery link, the settings or a re-authentication
    then uses (docs/SIGN_IN.md §1 and §5.5)."""

    __tablename__ = "sso_tickets"

    ticket_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    challenge: Mapped[str] = mapped_column(Text)
    platform: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider: Mapped[str] = mapped_column(String(16), default="google", server_default="google")
    purpose: Mapped[str] = mapped_column(String(16), default="login", server_default="login")
    # The external account: always on a claim ticket; `kind` also on a login ticket (the audit).
    subject: Mapped[str | None] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(CITEXT)
    kind: Mapped[str | None] = mapped_column(String(16))
    hosted_domain: Mapped[str | None] = mapped_column(CITEXT)
    is_private_email: Mapped[bool | None] = mapped_column(Boolean)
    name: Mapped[str | None] = mapped_column(String(80))  # the display name's first value

    __table_args__ = (
        Index("sso_tickets_expires_idx", "expires_at"),
        CheckConstraint(
            "(purpose = 'login' AND user_id IS NOT NULL) "
            "OR (purpose = 'claim' AND subject IS NOT NULL)",
            name="purpose",
        ),
    )
