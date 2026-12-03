import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, LargeBinary, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base


class MessageEmbedding(Base):
    """A message's vector for semantic search (M204, docs/SEMANTIC_SEARCH.md §1 D5, §4.5),
    written only by the indexing loop. Like the body it stays on the server (SECURITY.md)."""

    __tablename__ = "message_embeddings"

    message_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    # The model's id (SEMANTIC_MODEL): a row of another model is out of date.
    model: Mapped[str] = mapped_column(Text)
    # The unit vector as int8 (x127), `dim` bytes. NULL: looked at, nothing to embed (a message
    # shorter than MIN_CHARS once mentions read as names), so the loop does not look again.
    vec: Mapped[bytes | None] = mapped_column(LargeBinary)
    # The version of the body this row was made from: the message's edited_at, else created_at
    # (an edit after it makes the row out of date; never the time of writing, which an edit
    # committed while the loop worked would precede).
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
