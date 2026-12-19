"""外部サイトの門番 (site gate, M255, docs/SITE_GATE.md §4): the gate's settings and the sites it
guards, one folder each, with the person who may say whether it is open to everyone, and the share
links (M256) that let someone without an account read one site."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base
from app.core.ids import uuid7
from app.core.time import utcnow

DEFAULT_SESSION_HOURS = 24
MAX_SESSION_HOURS = 336  # 14 days
MAX_LINKS_PER_SITE = 50
LINK_LABEL_MAX = 60
LINK_DAYS_MAX = 366


class SiteGateSettings(Base):
    """The administrator's settings (one row; a missing row reads as the defaults: off, no key).

    The gate's key is never stored: it is derived from SECRET_KEY and `key_id` (gate.secret_for),
    so a copy of the database alone does not give it, and a new key is a new `key_id`."""

    __tablename__ = "site_gate_settings"

    singleton: Mapped[bool] = mapped_column(Boolean, primary_key=True, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Where the gate answers, e.g. https://sites.example.ac.jp (no trailing slash, no query).
    base_url: Mapped[str | None] = mapped_column(String(200))
    key_id: Mapped[str | None] = mapped_column(String(64))
    key_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Guests may read the guarded sites too (on by default: anyone with an account).
    allow_guests: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    # How long a browser stays let in after signing in (1-336 hours, 14 days).
    session_hours: Mapped[int] = mapped_column(
        Integer, default=DEFAULT_SESSION_HOURS, server_default=text(str(DEFAULT_SESSION_HOURS))
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (
        CheckConstraint("singleton", name="site_gate_settings_singleton"),
        CheckConstraint(
            f"session_hours BETWEEN 1 AND {MAX_SESSION_HOURS}", name="session_hours_range"
        ),
    )


class Site(Base):
    """One guarded folder (the first part of the address under the gate) and its owner. An
    administrator registers it; the owner (or an administrator) opens it to everyone or closes it.
    A folder nobody registered is closed."""

    __tablename__ = "sites"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    folder: Mapped[str] = mapped_column(String(64), unique=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    public: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (Index("ix_sites_owner_id", "owner_id"),)


class SiteLink(Base):
    """A share link (M256, docs/SITE_GATE.md §11): whoever opens it may read this one site, without
    an account, until it expires or its owner stops it (the row goes). The link itself is never
    stored: it is the row's id signed with the gate's key and the site's folder (gate.link_token),
    so the owner can copy it again, and a new key or a new folder makes a new link."""

    __tablename__ = "site_links"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sites.id", ondelete="CASCADE"))
    # Who it is for, in the owner's words ("○○先生").
    label: Mapped[str] = mapped_column(String(LINK_LABEL_MAX))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (Index("ix_site_links_site_id", "site_id"),)
