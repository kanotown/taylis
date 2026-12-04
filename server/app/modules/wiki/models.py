"""Wiki pages (docs/WIKI.md §11.1, DATA_MODEL.md "wiki_pages"; migration 0095, M120)."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, INET, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base
from app.core.ids import uuid7
from app.core.time import utcnow


class WikiPage(Base):
    """A page of the workspace's one tree (WIKI.md §3). kind page | database | row (database and
    row from M123). Who may read and change it is wiki_effective_grants (access.py), never the
    conversations."""

    __tablename__ = "wiki_pages"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    # NULL: a top-level page (or one whose parent was purged while it was in the trash).
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="SET NULL")
    )
    # The ids from the root down to the parent (breadcrumbs, the subtree in one query).
    path: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(PG_UUID(as_uuid=True)), default=list)
    # The fractional index among its siblings (COLLATE "C"), made by the server (ordering.py).
    position: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16), default="page", server_default="page")
    title: Mapped[str] = mapped_column(String(200), default="", server_default="")
    # One emoji or a :custom: emoji.
    icon: Mapped[str | None] = mapped_column(String(64))
    body: Mapped[str] = mapped_column(Text, default="", server_default="")
    # +1 on every change of the body, title, icon, place, trash or access (the larger wins).
    version: Mapped[int] = mapped_column(BigInteger, default=1, server_default=text("1"))
    head_rev_id: Mapped[uuid.UUID] = mapped_column()
    # The change feed (WIKI.md §10, wiki_change_seq): meta_seq moves on every change the tree
    # shows (not on a body save); vis_seq when who can see it may have changed; created_seq once.
    meta_seq: Mapped[int] = mapped_column(BigInteger)
    vis_seq: Mapped[int] = mapped_column(BigInteger)
    created_seq: Mapped[int] = mapped_column(BigInteger)
    inherit_access: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    # Rows only (M123): {prop_id: value} and its text for search.
    props: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    props_text: Mapped[str | None] = mapped_column(Text)
    task_total: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    task_done: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # M145 (WIKI.md §22.3, migration 0108): a page template (top-level, out of the tree, search
    # and backlinks; GET /wiki/templates) or a database's row template (out of its query).
    is_template: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # M157 (WIKI.md §33, migration 0142): the cover (an image attached to this page) and where it
    # is cut (0 its top … 100 its bottom); the look everyone sees (全幅・小さな文字・フォント).
    cover_attachment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("attachments.id", ondelete="SET NULL")
    )
    cover_offset: Mapped[int] = mapped_column(SmallInteger, default=50, server_default=text("50"))
    full_width: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    small_text: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    font: Mapped[str] = mapped_column(String(8), default="default", server_default="default")
    # M157: locked (Notion's ページのロック): nothing of the page changes until someone with full
    # access unlocks it (a database: its schema and views too; its rows stay editable).
    locked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    locked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    # The root of the subtree that went to the trash together (restored and purged together).
    trash_root_id: Mapped[uuid.UUID | None] = mapped_column()

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None


class WikiPageRevision(Base):
    """One version of a page's body (like canvas_revisions, CANVAS.md §4.9).

    kind: create | save | merge | restore (each made the head) | side (a submitted body merged
    into the head) | erased | props (M123) | import (M125)."""

    __tablename__ = "wiki_page_revisions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("wiki_pages.id", ondelete="CASCADE"))
    version: Mapped[int | None] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(16))
    parent_rev_id: Mapped[uuid.UUID | None] = mapped_column()
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    props: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    client_save_id: Mapped[uuid.UUID | None] = mapped_column()
    label: Mapped[str | None] = mapped_column(String(80))
    lines_added: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    lines_removed: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class WikiGrant(Base):
    """A page's own access entry (WIKI.md §4.1): principal workspace (id NULL) | group | user,
    level view | edit | full."""

    __tablename__ = "wiki_grants"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("wiki_pages.id", ondelete="CASCADE"))
    principal_type: Mapped[str] = mapped_column(String(16))
    principal_id: Mapped[uuid.UUID | None] = mapped_column()
    level: Mapped[str] = mapped_column(String(8))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class WikiEffectiveGrant(Base):
    """The inherited result (WIKI.md §4.2 / §4.6): rewritten for a subtree in the transaction of
    every change of the tree or of access. `source_page_id`: the page whose own entry gave it."""

    __tablename__ = "wiki_effective_grants"

    # No primary key in the table (UNIQUE NULLS NOT DISTINCT); the ORM needs one to map it.
    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="CASCADE"), primary_key=True
    )
    principal_type: Mapped[str] = mapped_column(String(16), primary_key=True)
    principal_id: Mapped[uuid.UUID | None] = mapped_column(primary_key=True, nullable=True)
    level_rank: Mapped[int] = mapped_column(SmallInteger)
    source_page_id: Mapped[uuid.UUID] = mapped_column()


class WikiLink(Base):
    """A page's body links to another page (WIKI.md §3.3): backlinks."""

    __tablename__ = "wiki_links"

    src_page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="CASCADE"), primary_key=True
    )
    dst_page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="CASCADE"), primary_key=True
    )


class WikiNotice(Base):
    """An activity item (WIKI.md §9.3): kind mention (one per page while unread, like
    canvas_mentions) | shared (named in the page's access) | comment (M226: a comment on the page
    mentions me or answers a thread I am in; one per page while unread) | update (M228: someone
    else saved a page I follow; one per page while unread and on the same day, never pushed)."""

    __tablename__ = "wiki_notices"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("wiki_pages.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    rev_id: Mapped[uuid.UUID | None] = mapped_column()
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    excerpt: Mapped[str] = mapped_column(String(200), default="", server_default="")
    # kind shared: the level given.
    level: Mapped[str | None] = mapped_column(String(8))
    # kind comment (M226, migration 0146): the thread it opens and the comment the excerpt is of.
    thread_id: Mapped[uuid.UUID | None] = mapped_column()
    comment_id: Mapped[uuid.UUID | None] = mapped_column()
    # kind update (M228, migration 0147): who saved (the newest first), the lines added / removed
    # summed over the saves, and the head before the first of them (`rev_id` is the newest).
    actor_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(PG_UUID(as_uuid=True)))
    lines_added: Mapped[int | None] = mapped_column(Integer)
    lines_removed: Mapped[int | None] = mapped_column(Integer)
    from_rev_id: Mapped[uuid.UUID | None] = mapped_column()
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class WikiPageVisit(Base):
    """M224 (WIKI.md §34.3-6, migration 0145): a page one person opened — when last and how many
    times (one visit per 10 minutes at most). Their own 「最近」 (GET /wiki/recent lists only the
    live pages they can read now); the page info counts the people, never names them."""

    __tablename__ = "wiki_page_visits"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="CASCADE"), primary_key=True
    )
    visited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    visits: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))


class WikiPageViewDay(Base):
    """M224: a page's visits on one day (UTC), with nobody's id (「閲覧 N 回（直近 30 日）」)."""

    __tablename__ = "wiki_page_view_days"

    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    views: Mapped[int] = mapped_column(Integer)


class WikiTombstone(Base):
    """A purged page, for the change feed's `removed` (kept 30 days)."""

    __tablename__ = "wiki_tombstones"

    page_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger)
    purged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WikiDatabase(Base):
    """A database page's schema and saved views (WIKI.md §5, migration 0096, M123). Rows are the
    pages of kind row below it; their values are in wiki_pages.props."""

    __tablename__ = "wiki_databases"

    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="CASCADE"), primary_key=True
    )
    # {"properties": [{"id", "name", "type", "options", "number_format", "relation"}]}
    schema_doc: Mapped[dict[str, Any]] = mapped_column("schema", JSONB)
    # [{"id", "name", "type", "columns", "sort", "filter", "date_prop_id"}]
    views: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # +1 on every schema or view change (a change written on an older one is refused).
    schema_version: Mapped[int] = mapped_column(BigInteger, default=1, server_default=text("1"))
    # M145: the row template 「新規」 starts from (a row of this database with is_template).
    default_template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="SET NULL")
    )


class WikiRelation(Base):
    """One link of a relation property (WIKI.md §5.7): row `src_page_id` links to row
    `dst_page_id` through `prop_id` of the database `src_database_id`. A two-way relation's
    reverse property reads the same rows from the other end."""

    __tablename__ = "wiki_relations"

    src_page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="CASCADE"), primary_key=True
    )
    prop_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    dst_page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="CASCADE"), primary_key=True
    )
    src_database_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="CASCADE")
    )
    # The order in the source's cell.
    position: Mapped[int] = mapped_column(Integer)
    # When it was made: the order in the reverse cell.
    seq: Mapped[int] = mapped_column(
        BigInteger, server_default=text("nextval('wiki_relation_seq')")
    )


class WikiPropLegacy(Base):
    """A value a type change could not convert (WIKI.md §5.2), kept 30 days: changing the type
    back brings it back."""

    __tablename__ = "wiki_props_legacy"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("wiki_pages.id", ondelete="CASCADE"))
    prop_id: Mapped[str] = mapped_column(String(24))
    prop_type: Mapped[str] = mapped_column(String(16))
    value: Mapped[Any] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class WikiFavorite(Base):
    """M157 (WIKI.md §33): a page one person starred (「お気に入り」), in their order (a fractional
    key, ordering.py). Listed only while they can read it and it is not in the trash."""

    __tablename__ = "wiki_favorites"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class WikiFollow(Base):
    """M228 (WIKI.md §34.3-9, migration 0147): a page one person follows — they made it or
    commented on it (`reason` auto, U8; an edit alone never follows), or chose 「フォロー」
    (manual). Someone else's save of it is an activity item page_update for them (never a push)
    while they can read it."""

    __tablename__ = "wiki_follows"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="CASCADE"), primary_key=True
    )
    reason: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class WikiComment(Base):
    """M226 (WIKI.md §34.3-8, §34.11, migration 0146): one comment of a page. The thread's first
    comment (id = thread_id) holds what the thread is about: `anchor` (NULL: the whole page; see
    app/core/doctext/anchors.py), moved by the server on every new head and never written into the
    body, and whether the thread is resolved. A deleted comment keeps its row (body "") while its
    thread has live ones."""

    __tablename__ = "wiki_comments"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("wiki_pages.id", ondelete="CASCADE"))
    thread_id: Mapped[uuid.UUID] = mapped_column()
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    body: Mapped[str] = mapped_column(Text)
    # SQL NULL for none (not the JSON null: the CHECK of migration 0146 reads it).
    anchor: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    client_id: Mapped[uuid.UUID] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def is_thread(self) -> bool:
        return self.id == self.thread_id


class WikiCommentRead(Base):
    """M226: how far one person has read a page's comments (the unread dot, every device)."""

    __tablename__ = "wiki_comment_reads"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_pages.id", ondelete="CASCADE"), primary_key=True
    )
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WikiShareLink(Base):
    """M236 (WIKI.md §34.3-17, §34.25, migration 0149): 「リンクで公開」 — one page (with `subtree`,
    the pages below it that its creator has full access to) for anyone holding the token, read
    only. Only the token's SHA-256 is kept (the token is shown once, when the link is made); the
    password is Argon2id. Whether it works is decided on every request
    (app.modules.wiki.shares.link_state)."""

    __tablename__ = "wiki_share_links"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("wiki_pages.id", ondelete="CASCADE"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    password_hash: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    subtree: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    note: Mapped[str | None] = mapped_column(String(80))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )

    __table_args__ = (
        Index("wiki_share_links_page_idx", "page_id", postgresql_where=text("revoked_at IS NULL")),
        Index("wiki_share_links_created_by_idx", "created_by"),
    )


class WikiShareEvent(Base):
    """M236: how the public side used a link (open: a page read; password_failed; refused: a rate
    limit), kept WIKI_SHARE_EVENTS_DAYS (180)."""

    __tablename__ = "wiki_share_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    link_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wiki_share_links.id", ondelete="CASCADE")
    )
    page_id: Mapped[uuid.UUID | None] = mapped_column()
    kind: Mapped[str] = mapped_column(String(16))
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("kind IN ('open', 'password_failed', 'refused')", name="kind_values"),
        Index("wiki_share_events_link_idx", "link_id", "created_at"),
        Index("wiki_share_events_created_idx", "created_at"),
    )
