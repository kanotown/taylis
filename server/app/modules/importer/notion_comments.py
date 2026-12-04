"""M227 (docs/WIKI.md §34.3-8, §34.20, NOTION_SYNC.md §4.12): Notion's open comments as the Docs'
page comments (WIKI.md §34.11), written by the sync (notion_sync.NotionSync).

Reading (NotionSync._read_comments): for each page and row whose blocks the run read, the comments
Notion lists for the page's id, then for each of its blocks that can hold one (`commentable`), one
request each — unless the page's own answer already holds comments on blocks: Notion then lists a
page's every comment by its id, and the run asks no more blocks. Notion lists only open
(unresolved) comments, oldest first. A page whose comments were not all read (no Read comments
capability, an error, the run's deadline) is remembered as such (`UNREAD` in its version), so a
later run that may read comments reads it again.

Writing (`CommentSync.write`, after the pages and their links are written; one transaction per
page, the page's row in share mode like comments.create holds it, so its head stays put):

- a discussion (`discussion_id`) is a thread, its comments the thread's comments in Notion's order
  with Notion's times (`created_at`; `edited_at` when Notion says it was edited). import_refs
  remember a discussion (`comment_thread` → the thread; its version `r:<µs>` once the sync
  resolved it) and a comment (`comment` → the comment; its version the hash of the body written),
  so each run adds only what is new; a comment's `client_id` is a UUIDv5 of its Notion id;
- where: a comment on the page is on the whole page; one on a block is on the lines the block
  became (notion_blocks.Rendered.lines) with the start of the block's visible text (60 characters,
  as the phones quote a block) as its quote, placed and moved to the head like a new comment
  (doctext.anchors.place / reanchor); a block the body does not have (left out, on a 「続き」
  page, a page changed in Taylis since) or a comment on a property is on the whole page with a
  note at its start;
- who: the Notion person whose email is a Taylis person's writes it; anyone else's comment is the
  sync's author (the administrator who runs it) with 「（Notion：名前）」 before its text. Mentions
  are ``<@id>`` for those people, else ``@名前``; pages are their titles; attachments are not
  fetched (a line says how many);
- nobody is told: no activity item, no push, no wiki.commented, no follow — they are history.
  Readers of a page whose threads changed get wiki.comments.changed (a panel open reloads);
- Notion's later changes: a comment whose text changed in Notion is rewritten when nobody changed
  it in Taylis (its body still has the hash remembered); a thread Notion no longer lists (resolved
  or deleted there) is resolved once, when every comment of the page was read this run and nobody
  replied in Taylis; listed again while still resolved by the sync, it is reopened. A thread or
  comment deleted in Taylis is not made again;
- threads and comments made in Taylis are never touched; the limits of comments.create hold
  (200 open threads a page, 500 comments a thread: the rest is skipped and reported).
"""

import hashlib
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext import anchors as doc_anchors
from app.core.doctext import save as doc_save
from app.core.ids import uuid7
from app.core.time import utcnow
from app.modules.importer.models import ImportRef
from app.modules.importer.notion_api import compact_id
from app.modules.importer.notion_blocks import Block, comment_text
from app.modules.wiki import comment_anchors
from app.modules.wiki import comments as wiki_comments
from app.modules.wiki.comment_anchors import live_thread
from app.modules.wiki.comment_schemas import MAX_COMMENT_LENGTH
from app.modules.wiki.models import WikiComment, WikiPage

if TYPE_CHECKING:
    from app.modules.importer.notion_sync import Found, NotionSync

SOURCE = "notion"
THREAD = "comment_thread"
COMMENT = "comment"
# In a page's remembered version: its comments were not all read when it was (NotionSync.remember).
UNREAD = "n"
# The start of a block's visible text a thread on it quotes (as the phones quote a block).
QUOTE = 60
# client_id of a synced comment: uuid5 of its Notion id in this namespace.
CLIENT_IDS = uuid.UUID("6b1f3c2e-0d27-5a4e-9c1d-4e6f74696f6e")
# Blocks whose comments are not asked for: a sub-page's and a database's are their own, columns
# hold no text, a synced block's are on its blocks (a copy's on the original's page).
COMMENTLESS = ("child_page", "child_database", "column_list", "column", "synced_block")


def commentable(blocks: list[Block]) -> list[str]:
    """The ids of the blocks of a page whose comments are asked for, in the page's order."""
    out: list[str] = []

    def walk(items: list[Block]) -> None:
        for block in items:
            if block.type in ("child_page", "child_database"):
                continue
            if block.type == "synced_block" and block.value.get("synced_from"):
                continue  # a copy: its blocks are the original's
            if block.type not in COMMENTLESS:
                out.append(block.id)
            walk(block.children)

    walk(blocks)
    return out


@dataclass
class Discussion:
    """A Notion discussion: its comments (oldest first) and what it is on."""

    nid: str
    block: str | None  # the block it is on (compact id); None: the page
    property_id: str | None
    comments: list[dict[str, Any]] = field(default_factory=list)


def discussions(comments: list[dict[str, Any]], page: str) -> list[Discussion]:
    """The page's comments as discussions, in the order they started."""
    by_id: dict[str, Discussion] = {}
    ordered = sorted(
        comments, key=lambda c: (str(c.get("created_time") or ""), str(c.get("id") or ""))
    )
    for comment in ordered:
        cid = compact_id(str(comment.get("id") or ""))
        if not cid:
            continue
        did = compact_id(str(comment.get("discussion_id") or "")) or cid
        found = by_id.get(did)
        if found is None:
            parent = comment.get("parent") if isinstance(comment.get("parent"), dict) else {}
            assert isinstance(parent, dict)
            block = None
            if parent.get("type") == "block_id":
                block = compact_id(str(parent.get("block_id") or "")) or None
            prop = comment.get("property_id")
            found = by_id[did] = Discussion(
                did, None if block == page else block, prop if isinstance(prop, str) else None
            )
        found.comments.append(comment)
    return list(by_id.values())


def _hash(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def _when(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _stamp(at: datetime) -> str:
    """An import_refs version for a thread the sync resolved: when (µs since the epoch)."""
    return f"r:{int(at.timestamp() * 1_000_000)}"


@dataclass
class Tally:
    """M227: what a run did with Notion's comments (NotionSyncRunOut.comments)."""

    threads: int = 0  # threads made
    comments: int = 0  # comments added (each new thread's first one included)
    updated: int = 0  # comments rewritten after Notion changed them
    resolved: int = 0  # threads Notion no longer lists, resolved
    reopened: int = 0  # threads listed again, reopened
    skipped: int = 0  # comments not brought over (dropped: comment_skipped:<reason>)

    def out(self) -> dict[str, int]:
        return asdict(self)


class _Hooks:
    """What a comment's rich text needs: people by their email (else @name); a page is its
    title (a comment is in the message dialect, which has no page links)."""

    def __init__(self, job: "NotionSync") -> None:
        self.job = job

    def page_link(self, notion_id: str, label: str) -> str | None:
        return None

    def person(self, user: dict[str, Any], plain: str) -> str:
        uid = self.job.person_id(user)
        if uid is not None:
            return f"<@{uid}>"
        name = plain.strip() or self.job.person_name(user)
        return name if name.startswith("@") else f"@{name}"

    def file(self, block: Block) -> str | None:
        return None

    def inline_database(self, notion_id: str) -> bool:
        return False


class CommentSync:
    def __init__(self, job: "NotionSync") -> None:
        self.job = job
        self.db: AsyncSession = job.db
        self.tally = Tally()
        self.hooks = _Hooks(job)
        refs = job.refs
        self.synced = {tid for (kind, _), tid in refs.items() if kind == COMMENT}
        self.threads = {tid: sid for (kind, sid), tid in refs.items() if kind == THREAD}
        # The page being written: its open threads, and whether its readers should hear of it.
        self._open = 0
        self._changed = False

    # ---- the run ---------------------------------------------------------------------------

    async def write(self) -> None:
        for plan in self.job.plans:
            found = self.job.found.get(plan.key)
            if found is None or found.comments is None or not plan.live:
                continue
            try:
                await self._page(plan.key, plan.target, found)
            except BaseException:
                await self.db.rollback()
                raise
            await self.db.commit()

    async def _lock(self, page_id: uuid.UUID) -> WikiPage | None:
        """The page in share mode (a save waits): the head the anchors are placed on stays."""
        stmt = (
            select(WikiPage)
            .where(WikiPage.id == page_id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        page = (await self.db.execute(stmt)).scalar_one_or_none()
        return None if page is None or page.is_deleted else page

    async def _page(self, key: str, target: uuid.UUID, found: "Found") -> None:
        page = await self._lock(target)
        if page is None:
            return
        assert found.comments is not None
        body, spans = self.job.rendered.get(key, (page.body, {}))
        names = await comment_anchors.mention_names(self.db, {body, page.body})
        self._open = await comment_anchors.open_count(self.db, page.id)
        self._changed = False
        listed: set[str] = set()
        for discussion in discussions(found.comments, found.nid):
            listed.add(discussion.nid)
            for comment in discussion.comments:
                attached = comment.get("attachments")
                if isinstance(attached, list) and attached:
                    self.job.dropped.add("comment_attachments", key, len(attached))
            ref = self.job.refs.get((THREAD, discussion.nid))
            if ref is None:
                await self._new_thread(key, page, found, discussion, body, spans, names)
            else:
                await self._known_thread(key, page, found, discussion, ref)
        if found.comments_complete:
            await self._resolve_missing(page, listed)
        if self._changed:
            await self.db.flush()
            await comment_anchors.emit_changed(self.db, page.id, None)

    # ---- one comment -----------------------------------------------------------------------

    def _author(self, comment: dict[str, Any]) -> tuple[uuid.UUID | None, str]:
        user = comment.get("created_by") if isinstance(comment.get("created_by"), dict) else {}
        assert isinstance(user, dict)
        uid = self.job.person_id(user)
        shown = comment.get("display_name")
        name = shown.get("resolved_name") if isinstance(shown, dict) else None
        if not isinstance(name, str) or not name.strip():
            name = self.job.person_name(user)
        return (uuid.UUID(uid) if uid else None), " ".join(str(name).split())[:80] or "?"

    def _note(self, found: "Found", discussion: Discussion, placed: bool) -> str | None:
        """What a thread's first comment says before it when it is on the whole page instead of
        where it was in Notion."""
        if discussion.property_id is not None:
            name = discussion.property_id
            props = found.obj.get("properties")
            for prop_name, value in props.items() if isinstance(props, dict) else []:
                if isinstance(value, dict) and value.get("id") == discussion.property_id:
                    name = prop_name
                    break
            return f"（Notion ではプロパティ「{' '.join(name.split())[:60]}」へのコメント）"
        if discussion.block is not None and not placed:
            return "（Notion ではブロックへのコメント。場所は移せませんでした）"
        return None

    def _body(self, comment: dict[str, Any], note: str | None) -> str:
        uid, name = self._author(comment)
        text = comment_text(comment.get("rich_text"), self.hooks, self.job.zone)
        head = "" if uid is not None else f"（Notion：{name}）"
        parts = [note] if note else []
        if head or text:
            parts.append(head + text)
        attached = comment.get("attachments")
        if isinstance(attached, list) and attached:
            parts.append(f"（Notion の添付 {len(attached)} 件は移していません）")
        body = "\n".join(parts).strip() or "…"
        if len(body) > MAX_COMMENT_LENGTH:
            body = body[: MAX_COMMENT_LENGTH - 1] + "…"
        return body

    def _edited(self, comment: dict[str, Any]) -> datetime | None:
        made, edited = _when(comment.get("created_time")), _when(comment.get("last_edited_time"))
        return edited if made is not None and edited is not None and edited > made else None

    def _add(
        self,
        page: WikiPage,
        comment: dict[str, Any],
        *,
        thread_id: uuid.UUID,
        comment_id: uuid.UUID,
        body: str,
        anchor: dict[str, Any] | None = None,
    ) -> None:
        cid = compact_id(str(comment.get("id")))
        uid, _ = self._author(comment)
        self.db.add(
            WikiComment(
                id=comment_id,
                page_id=page.id,
                thread_id=thread_id,
                author_id=uid or self.job.actor.id,
                body=body,
                anchor=anchor,
                client_id=uuid.uuid5(CLIENT_IDS, cid),
                created_at=_when(comment.get("created_time")) or utcnow(),
                edited_at=self._edited(comment),
            )
        )
        self._ref(COMMENT, cid, comment_id, _hash(body))
        self.synced.add(comment_id)
        self.tally.comments += 1
        self._changed = True

    def _ref(self, kind: str, sid: str, target: uuid.UUID, version: str | None) -> None:
        self.db.add(
            ImportRef(
                source=SOURCE, kind=kind, source_id=sid, target_id=target, source_version=version
            )
        )
        self.job.refs[(kind, sid)] = target
        self.job.comment_versions[(kind, sid)] = version

    async def _version(self, kind: str, sid: str, version: str | None) -> None:
        await self.db.execute(
            update(ImportRef)
            .where(ImportRef.source == SOURCE, ImportRef.kind == kind, ImportRef.source_id == sid)
            .values(source_version=version)
        )
        self.job.comment_versions[(kind, sid)] = version

    def _skip(self, key: str, reason: str, n: int) -> None:
        if n > 0:
            self.tally.skipped += n
            self.job.dropped.add(f"comment_skipped:{reason}", key, n)

    # ---- threads ---------------------------------------------------------------------------

    async def _anchor(
        self,
        page: WikiPage,
        discussion: Discussion,
        body: str,
        spans: dict[str, tuple[int, int]],
        names: dict[str, str],
    ) -> tuple[dict[str, Any] | None, bool]:
        """(The thread's anchor on the head, None: the whole page; whether it is where Notion
        had it.)"""
        if discussion.block is None or discussion.property_id is not None:
            return None, True
        span = spans.get(discussion.block)
        if span is None or not body:
            return None, False
        lines = doc_anchors.split_lines(body)
        first, last = span
        shown = " ".join(doc_anchors.visible_line(line, names) for line in lines[first : last + 1])
        quote = doc_anchors.squash(shown)[:QUOTE]
        head = page.body

        def work() -> doc_anchors.Anchor:
            placed = doc_anchors.place(
                lines, line_start=first, line_end=last, quote=quote, names=names
            )
            if body != head:
                (placed,) = doc_anchors.reanchor([placed], body, head, names=names)
            return placed

        placed = await doc_save.run_off_loop(work)
        if placed.state != "ok":
            return None, False
        return comment_anchors.to_json(placed, page.head_rev_id), True

    async def _new_thread(
        self,
        key: str,
        page: WikiPage,
        found: "Found",
        discussion: Discussion,
        body: str,
        spans: dict[str, tuple[int, int]],
        names: dict[str, str],
    ) -> None:
        if self._open >= wiki_comments.MAX_OPEN_THREADS:
            self._skip(key, "too_many_threads", len(discussion.comments))
            return
        anchor, placed = await self._anchor(page, discussion, body, spans, names)
        if not placed:
            self.job.dropped.add("comment_unplaced", key)
        note = self._note(found, discussion, placed)
        root = uuid7()
        kept = discussion.comments[: wiki_comments.MAX_THREAD_COMMENTS]
        for n, comment in enumerate(kept):
            self._add(
                page,
                comment,
                thread_id=root,
                comment_id=root if n == 0 else uuid7(),
                body=self._body(comment, note if n == 0 else None),
                anchor=anchor if n == 0 else None,
            )
        self._skip(key, "too_many_comments", len(discussion.comments) - len(kept))
        self._ref(THREAD, discussion.nid, root, None)
        self.threads[root] = discussion.nid
        self.tally.threads += 1
        self._open += 1

    async def _known_thread(
        self, key: str, page: WikiPage, found: "Found", discussion: Discussion, ref: uuid.UUID
    ) -> None:
        rows = list(
            (
                await self.db.execute(
                    select(WikiComment)
                    .where(WikiComment.thread_id == ref)
                    .order_by(WikiComment.created_at, WikiComment.id)
                )
            )
            .scalars()
            .all()
        )
        root = next((r for r in rows if r.id == ref), None)
        new = [
            c
            for c in discussion.comments
            if (COMMENT, compact_id(str(c.get("id")))) not in self.job.refs
        ]
        if root is None or root.page_id != page.id or all(r.deleted_at is not None for r in rows):
            # Deleted in Taylis (or not this page's): not made again.
            self._skip(key, "deleted_in_taylis", len(new))
            return
        if discussion.block is not None and discussion.property_id is None and root.anchor is None:
            self.job.dropped.add("comment_unplaced", key)
        version = self.job.comment_versions.get((THREAD, discussion.nid)) or ""
        if (
            root.resolved_at is not None
            and version == _stamp(root.resolved_at)
            and self._open < wiki_comments.MAX_OPEN_THREADS
        ):
            # Resolved by the sync, open in Notion again.
            if root.anchor is not None:
                root.anchor = await wiki_comments._anchor_to_head(self.db, page, root.anchor)
            root.resolved_at = None
            root.resolved_by = None
            await self._version(THREAD, discussion.nid, None)
            self.tally.reopened += 1
            self._open += 1
            self._changed = True
        members = {r.id: r for r in rows}
        count = len(rows)
        placed = root.anchor is not None
        for comment in discussion.comments:
            cid = compact_id(str(comment.get("id")))
            target = self.job.refs.get((COMMENT, cid))
            note = self._note(found, discussion, placed) if target == root.id else None
            body = self._body(comment, note)
            if target is None:
                if count >= wiki_comments.MAX_THREAD_COMMENTS:
                    self._skip(key, "too_many_comments", 1)
                    continue
                self._add(page, comment, thread_id=root.id, comment_id=uuid7(), body=body)
                count += 1
                continue
            row = members.get(target)
            if row is None or row.body == body:
                continue
            written = self.job.comment_versions.get((COMMENT, cid))
            if row.deleted_at is not None or _hash(row.body) != written:
                if _hash(body) != written:  # Notion changed it, Taylis did too: left
                    self._skip(key, "edited_in_taylis", 1)
                continue
            row.body = body
            row.edited_at = self._edited(comment) or row.edited_at
            await self._version(COMMENT, cid, _hash(body))
            self.tally.updated += 1
            self._changed = True

    async def _resolve_missing(self, page: WikiPage, listed: set[str]) -> None:
        """The page's open threads the sync made whose discussions Notion no longer lists
        (resolved or deleted there): resolved, once, unless someone replied in Taylis."""
        roots = (
            (
                await self.db.execute(
                    select(WikiComment).where(
                        WikiComment.page_id == page.id,
                        WikiComment.id == WikiComment.thread_id,
                        WikiComment.resolved_at.is_(None),
                        live_thread(),
                    )
                )
            )
            .scalars()
            .all()
        )
        for root in roots:
            sid = self.threads.get(root.id)
            if sid is None or sid in listed:
                continue  # made in Taylis, or still open in Notion
            if (self.job.comment_versions.get((THREAD, sid)) or "").startswith("r:"):
                continue  # resolved by the sync once, reopened in Taylis: left open
            rows = (
                (await self.db.execute(select(WikiComment).where(WikiComment.thread_id == root.id)))
                .scalars()
                .all()
            )
            if any(r.deleted_at is None and r.id not in self.synced for r in rows):
                continue  # someone replied in Taylis: the conversation goes on there
            root.resolved_at = utcnow()
            root.resolved_by = self.job.actor.id
            if root.anchor is not None:
                root.anchor = {**root.anchor, "rev_id": str(page.head_rev_id)}
            await self._version(THREAD, sid, _stamp(root.resolved_at))
            self.tally.resolved += 1
            self._open -= 1
            self._changed = True
