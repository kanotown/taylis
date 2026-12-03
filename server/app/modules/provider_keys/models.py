import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    LargeBinary,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base
from app.core.time import utcnow

# docs/AI.md §16: the services whose key an administrator may enter: the AI providers (bots,
# summaries, 「AI に聞く」, the paper digest's model), the paper digest's optional keys and (M212,
# docs/NOTION_SYNC.md N4) the token of the Notion integration the Docs sync reads with.
ANTHROPIC = "anthropic"
OPENAI = "openai"
OPENALEX = "openalex"
NCBI = "ncbi"
NOTION = "notion"
PROVIDERS: tuple[str, ...] = (ANTHROPIC, OPENAI, OPENALEX, NCBI, NOTION)

HINT_LENGTH = 4
MAX_CHECK_ERROR_LENGTH = 32


class ProviderKey(Base):
    """An administrator-entered API key (M197, docs/AI.md §16), AES-256-GCM encrypted with a key
    derived from SECRET_KEY (crypto.py). Only the last 4 characters are kept in clear. The row is
    read by the resolver (service.py) and the admin API, which never returns the key."""

    __tablename__ = "provider_keys"

    provider: Mapped[str] = mapped_column(String(16), primary_key=True)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    nonce: Mapped[bytes] = mapped_column(LargeBinary)
    key_hint: Mapped[str] = mapped_column(String(HINT_LENGTH))
    set_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    set_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    # The last 確かめる of this key (a new key clears them): a short code, never a provider's text.
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_check_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_check_error: Mapped[str | None] = mapped_column(String(MAX_CHECK_ERROR_LENGTH))

    __table_args__ = (
        CheckConstraint(
            "provider IN ('anthropic', 'openai', 'openalex', 'ncbi', 'notion')",
            name="provider_values",
        ),
        CheckConstraint("octet_length(nonce) = 12", name="nonce_length"),
    )
