import uuid
from datetime import datetime

from sqlalchemy import (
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base
from app.core.ids import uuid7
from app.core.time import utcnow


class McpToken(Base):
    """A person's access to the MCP endpoint (docs/MCP.md §4, §11).

    kind 'personal' (M195-1): a token made in the app's settings; `token_hash` is the SHA-256 of
    the secret, shown once. kind 'oauth' (M195-2): one connection an AI app made through OAuth
    (claude.ai, Claude Code): `token_hash` is NULL, the access and refresh tokens live in
    `mcp_oauth_tokens` (one row per pair issued), `expires_at` is when the refresh token stops
    working (moved on at each refresh, never past `created_at` + MCP_OAUTH_CONNECTION_MAX_DAYS),
    `client_pk` the client and `resource` the MCP URL its tokens were issued for (RFC 8707).

    Valid while not revoked, not expired, its person active and MCP on. Revoking the row (the
    person, a password change, an administrator, an anonymisation) ends every token of it."""

    __tablename__ = "mcp_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16), default="personal", server_default="personal")
    name: Mapped[str] = mapped_column(String(80))
    scope: Mapped[str] = mapped_column(String(16))  # read | read_write
    token_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # user (the person), password_changed, admin (deactivation, reset, 「セッションを失効」),
    # anonymized; OAuth also client (the app revoked it), refresh_reuse, code_reuse.
    revoke_reason: Mapped[str | None] = mapped_column(String(32))
    client_pk: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("mcp_oauth_clients.id", ondelete="CASCADE")
    )
    resource: Mapped[str | None] = mapped_column(String(512))

    __table_args__ = (
        CheckConstraint("kind IN ('personal', 'oauth')", name="kind"),
        CheckConstraint("scope IN ('read', 'read_write')", name="scope"),
        CheckConstraint(
            "(kind = 'personal' AND token_hash IS NOT NULL AND client_pk IS NULL) OR "
            "(kind = 'oauth' AND token_hash IS NULL AND client_pk IS NOT NULL "
            "AND resource IS NOT NULL)",
            name="kind_fields",
        ),
        Index("mcp_tokens_user_active_idx", "user_id", postgresql_where=text("revoked_at IS NULL")),
    )

    @property
    def can_write(self) -> bool:
        return self.scope == "read_write"


class McpOAuthClient(Base):
    """An OAuth client of the MCP server (M195-2, docs/MCP.md §11.3).

    kind 'cimd': the client_id is an https URL whose JSON document (a Client ID Metadata Document)
    names the client and its redirect URIs; it is fetched and kept until `metadata_expires_at`.
    kind 'dcr': registered at /oauth/register (RFC 7591); the client_id is ours. Both are public
    clients (PKCE, no secret). The name is what the client says about itself."""

    __tablename__ = "mcp_oauth_clients"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    client_id: Mapped[str] = mapped_column(String(512), unique=True)
    kind: Mapped[str] = mapped_column(String(8))  # cimd | dcr
    name: Mapped[str] = mapped_column(String(80))
    redirect_uris: Mapped[list[str]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    # The last time a person connected it (a code exchanged). A registration never used is
    # removed after 30 days.
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # CIMD: when the document is fetched again (HTTP caching, kept between 5 minutes and a day).
    metadata_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("kind IN ('cimd', 'dcr')", name="kind"),
        Index("mcp_oauth_clients_unused_idx", "created_at", postgresql_where=text("kind = 'dcr'")),
    )


class McpOAuthRequest(Base):
    """One authorization request (/oauth/authorize) waiting for the person's answer on the consent
    page, and then its one-time code (only the SHA-256 is kept). Removed a day later."""

    __tablename__ = "mcp_oauth_requests"

    # Random (uuid4): the consent page's address carries it.
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    client_pk: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mcp_oauth_clients.id", ondelete="CASCADE")
    )
    redirect_uri: Mapped[str] = mapped_column(Text)
    state: Mapped[str | None] = mapped_column(Text)
    code_challenge: Mapped[str] = mapped_column(String(64))
    resource: Mapped[str] = mapped_column(String(512))
    scope: Mapped[str] = mapped_column(String(16))  # what the client asked: read | read_write
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # to answer
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision: Mapped[str | None] = mapped_column(String(8))  # approved | denied
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    granted_scope: Mapped[str | None] = mapped_column(String(16))
    code_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32), unique=True)
    code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    code_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The connection the code made (revoked if the code is presented again).
    token_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("mcp_tokens.id", ondelete="SET NULL")
    )

    __table_args__ = (Index("mcp_oauth_requests_created_idx", "created_at"),)


class McpOAuthToken(Base):
    """One access token and its refresh token, issued for an OAuth connection (`mcp_tokens` row
    of kind 'oauth'). Only SHA-256s are kept. A refresh marks `refresh_used_at` and issues the
    next pair; presenting a used refresh token again revokes the connection (reuse detection),
    except the retry of the last refresh within 30 seconds (a lost answer)."""

    __tablename__ = "mcp_oauth_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    token_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("mcp_tokens.id", ondelete="CASCADE"))
    access_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    access_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    refresh_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    refresh_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )

    __table_args__ = (Index("mcp_oauth_tokens_token_idx", "token_id"),)
