import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, LargeBinary, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base
from app.core.ids import uuid7
from app.core.time import utcnow


class McpToken(Base):
    """A person's access token for the MCP endpoint (M195-1, docs/MCP.md §4). Only the SHA-256 of
    the secret is kept; it is shown once when made. Valid while not revoked, not expired, its
    person active and MCP on."""

    __tablename__ = "mcp_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # 'personal' (made by the person in the app's settings). M195-2's OAuth may add its own kind.
    kind: Mapped[str] = mapped_column(String(16), default="personal", server_default="personal")
    name: Mapped[str] = mapped_column(String(80))
    scope: Mapped[str] = mapped_column(String(16))  # read | read_write
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # user (the person), password_changed, admin (deactivation, reset, 「セッションを失効」),
    # anonymized.
    revoke_reason: Mapped[str | None] = mapped_column(String(32))

    __table_args__ = (
        CheckConstraint("kind IN ('personal')", name="kind"),
        CheckConstraint("scope IN ('read', 'read_write')", name="scope"),
        Index("mcp_tokens_user_active_idx", "user_id", postgresql_where=text("revoked_at IS NULL")),
    )

    @property
    def can_write(self) -> bool:
        return self.scope == "read_write"
