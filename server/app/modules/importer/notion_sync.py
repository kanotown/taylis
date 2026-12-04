"""The sync from the Notion API into the Docs (M212, docs/NOTION_SYNC.md).

One run reads what the integration can see in Notion and writes it with the zip import's rules
(notion_import.NotionImport, M125: this class is a NotionImport whose plan comes from the API
instead of an export):

- the same references: `import_refs (source = 'notion')`, a page, a database and a row by its
  Notion id in 32 hex digits (the export's file names carry the same id), so a page imported from
  a zip is updated by the sync (N3);
- the same merge rules (N2): what is new is added; a page nobody changed in Taylis since the import
  is overwritten by a new version of kind `import` when Notion's differs; a page changed in Taylis
  is left and reported; a page in Taylis' trash or deleted there is not made again;
- a page, a row and a database are read again only when their `last_edited_time` differs from the
  one the last sync remembered (`import_refs.source_version`, N6); rows come with their values from
  the data source's query, so only a changed row's blocks are read;
- the blocks become Markdown (notion_blocks.py, N7), the properties typed values (no guessing:
  the API has the types), the files the pages hold attachments (N8; the same file — the same block
  and the same stored file in Notion — is not fetched again, and a file the page already has from
  the zip import is used again by its content's hash), people by their email (N9);
- what is gone from Notion (deleted, archived, in its trash, no longer shared) is reported once and
  never deleted in Taylis (N10);
- reading stops at the run's deadline (30 minutes, N11): what was read is written, the rest comes
  with the next run (its pages keep their old version, so they are read then).

`only` (N14, 「Notion の内容で上書き」): one page or row that the sync left because it was edited in
Taylis is read now and written as a new version of kind `import` whatever Taylis has.

M220 (docs/WIKI.md §34.3-1, NOTION_SYNC.md §4.9):
- a page's (a database's, a row's) icon and cover come along when Taylis has none (an icon or a
  cover change makes no version in Taylis, so an empty one is the only safe sign that nobody chose
  one): an emoji as it is, a custom emoji as ``:name:`` when Taylis has one of that name, a cover
  fetched into the page's attachments (Notion's own files, and its gallery's — notion.so and
  Unsplash — but no other outside link); only for what is read this run, never on a locked page;
- the run counts what the Docs cannot hold (`dropped`, by a short code with the pages that have
  the most): the converter's (notion_blocks.Rendered.dropped), icons and covers left out, the
  properties that are only values (formulas, rollups, statuses, IDs, files …) with the functions
  the formulas use, the views of each database, the open comments of each page (when the
  integration may read them: a 403 is noted once and the counting stops), the files not fetched.
  It is about what the run read (the first run reads everything);
- the remembered version carries the converter's (`stamp`), so a new conversion reads every page
  once more: a page nobody edited in Taylis gets the new form as a version of kind `import`.

M222 (docs/WIKI.md §34.3-3, NOTION_SYNC.md §4.10): every run reads each database's views (by its
data source, so the linked views of it on other pages come too) and brings them over
(notion_views.py): the database's own as its views, a linked view as a page-only view of the page
that holds it (`host_page_id`), whose `child_database` line becomes the embed
``![title](page:<database>#view=<id>)``. A view keeps the Notion view's id (`n` + its SHA-1), and
import_refs remember which views the sync made (`view`) and which database a linked one shows
(`linked`), so a view deleted in Taylis is not made again and a page read alone (N14) still
embeds its view. A view changed in Taylis is left (reported); the lab's own views are never
touched.

M227 (docs/WIKI.md §34.3-8, NOTION_SYNC.md §4.12): the open comments of each page and row read
this run (the page's, and its blocks') become the page's comment threads (notion_comments.py),
after the pages are written; nobody is told of them. The M220 count of comments is now what was
brought over (`SyncResult.comments`); a page whose comments could not all be read is remembered
with `UNREAD`, and read again by a run that can read comments.
"""

import hashlib
import json
import logging
import re
import tempfile
import time
import unicodedata
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from datetime import time as dtime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.ids import uuid7
from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.attachments import service as attachments
from app.modules.attachments import sniff
from app.modules.attachments.blobstore import BlobStore
from app.modules.attachments.images import IMAGE_TYPES
from app.modules.attachments.models import Attachment
from app.modules.emoji.models import CustomEmoji
from app.modules.importer import notion_comments as nc
from app.modules.importer import notion_views as nv
from app.modules.importer.models import ImportRef
from app.modules.importer.notion_api import (
    FileNotFetched,
    FileTooLarge,
    NotionClient,
    NotionError,
    NotionForbidden,
    NotionNotFound,
    NotionUnauthorized,
    compact_id,
)
from app.modules.importer.notion_blocks import (
    FILE_TYPES,
    Block,
    file_name,
    inline_text,
    plain_text,
    render,
)
from app.modules.importer.notion_export import (
    ExportFiles,
    Guess,
    Link,
    Tree,
    _Entry,
    _opener,
    label_text,
)
from app.modules.importer.notion_import import (
    Column,
    DatabaseLine,
    DatabasePlan,
    FilePlan,
    NotionImport,
    Options,
    Plan,
)
from app.modules.users.models import User
from app.modules.wiki import dbschema as ds
from app.modules.wiki import events
from app.modules.wiki.db_schemas import MAX_CELL_FILES
from app.modules.wiki.models import WikiDatabase, WikiPage
from app.modules.wiki.schemas import MAX_DEPTH

log = logging.getLogger("app.importer.notion")

SOURCE = "notion"
DELETED = "deleted"  # import_refs.source_version of what a sync reported gone from Notion
MAX_BLOCK_DEPTH = 30
# What a run checks of the pages it no longer sees (the rest the next run).
MAX_GONE_CHECKS = 300
MAX_ITEMS = 1000
# M220: the converter's version, remembered with each page's last_edited_time (`stamp`): when the
# conversion changes, every page is read once more and gets the new form. M229: "3" (a row's
# files are its files cell now, no longer links at the end of its body). M227: "4" (every page
# is read once more for its comments). M233: "5" (date mentions are date chips).
CONVERTER = "5"
# M220: the `dropped` report: at most this many kinds, each with this many pages as examples.
MAX_DROPPED_KINDS = 80
DROPPED_EXAMPLES = 5
_NID = re.compile(r"^[0-9a-f]{32}$")
# An icon: one emoji (as wiki/service.py takes it) or a custom emoji's :name:.
_CUSTOM_ICON = re.compile(r"^:[a-z0-9][a-z0-9_+-]{1,31}:$")
# The outside covers fetched: Notion's own gallery (its pictures and Unsplash's), nothing else.
_GALLERY_COVER = re.compile(
    r"^https://(?:(?:www\.)?notion\.so/images/page-cover/[\w.%-]+|images\.unsplash\.com/\S+)$"
)
# A formula's functions (`if(`, `.map(`): the names before "(" outside its strings.
_FORMULA_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
_FORMULA_CALL = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(")
NOTION_COLORS = {
    "default": "gray",
    "gray": "gray",
    "brown": "brown",
    "orange": "orange",
    "yellow": "yellow",
    "green": "green",
    "blue": "blue",
    "purple": "purple",
    "pink": "pink",
    "red": "red",
}
# Notion property type → the Docs' (WIKI.md §5.2). Formulas follow their values; relations are
# relations within the synced databases (else their titles as text). M229 (WIKI.md §34.3-10): a
# status is a select with its groups, a unique ID keeps Notion's numbers, files are a files cell
# (Notion's own files; an outside link stays a link at the end of the row's body), and a rollup is
# a rollup when its relation is synced and it reads what the Docs can (else its values).
DIRECT_TYPES = {
    "rich_text": "text",
    "number": "number",
    "select": "select",
    "status": "select",
    "files": "files",
    "multi_select": "multi_select",
    "date": "date",
    "people": "person",
    "created_by": "person",
    "last_edited_by": "person",
    "checkbox": "checkbox",
    "url": "url",
    "email": "text",
    "phone_number": "text",
    "created_time": "date",
    "last_edited_time": "date",
    "unique_id": "unique_id",
}
# M229: Notion's rollup functions → the Docs' (the others stay values: percent_unchecked,
# count_per_group, percent_per_group).
ROLLUP_FNS = {
    "count": "count_all",
    "count_all": "count_all",
    "count_values": "count_values",
    "empty": "count_empty",
    "not_empty": "count_not_empty",
    "unique": "count_unique",
    "count_unique_values": "count_unique",
    "percent_empty": "percent_empty",
    "percent_not_empty": "percent_not_empty",
    "sum": "sum",
    "average": "average",
    "median": "median",
    "min": "min",
    "max": "max",
    "range": "range",
    "earliest_date": "earliest",
    "latest_date": "latest",
    "date_range": "date_range",
    "checked": "checked",
    "count_checked": "checked",
    "unchecked": "unchecked",
    "count_unchecked": "unchecked",
    "percent_checked": "percent_checked",
    "show_original": "show_original",
    "show_unique": "show_unique",
}
# M229: a status group's name → the Docs' group (else by its place: the first, the second, the
# third).
STATUS_GROUP_NAMES = {
    "to-do": "todo",
    "to do": "todo",
    "todo": "todo",
    "not started": "todo",
    "未着手": "todo",
    "in progress": "doing",
    "doing": "doing",
    "進行中": "doing",
    "complete": "done",
    "completed": "done",
    "done": "done",
    "完了": "done",
}
NOTES = {
    "status": "ステータス（グループ付きのセレクト）",
    "files": "ファイル（Notion のファイルを添付に）",
    "email": "メール → テキスト",
    "phone_number": "電話 → テキスト",
    "created_time": "作成日時（Notion の値）",
    "last_edited_time": "更新日時（Notion の値）",
    "created_by": "作成者（Notion の人）",
    "last_edited_by": "更新者（Notion の人）",
    "unique_id": "一意の ID（Notion の番号）",
}


class NotionPageGone(Exception):
    """N14: the page to overwrite is no longer in Notion (deleted, in the trash, archived,
    or not shared with the integration)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def stamp(edited: str, *, comments: bool = True) -> str:
    """M220: what `import_refs.source_version` keeps of a page read: its last_edited_time and
    the converter's version (40 characters at most). M227: `comments=False` marks a page whose
    comments were not all read (notion_comments.UNREAD)."""
    return f"{edited[:36]}#{CONVERTER}{'' if comments else nc.UNREAD}"


def formula_functions(expression: Any) -> list[str]:
    """M220: the functions a formula 2.0 expression calls (``if``, ``dateAdd``, ``map`` …)."""
    if not isinstance(expression, str):
        return []
    text = _FORMULA_STRING.sub('""', expression)
    return [name[:40] for name in _FORMULA_CALL.findall(text) if name != "prop"]


class Dropped:
    """M220: what the Docs cannot hold, counted by kind and by the page it was in."""

    def __init__(self) -> None:
        self.by_kind: dict[str, Counter[str]] = {}

    def add(self, kind: str, key: str | None, n: int = 1) -> None:
        if n > 0:
            self.by_kind.setdefault(kind, Counter())[key or ""] += n

    def note(self, kind: str) -> None:
        """A kind with nothing counted (e.g. the comments could not be read)."""
        self.by_kind.setdefault(kind, Counter())

    def report(self, example: Callable[[str], dict[str, Any] | None]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for kind, pages in self.by_kind.items():
            keys = sorted((k for k in pages if k), key=lambda k: (-pages[k], k))
            examples = [e for e in map(example, keys[:DROPPED_EXAMPLES]) if e is not None]
            out.append(
                {
                    "kind": kind[:80],
                    "count": sum(pages.values()),
                    "pages": len(keys),
                    "examples": examples,
                }
            )
        out.sort(key=lambda d: (-d["count"], d["kind"]))
        return out[:MAX_DROPPED_KINDS]


def _sha(value: str, n: int = 16) -> str:
    return hashlib.sha1(value.encode()).hexdigest()[:n]


def _sha256(path: Path) -> bytes:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def _title_key(title: str) -> str:
    return unicodedata.normalize("NFKC", title).casefold()


def page_title(obj: dict[str, Any]) -> str:
    """A page's (or a row's) title: its title property's text."""
    props = obj.get("properties")
    if isinstance(props, dict):
        for value in props.values():
            if isinstance(value, dict) and value.get("type") == "title":
                return " ".join(plain_text(value.get("title")).split())[:200]
    return ""


def gone_reason(obj: dict[str, Any]) -> str | None:
    """Why a page or database Notion still answers for is gone (None: it is there)."""
    if obj.get("in_trash") or obj.get("archived") is True:
        return "in_notion_trash"
    if obj.get("is_archived"):
        return "archived_in_notion"
    return None


@dataclass
class Found:
    """A page, a database or a row the run found in Notion."""

    nid: str
    kind: str  # page | database | row
    obj: dict[str, Any]
    title: str
    edited: str  # last_edited_time (a database: its own or its data source's, the later)
    parent: str | None = None  # the Notion parent's nid after resolution (None: at the top)
    source: dict[str, Any] | None = None  # a database: its (first) data source
    rows: list[str] = field(default_factory=list)  # a database: its rows' nids, in order
    database: str | None = None  # a row: its database's nid
    blocks: list[Block] | None = None  # read this run
    child_order: list[str] = field(default_factory=list)  # sub-pages in the body's order
    # M222, a database: its views as Notion answers them (None: not read this run).
    views: list[dict[str, Any]] | None = None
    # M227, a page or a row read this run: its open comments (the page's and its blocks'; None:
    # not read), and whether every one of them was (a thread Notion no longer lists is resolved
    # only then).
    comments: list[dict[str, Any]] | None = None
    comments_complete: bool = False


@dataclass
class Linked:
    """M222: a linked database (a `child_database` block of a page that shows another database
    through views of its own): the database it shows, its first view (the page's view; Notion
    shows one at a time, the Docs' embed one), how many more it has, the page holding it."""

    database: str  # the nid of the database it shows
    view: dict[str, Any]
    host: str | None
    extra: int = 0


@dataclass
class SyncFile(FilePlan):
    # The page already has this file (the zip import's attachment, same content): only the
    # reference is written.
    adopt: bool = False


@dataclass
class SyncColumn(Column):
    notion: dict[str, Any] = field(default_factory=dict)  # the Notion property's schema


@dataclass
class Look:
    """M220: the icon and the cover a page gets from Notion (when it has none in Taylis)."""

    icon: str | None = None
    cover: FilePlan | None = None


@dataclass
class SyncResult:
    items: list[dict[str, Any]]
    added: int = 0
    updated: int = 0
    skipped_edited: int = 0
    deleted_in_notion: int = 0
    failed: int = 0
    incomplete: bool = False
    deferred: int = 0
    workspace_name: str | None = None
    shared_count: int = 0
    shared_more: bool = False
    requests: int = 0
    # M220: [{kind, count, pages, examples: [{title, notion_id, page_id}]}], most first.
    dropped: list[dict[str, Any]] = field(default_factory=list)
    # M227: what the run did with Notion's comments (notion_comments.Tally); None when it read
    # none (nothing read, or no Read comments capability).
    comments: dict[str, int] | None = None


class Downloads(ExportFiles):
    """The files a run fetched, by key, in a temporary folder (as ExportFiles holds an export's:
    the import's writing reads them through the same calls)."""

    def __init__(self) -> None:
        super().__init__()
        self._folder = tempfile.TemporaryDirectory(prefix="notion-sync-")

    def path_for(self, key: str) -> Path:
        return Path(self._folder.name) / _sha(key, 32)

    def add(self, key: str, path: Path, size: int) -> None:
        self.entries[key] = _Entry(size, _opener(path))

    def close(self) -> None:
        super().close()
        self._folder.cleanup()


class _Hooks:
    """What a page's blocks need from the run: links to pages, people, the page's files."""

    def __init__(
        self, job: "NotionSync", files: dict[str, FilePlan | None], key: str | None = None
    ) -> None:
        self.job = job
        self.files = files
        self.key = key

    def page_link(self, notion_id: str, label: str) -> str | None:
        target = self.job.page_target(notion_id)
        if target is None:
            if self.key is not None and notion_id in self.job.found:
                # A page of this sync that is not in Taylis yet (left for the next run): this
                # page is read again then, so the link is made.
                self.job.unsettled.add(self.key)
            return None
        plan = self.job.by_nid.get(notion_id)
        title = plan.title if plan is not None else ""
        return f"[{label_text(label) or label_text(title) or '…'}](page:{target})"

    def person(self, user: dict[str, Any], plain: str) -> str:
        uid = self.job.person_id(user)
        if uid is not None:
            self.job.report.counts["mentions"] += 1
            return f"<@{uid}>"
        name = plain.strip() or self.job.person_name(user)
        return name if name.startswith("@") else f"@{name}"

    def file(self, block: Block) -> str | None:
        fp = self.files.get(block.id)
        if fp is None:
            return None
        caption = plain_text(block.value.get("caption"))
        return self.job._file_line(fp, Link(block.type == "image", caption, "", 0, 0))

    def inline_database(self, notion_id: str) -> bool:
        found = self.job.found.get(notion_id)
        return found is not None and found.kind == "database" and found.obj.get("is_inline") is True

    def linked_database(self, notion_id: str) -> tuple[str, str | None] | None:
        return self.job.linked_embed(notion_id)


class NotionSync(NotionImport):
    def __init__(
        self,
        db: AsyncSession,
        *,
        client: NotionClient,
        actor: User,
        blobs: BlobStore,
        settings: Settings,
        options: Options,
        clock: Callable[[], float] = time.monotonic,
        deadline: float | None = None,
        only: str | None = None,
    ) -> None:
        self.downloads = Downloads()
        tree = Tree(items={}, roots=[], by_path={}, files=self.downloads)
        super().__init__(
            db,
            tree,
            actor=actor,
            blobs=blobs,
            settings=settings,
            options=options,
            dry_run=False,
        )
        self.client = client
        self.clock = clock
        self.deadline = deadline
        self.only = only
        self.found: dict[str, Found] = {}
        self.versions: dict[str, str | None] = {}
        self.notion_people: dict[str, dict[str, Any]] = {}
        self.by_email: dict[str, str] = {}
        self.fresh: set[str] = set()
        self.deferred: set[str] = set()
        self.discovered = False
        self.items: list[dict[str, Any]] = []
        self.gone: list[str] = []
        self.adopted_refs: dict[str, uuid.UUID] = {}
        self.attachment_types: dict[uuid.UUID, str] = {}
        self.workspace_name: str | None = None
        self.shared_count = 0
        self.shared_more = False
        self.no_people = False
        self.cut = False  # the deadline stopped the reading (the rest: the next run)
        self.unsettled: set[str] = set()  # bodies linking to pages left for the next run
        self.unmatched: set[str] = set()
        self._blocks_of: dict[str, str | None] = {}
        self._csv_pool: dict[str, list[tuple[str, uuid.UUID]]] = {}
        self._csv_titles: dict[uuid.UUID, str] = {}
        # M220
        self.dropped = Dropped()
        self.looks: dict[str, Look] = {}
        self.custom_emoji: set[str] = set()
        self.views_unreadable = False
        self.comments_state: str | None = None  # unreadable (403) | failed: no more asking
        # M227: Notion lists a page's block comments by the page's id too (seen this run: the
        # blocks are not asked one by one); each page's body as rendered with its blocks' lines;
        # the versions of the comment refs; what was done with the comments.
        self.comments_by_page = False
        self.comments_read = False
        self._probe: tuple[str, list[dict[str, Any]]] | None = None
        self.rendered: dict[str, tuple[str, dict[str, tuple[int, int]]]] = {}
        self.comment_versions: dict[tuple[str, str], str | None] = {}
        self.comment_tally: nc.Tally | None = None
        self._reading: str | None = None  # the page whose blocks are being read
        self._rows_looked: set[uuid.UUID] = set()
        # M222: linked databases by their nid; the views to bring in, by database; what the
        # sync made before (a Notion view's nid → (database, Taylis view id); a linked
        # database's nid → (the database it shows, its page-only view's id or None)).
        self.linked: dict[str, Linked] = {}
        self.view_plans: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        self.view_refs: dict[str, tuple[uuid.UUID, str | None]] = {}
        self.linked_refs: dict[str, tuple[uuid.UUID, str | None]] = {}
        self._views_written: set[uuid.UUID] = set()
        # M229: each row's files cells (row key, column name) → attachment ids; the databases
        # whose earlier value columns became rollups / unique IDs (their views are checked).
        self.cell_files: dict[tuple[str, str], list[uuid.UUID]] = {}
        self.adopted_props: dict[str, set[str]] = {}

    # ---- what the run knows ---------------------------------------------------------------

    async def _load_refs(self) -> None:
        rows = await self.db.execute(
            select(
                ImportRef.kind, ImportRef.source_id, ImportRef.target_id, ImportRef.source_version
            ).where(ImportRef.source == SOURCE)
        )
        for kind, sid, tid, version in rows.all():
            self.refs[(kind, sid)] = tid
            if kind == "page":
                self.versions[sid] = version
            elif kind == "view":  # M222
                self.view_refs[sid] = (tid, version or None)
            elif kind == "linked":
                self.linked_refs[sid] = (tid, version or None)
            elif kind in (nc.THREAD, nc.COMMENT):  # M227
                self.comment_versions[(kind, sid)] = version
        file_targets = [tid for (kind, _), tid in self.refs.items() if kind == "file"]
        if file_targets:
            found = await self.db.execute(
                select(Attachment.id, Attachment.content_type).where(
                    Attachment.id.in_(file_targets)
                )
            )
            self.attachment_types = {aid: kind for aid, kind in found.all()}

    async def _load_people(self) -> None:
        """N9: Taylis' people by their email (active, not bots); everyone's name for the rows'
        search text."""
        rows = await self.db.execute(
            select(User.id, User.display_name, User.email, User.deactivated_at, User.role)
        )
        for uid, display, email, gone, role in rows.all():
            self.names[str(uid)] = display
            if gone is None and role != "bot" and email:
                self.by_email[str(email).casefold()] = str(uid)

    def person_id(self, user: dict[str, Any]) -> str | None:
        nid = compact_id(str(user.get("id", "")))
        person = user.get("person") if isinstance(user.get("person"), dict) else None
        if not person or not person.get("email"):
            known = self.notion_people.get(nid) or {}
            person = known.get("person") if isinstance(known.get("person"), dict) else None
        email = (person or {}).get("email")
        return self.by_email.get(email.casefold()) if isinstance(email, str) and email else None

    def person_name(self, user: dict[str, Any]) -> str:
        name = user.get("name")
        if not isinstance(name, str) or not name:
            known = self.notion_people.get(compact_id(str(user.get("id", "")))) or {}
            name = known.get("name") if isinstance(known.get("name"), str) else ""
        return str(name or "?")

    def page_target(self, nid: str) -> uuid.UUID | None:
        """The Taylis page a Notion page or database is (planned now, or synced before)."""
        plan = self.by_nid.get(nid)
        if plan is not None:
            return None if plan.state in ("gone", "skipped") else plan.target
        return self._ref("page", nid) or self.adopted_refs.get(nid)

    def is_fresh(self, nid: str) -> bool:
        return nid in self.fresh and nid not in self.deferred

    def _past_deadline(self) -> bool:
        return self.deadline is not None and self.clock() > self.deadline

    # ---- reading Notion --------------------------------------------------------------------

    async def _people_of_notion(self) -> None:
        try:
            users = await self.client.users()
        except NotionForbidden:
            # The integration may not read user information: mentions and people stay names.
            self.no_people = True
            return
        for user in users:
            if user.get("type") == "person":
                self.notion_people[compact_id(str(user.get("id", "")))] = user

    def _add(self, found: Found) -> None:
        self.found[found.nid] = found
        remembered = self.versions.get(found.nid)
        if self.only == found.nid:
            self.fresh.add(found.nid)
        elif remembered != stamp(found.edited):
            # M227: a page whose comments could not be read before is read again only by a run
            # that can read them (_probe_comments).
            unread = remembered == stamp(found.edited, comments=False)
            if not (unread and self.comments_state is not None):
                self.fresh.add(found.nid)

    async def discover(self) -> None:
        """Every page and database the integration can read, their rows, and where each goes."""
        me = await self.client.me()
        bot = me.get("bot")
        name = bot.get("workspace_name") if isinstance(bot, dict) else None
        self.workspace_name = name[:200] if isinstance(name, str) and name else None
        await self._people_of_notion()
        results = await self.client.search()
        pages: list[dict[str, Any]] = []
        databases: dict[str, dict[str, Any]] = {}
        for obj in results:
            if gone_reason(obj) is not None:
                continue
            parent = obj.get("parent") if isinstance(obj.get("parent"), dict) else {}
            assert isinstance(parent, dict)
            if obj.get("object") == "page":
                if parent.get("type") not in ("data_source_id", "database_id"):
                    pages.append(obj)  # rows come with their database's query
            elif obj.get("object") == "data_source":
                database_id = parent.get("database_id")
                if isinstance(database_id, str):
                    databases.setdefault(compact_id(database_id), obj)
        self.shared_count = len(pages) + len(databases)
        if pages:
            await self._probe_comments(compact_id(str(pages[0].get("id", ""))))
        for obj in pages:
            nid = compact_id(str(obj.get("id", "")))
            self._add(Found(nid, "page", obj, page_title(obj), str(obj.get("last_edited_time"))))
        for nid in sorted(databases):
            await self._add_database(nid, databases[nid])
        for found in list(self.found.values()):
            if found.kind != "row":
                parent = found.obj.get("parent")
                found.parent = await self._parent_of(parent if isinstance(parent, dict) else {})
        self.discovered = True

    async def _add_database(self, nid: str, source: dict[str, Any] | None) -> Found | None:
        try:
            database = await self.client.database(nid)
        except (NotionNotFound, NotionForbidden):
            return None
        if gone_reason(database) is not None:
            return None
        sources = [s for s in database.get("data_sources") or [] if isinstance(s, dict)]
        if not sources:
            return None
        first = compact_id(str(sources[0].get("id", "")))
        if source is None or compact_id(str(source.get("id", ""))) != first:
            source = await self.client.data_source(first)
        title = " ".join(plain_text(database.get("title")).split())[:200]
        title = title or " ".join(plain_text(source.get("title")).split())[:200]
        edited = max(
            str(database.get("last_edited_time") or ""), str(source.get("last_edited_time") or "")
        )
        found = Found(nid, "database", database, title, edited, source=source)
        if len(sources) > 1:
            self._fail(
                "database", title, nid, None, "more_data_sources", note=str(len(sources) - 1)
            )
        self._add(found)
        if self.only is None or self.only == nid:
            await self._read_views(found)
        rows = await self.client.query(first)
        for row in rows:
            if gone_reason(row) is not None:
                continue
            await self._complete_properties(row)
            rid = compact_id(str(row.get("id", "")))
            if self.only is None:
                await self._probe_comments(rid)
            found.rows.append(rid)
            self._add(
                Found(
                    rid,
                    "row",
                    row,
                    page_title(row),
                    str(row.get("last_edited_time")),
                    parent=nid,
                    database=nid,
                )
            )
        return found

    async def _read_views(self, found: Found) -> None:
        """M222: a database's views, every run (a view's change does not change the database's
        last_edited_time): the list by its data source (the linked views of it on other pages
        come too), then each view. An answer other than the list (an older API, a capability
        missing) is noted once and no more databases are asked; a view that cannot be read is
        left out."""
        if self.views_unreadable:
            return
        source = compact_id(str((found.source or {}).get("id", "")))
        try:
            refs = await (
                self.client.views(data_source_id=source) if source else self.client.views(found.nid)
            )
        except NotionUnauthorized:
            raise
        except NotionError as exc:
            log.info("notion sync: the views are not readable (%s %s)", exc.status, exc.code)
            self.views_unreadable = True
            self.dropped.note("views_unreadable")
            return
        views: list[dict[str, Any]] = []
        for ref in refs:
            try:
                view = await self.client.view(compact_id(str(ref.get("id", ""))))
            except NotionUnauthorized:
                raise
            except NotionError as exc:
                log.info("notion sync: a view is not readable (%s %s)", exc.status, exc.code)
                continue
            if isinstance(view.get("id"), str):
                views.append(view)
        found.views = views
        for view in views:
            parent = view.get("parent") if isinstance(view.get("parent"), dict) else {}
            assert isinstance(parent, dict)
            container = compact_id(str(parent.get("database_id") or ""))
            if not container or container == found.nid:
                continue
            # A linked view: its parent is the linked database a page holds (the block's id).
            linked = self.linked.get(container)
            if linked is not None:
                linked.extra += 1
                continue
            host = await self._parent_of({"type": "block_id", "block_id": container})
            self.linked[container] = Linked(found.nid, view, host)

    def linked_embed(self, notion_id: str) -> tuple[str, str | None] | None:
        """M222: what a `child_database` block that is a linked database becomes: (the Taylis
        database it shows, its page-only view's id; None: the database's link), or None (not a
        linked database the sync knows)."""
        linked = self.linked.get(notion_id)
        if linked is not None:
            target = self.page_target(linked.database)
            if target is None:
                return None
            placed = linked.host is not None and self.page_target(linked.host) is not None
            made = placed and nv.made_type(linked.view) is not None
            return str(target), nv.view_id(str(linked.view["id"])) if made else None
        ref = self.linked_refs.get(notion_id)
        if ref is not None:
            return str(ref[0]), ref[1]
        return None

    def _comments_failed(self, exc: NotionError) -> None:
        """No more comments this run: 403 (the integration has no Read comments capability, off
        by default: M220's note), or another answer (noted once)."""
        if isinstance(exc, NotionForbidden):
            self.comments_state = "unreadable"
            self.dropped.note("comments_unreadable")
        else:
            log.info("notion sync: comments not readable (%s %s)", exc.status, exc.code)
            self.comments_state = "failed"
            self.dropped.note("comments_failed")

    async def _probe_comments(self, nid: str) -> None:
        """M227: once a run, before it decides what to read: whether it can read comments (a
        page remembered with its comments unread is read again only then). The answer is kept
        for the first page read."""
        if self._probe is not None or self.comments_state is not None:
            return
        try:
            self._probe = (nid, await self.client.comments(nid))
        except NotionUnauthorized:
            raise
        except NotionNotFound:
            return  # asked again with the next one
        except NotionError as exc:
            self._comments_failed(exc)
            self._probe = (nid, [])

    async def _read_comments(self, found: Found) -> None:
        """M227: a page's (or a row's) open comments: what Notion lists for the page's id, then
        for each block that can hold one (notion_comments.commentable) — none once a page's own
        answer held a block's comment (Notion lists them all by the page). Stops at the run's
        deadline (the page is read again by the next run) and at an error (noted once)."""
        if self.comments_state is not None or found.blocks is None:
            return
        got: dict[str, dict[str, Any]] = {}
        complete = True
        targets = [found.nid, *nc.commentable(found.blocks)]
        for n, target in enumerate(targets):
            if n > 0 and self.comments_by_page:
                break
            if n > 0 and self._past_deadline():
                self.cut = True
                complete = False
                break
            if n == 0 and self._probe is not None and self._probe[0] == target:
                listed = self._probe[1]
            else:
                try:
                    listed = await self.client.comments(target)
                except NotionUnauthorized:
                    raise
                except NotionNotFound:
                    continue  # a block gone since it was read
                except NotionError as exc:
                    self._comments_failed(exc)
                    if n == 0:
                        return
                    complete = False
                    break
            for comment in listed:
                cid = compact_id(str(comment.get("id") or ""))
                if not cid:
                    continue
                got.setdefault(cid, comment)
                parent = comment.get("parent")
                if n == 0 and isinstance(parent, dict) and parent.get("type") == "block_id":
                    self.comments_by_page = True
        found.comments = list(got.values())
        found.comments_complete = complete
        self.comments_read = True

    async def _complete_properties(self, row: dict[str, Any]) -> None:
        """A relation or people value of more than 25 comes with `has_more`: the rest is read."""
        props = row.get("properties")
        if not isinstance(props, dict):
            return
        for value in props.values():
            if not isinstance(value, dict) or not value.get("has_more"):
                continue
            kind = value.get("type")
            if kind not in ("relation", "people"):
                continue
            items = await self.client.property_items(str(row.get("id")), str(value.get("id")))
            value[kind] = [i[kind] for i in items if isinstance(i, dict) and kind in i]
            value["has_more"] = False

    async def _parent_of(self, parent: dict[str, Any], hops: int = 0) -> str | None:
        """The nid of the page or database a parent object stands for (None: the top: the
        workspace, or a parent the integration cannot read)."""
        kind = parent.get("type")
        if kind == "page_id":
            nid = compact_id(str(parent.get("page_id", "")))
            return nid if nid in self.found else None
        if kind in ("database_id", "data_source_id"):
            nid = compact_id(str(parent.get("database_id", "")))
            return nid if nid in self.found else None
        if kind == "block_id" and hops < 20:
            block_id = compact_id(str(parent.get("block_id", "")))
            if block_id not in self._blocks_of:
                try:
                    block = await self.client.block(block_id)
                except (NotionNotFound, NotionForbidden):
                    self._blocks_of[block_id] = None
                else:
                    above = block.get("parent")
                    self._blocks_of[block_id] = await self._parent_of(
                        above if isinstance(above, dict) else {}, hops + 1
                    )
            return self._blocks_of[block_id]
        return None

    async def discover_one(self, nid: str, kind: str) -> None:
        """N14: only the page (or the row, with its database's schema) to overwrite."""
        await self._people_of_notion()
        try:
            obj = await (self.client.database(nid) if kind == "database" else self.client.page(nid))
        except (NotionNotFound, NotionForbidden) as exc:
            raise NotionPageGone("deleted_or_unshared") from exc
        reason = gone_reason(obj)
        if reason is not None:
            raise NotionPageGone(reason)
        if kind == "database":
            found = await self._add_database(nid, None)
            if found is None:
                raise NotionPageGone("deleted_or_unshared")
            for rid in found.rows:  # the rows stay as they are
                self.found.pop(rid, None)
            found.rows = []
            return
        parent = obj.get("parent") if isinstance(obj.get("parent"), dict) else {}
        assert isinstance(parent, dict)
        if parent.get("type") in ("data_source_id", "database_id"):
            dbid = compact_id(str(parent.get("database_id", "")))
            database = await self.client.database(dbid)
            sources = [s for s in database.get("data_sources") or [] if isinstance(s, dict)]
            source = await self.client.data_source(str(sources[0]["id"])) if sources else {}
            title = " ".join(plain_text(database.get("title")).split())[:200]
            self.found[dbid] = Found(
                dbid, "database", database, title, "", source=source, rows=[nid]
            )
            await self._complete_properties(obj)
            edited = str(obj.get("last_edited_time"))
            self._add(Found(nid, "row", obj, page_title(obj), edited, dbid, database=dbid))
            return
        self._add(Found(nid, "page", obj, page_title(obj), str(obj.get("last_edited_time"))))

    async def _block_tree(self, block_id: str, depth: int = 0) -> list[Block]:
        out: list[Block] = []
        for raw in await self.client.children(block_id):
            if raw.get("in_trash") or raw.get("archived") is True:
                continue
            block = Block(raw)
            if raw.get("has_children") and block.type not in ("child_page", "child_database"):
                if depth >= MAX_BLOCK_DEPTH:
                    self.report.unsupported["深すぎる入れ子（中身は読まない）"] += 1
                    self.dropped.add("deep_nesting", self._reading)
                elif block.type == "synced_block":
                    block.children = await self._synced(block, depth)
                else:
                    block.children = await self._block_tree(block.id, depth + 1)
            elif block.type == "synced_block":
                block.children = await self._synced(block, depth)
            out.append(block)
        return out

    async def _synced(self, block: Block, depth: int) -> list[Block]:
        """A synced block: the original's content (a copy, N7: the sync is not kept)."""
        source = block.value.get("synced_from")
        original = source.get("block_id") if isinstance(source, dict) else None
        for target in ([compact_id(original)] if isinstance(original, str) else []) + [block.id]:
            try:
                children = await self._block_tree(target, depth + 1)
            except (NotionNotFound, NotionForbidden):
                continue
            if children or target == block.id:
                return children
        self.report.unsupported["同期ブロック（元を読めない）"] += 1
        self.dropped.add("synced_block_unreadable", self._reading)
        return []

    @staticmethod
    def _sub_pages(blocks: list[Block], out: list[str]) -> list[str]:
        for block in blocks:
            if block.type in ("child_page", "child_database"):
                out.append(block.id)
            elif block.children:
                NotionSync._sub_pages(block.children, out)
        return out

    async def read_blocks(self) -> None:
        """The blocks of the fresh pages and rows that will be written (N6), until the deadline
        (N11): those left are read by the next run."""
        for plan in self.plans:
            found = self.found.get(plan.key)
            if found is None or found.kind == "database" or found.nid not in self.fresh:
                continue
            if plan.state not in ("new", "same"):
                continue
            if self._past_deadline():
                self.cut = True
                self.deferred.add(found.nid)
                continue
            self._reading = found.nid
            try:
                found.blocks = await self._block_tree(found.nid)
            except (NotionNotFound, NotionForbidden):
                self.deferred.add(found.nid)
                self._fail(found.kind, found.title, found.nid, plan, "not_readable")
                continue
            finally:
                self._reading = None
            found.child_order = self._sub_pages(found.blocks, [])
            await self._read_comments(found)  # M227 (N14 too: the page is read now)
        # What was not read: a new page waits for the next run (and what is under it); a page
        # synced before keeps what it has.
        for plan in self.plans:
            if plan.key in self.deferred and plan.state == "new":
                self._skip_new(plan)

    def _skip_new(self, plan: Plan) -> None:
        plan.state = "skipped"
        for child in plan.children:
            if child.state == "new":
                self.deferred.add(child.key)
                self._skip_new(child)

    # ---- planning --------------------------------------------------------------------------

    def _plan_tree(self) -> None:
        children: dict[str | None, list[Found]] = {}
        for found in self.found.values():
            if found.kind == "row":
                continue
            parent = found.parent
            moved = False
            while parent is not None and self.found[parent].kind == "row":
                # Rows hold no pages (WIKI.md §6.2): up to the row's database's place.
                parent = self.found[parent].parent
                parent = self.found[parent].parent if parent is not None else None
                moved = True
            if moved:
                self.report.warn(f"{found.title}: 行の下のページ・データベースは上のページの下へ")
            children.setdefault(parent, []).append(found)

        def visit(found: Found, parent: Plan | None) -> None:
            kind = "database" if found.kind == "database" else "page"
            plan = self._new_plan(
                key=found.nid,
                ref_kind="page",
                kind=kind,
                title=found.title,
                parent=parent,
                label=found.title or found.nid,
            )
            self.by_nid[found.nid] = plan
            if found.kind == "database":
                self._plan_db_rows(plan, found)
            for child in sorted(children.get(found.nid, []), key=lambda f: _title_key(f.title)):
                visit(child, plan)

        for root in sorted(children.get(None, []), key=lambda f: _title_key(f.title)):
            visit(root, None)

    def _header(self, found: Found) -> list[str]:
        props = (found.source or {}).get("properties")
        props = props if isinstance(props, dict) else {}
        title = next(
            (n for n, p in props.items() if isinstance(p, dict) and p.get("type") == "title"),
            "Name",
        )
        return [title, *(n for n in props if n != title)]

    def _plan_db_rows(self, plan: Plan, found: Found) -> None:
        header = self._header(found)
        dbp = DatabasePlan(plan, header, header)
        dbp.line = DatabaseLine(title=found.title)
        self.databases[plan.key] = dbp
        rows = found.rows
        if len(rows) > ds.MAX_ROWS:
            self._fail("database", found.title, found.nid, plan, "too_many_rows")
            rows = rows[: ds.MAX_ROWS]
        for rid in rows:
            row = self.found[rid]
            self._adopt_csv_row(found, row)
            rp = self._new_plan(
                key=rid,
                ref_kind="page",
                kind="row",
                title=row.title,
                parent=plan,
                database=dbp,
                label=f"{found.title} / {row.title or rid}",
            )
            dbp.rows.append(rp)
            self.by_nid[rid] = rp
        dbp.line.rows = len(dbp.rows)

    def _adopt_csv_row(self, database: Found, row: Found) -> None:
        """A row the zip import made from a CSV line without a page (kind `row`, no Notion id):
        the API's row of the same title in the same database is that row."""
        if ("page", row.nid) in self.refs:
            return
        prefix = f"{database.nid}:csv:"
        if database.nid not in self._csv_pool:
            self._csv_pool[database.nid] = [
                (sid, tid)
                for (kind, sid), tid in self.refs.items()
                if kind == "row" and sid.startswith(prefix)
            ]
        candidates = self._csv_pool[database.nid]
        for n, (_, target) in enumerate(candidates):
            if _title_key(self._csv_titles.get(target, "")) == _title_key(row.title):
                self.refs[("page", row.nid)] = target
                self.adopted_refs[row.nid] = target
                del candidates[n]
                return

    async def _load_csv_titles(self) -> None:
        targets = [tid for (kind, _), tid in self.refs.items() if kind == "row"]
        if not targets:
            return
        rows = await self.db.execute(
            select(WikiPage.id, WikiPage.title).where(WikiPage.id.in_(targets))
        )
        self._csv_titles = {pid: title for pid, title in rows.all()}

    def reorder(self) -> None:
        """Siblings in the order their parent's body has them (then by title), parents first,
        so new pages are added in that order."""
        ordered: list[Plan] = []

        def rank(parent: Plan | None, plan: Plan) -> tuple[int, str]:
            order = (
                self.found[parent.key].child_order if parent and parent.key in self.found else []
            )
            position = order.index(plan.key) if plan.key in order else len(order)
            return position, _title_key(plan.title)

        def visit(plan: Plan) -> None:
            ordered.append(plan)
            if plan.kind != "database":
                plan.children.sort(key=lambda c: rank(plan, c))
            for child in plan.children:
                visit(child)

        for root in sorted(
            (p for p in self.plans if p.parent is None), key=lambda p: rank(None, p)
        ):
            visit(root)
        self.plans = ordered

    def _plan_databases(self) -> None:
        for key, dbp in sorted(self.databases.items()):
            found = self.found[key]
            props = (found.source or {}).get("properties")
            props = props if isinstance(props, dict) else {}
            for name in dbp.header[1:]:
                schema = props.get(name)
                if not isinstance(schema, dict):
                    continue
                guess = self._guess(schema, found)
                if self.is_fresh(found.nid):
                    self._count_property(found.nid, schema, guess)
                if guess is None:
                    continue
                dbp.columns.append(SyncColumn(name, guess, notion=schema))
        self._pair_dual_relations()

    def _count_property(self, nid: str, schema: dict[str, Any], guess: Guess | None) -> None:
        """M220: a property that is only a value in Taylis (or not there at all), by its type and
        what was stored (``property:formula:number``); the functions formulas use; rollups'."""
        kind = str(schema.get("type"))[:30]
        stored = guess.type if guess is not None else "none"
        # M229: statuses, unique IDs, files and the rollups that became rollups are not dropped.
        if (
            kind == "formula"
            or (kind == "rollup" and stored != "rollup")
            or guess is None
            or (kind == "relation" and stored != "relation")
        ):
            self.dropped.add(f"property:{kind}:{stored}", nid)
        if kind == "formula":
            formula = schema.get("formula") if isinstance(schema.get("formula"), dict) else {}
            assert isinstance(formula, dict)
            for name in formula_functions(formula.get("expression")):
                self.dropped.add(f"formula_fn:{name}", nid)
        elif kind == "rollup" and stored != "rollup":
            rollup = schema.get("rollup") if isinstance(schema.get("rollup"), dict) else {}
            assert isinstance(rollup, dict)
            function = str(rollup.get("function") or "?")[:40]
            self.dropped.add(f"rollup_fn:{function}", nid)

    def _guess(self, schema: dict[str, Any], found: Found) -> Guess | None:
        kind = str(schema.get("type"))
        if kind in DIRECT_TYPES:
            guess = Guess(DIRECT_TYPES[kind], NOTES.get(kind, ""))
            if kind == "number":
                fmt = str((schema.get("number") or {}).get("format", "number"))
                guess.number_format = fmt if fmt in ("percent", "yen") else "number"
            return guess
        if kind == "relation":
            relation = schema.get("relation") if isinstance(schema.get("relation"), dict) else {}
            assert isinstance(relation, dict)
            target = compact_id(str(relation.get("database_id", "")))
            if target in self.databases:
                return Guess("relation", target=target)
            return Guess("text", "関係（同期していないデータベース）→ 題名の文字")
        if kind == "rollup":
            rolled = self._rollup_guess(schema, found)
            if rolled is not None:
                return rolled
        if kind in ("formula", "rollup"):
            for rid in found.rows:
                value = (self.found[rid].obj.get("properties") or {}).get(schema.get("name")) or {}
                inner = value.get(kind) if isinstance(value, dict) else None
                if not isinstance(inner, dict) or inner.get(inner.get("type")) in (None, [], ""):
                    continue
                result = inner.get("type")
                mapped = {
                    "string": "text",
                    "number": "number",
                    "boolean": "checkbox",
                    "date": "date",
                    "array": "text",
                }.get(str(result))
                if mapped is not None:
                    return Guess(
                        mapped, f"{'数式' if kind == 'formula' else 'ロールアップ'}（値だけ）"
                    )
            return Guess("text", f"{'数式' if kind == 'formula' else 'ロールアップ'}（値だけ）")
        return None  # buttons, verification, places …

    # ---- M229 (WIKI.md §34.3-10): rollups, unique IDs, files, statuses ---------------------

    def _rollup_guess(self, schema: dict[str, Any], found: Found) -> Guess | None:
        """A rollup over a relation that is synced as a relation, reading a property the Docs
        can roll up (not a formula, a rollup, a relation or files) with a function they have:
        a rollup (its settings are found when every schema is planned, `_plan_rollups`).
        Anything else: None (its values, as before)."""
        rollup = schema.get("rollup") if isinstance(schema.get("rollup"), dict) else {}
        assert isinstance(rollup, dict)
        fn = ROLLUP_FNS.get(str(rollup.get("function")))
        props = (found.source or {}).get("properties")
        relation = (props or {}).get(str(rollup.get("relation_property_name")))
        if fn is None or not isinstance(relation, dict) or relation.get("type") != "relation":
            return None
        cfg = relation.get("relation") if isinstance(relation.get("relation"), dict) else {}
        assert isinstance(cfg, dict)
        target = self.found.get(compact_id(str(cfg.get("database_id", ""))))
        if target is None or target.nid not in self.databases:
            return None
        target_props = (target.source or {}).get("properties")
        read = (target_props or {}).get(str(rollup.get("rollup_property_name")))
        if not isinstance(read, dict):
            return None
        kind = str(read.get("type"))
        mapped = "title" if kind == "title" else DIRECT_TYPES.get(kind)
        if mapped is None or not ds.rollup_fits({"id": "x", "type": mapped}, fn):
            return None
        return Guess(
            "rollup",
            f"ロールアップ（{rollup.get('relation_property_name')} の "
            f"{rollup.get('rollup_property_name')}）",
        )

    def _schema(self, dbp: DatabasePlan) -> None:
        """M229: before the import's rules, a column an earlier sync made as values (a unique ID
        as text, a rollup as its values' type) becomes the new type when Taylis left its type as
        it was; after them, a unique ID's prefix and a status's groups."""
        self._adopt_value_columns(dbp)
        super()._schema(dbp)
        for column in dbp.columns:
            if column.prop is None or not isinstance(column, SyncColumn):
                continue
            if column.prop.get("type") == "unique_id":  # (a pending pair has no type yet)
                inner = column.notion.get("unique_id")
                prefix = str((inner if isinstance(inner, dict) else {}).get("prefix") or "")
                cfg = column.prop.get("unique_id") or {}
                if cfg.get("prefix") != prefix[:10] or "next" not in cfg:
                    column.prop["unique_id"] = {"prefix": prefix[:10], "next": cfg.get("next", 1)}
                    dbp.schema_changed = True

    def _adopt_value_columns(self, dbp: DatabasePlan) -> None:
        existing = self._existing_schema.get(dbp.plan.target)
        if not existing or dbp.plan.state not in ("same", "edited"):
            return
        # A copy: the loaded schema is the database record's own (written only as planned).
        existing = self._existing_schema[dbp.plan.target] = json.loads(json.dumps(existing))
        props = existing.get("properties", [])
        for column in dbp.columns:
            new = column.guess.type
            old = {
                "unique_id": ("text", "number"),
                "rollup": ("text", "number", "checkbox", "date"),
            }.get(new)
            if old is None or any(
                p.get("name") == column.name[:100] and p["type"] == new for p in props
            ):
                continue
            found = next(
                (p for p in props if p.get("name") == column.name[:100] and p["type"] in old),
                None,
            )
            if found is None:
                continue
            for key in ("options", "number_format", "relation", "status"):
                found.pop(key, None)
            found["type"] = new
            self.adopted_props.setdefault(dbp.plan.key, set()).add(found["id"])

    def _plan_rollups(self) -> None:
        """M229: each rollup column's settings, now that every schema is planned: its relation
        (a column of its database) and the property it reads (a column of the related one)."""
        by_target = {d.plan.target: d for d in self.databases.values()}
        for dbp in self.databases.values():
            by_name = {c.name: c for c in dbp.columns if c.prop is not None}
            for column in dbp.columns:
                if column.prop is None or column.prop.get("type") != "rollup":
                    continue
                assert isinstance(column, SyncColumn)
                rollup = column.notion.get("rollup") or {}
                relation = by_name.get(str(rollup.get("relation_property_name")))
                relation_prop = relation.prop if relation is not None else None
                if relation_prop is None or relation_prop.get("type") != "relation":
                    continue
                target_db = (relation_prop.get("relation") or {}).get("database_id")
                target = by_target.get(uuid.UUID(str(target_db))) if target_db else None
                if target is None:
                    continue
                name = str(rollup.get("rollup_property_name"))
                read = next(
                    (c.prop for c in target.columns if c.prop is not None and c.name == name),
                    None,
                )
                if read is None and name == target.header[0]:
                    read = {"id": ds.TITLE_ID, "type": "title"}
                fn = ROLLUP_FNS.get(str(rollup.get("function")), "count_all")
                if read is None or not ds.rollup_fits(read, fn):
                    continue
                cfg = {
                    "relation_prop_id": relation_prop["id"],
                    "target_prop_id": read["id"],
                    "fn": fn,
                }
                if column.prop.get("rollup") != cfg:
                    column.prop["rollup"] = cfg
                    dbp.schema_changed = True

    def _plan_unique_ids(self) -> None:
        """M229: a unique ID keeps Notion's numbers; the next a Taylis row takes is past the
        highest (never back: rows made in Taylis since keep theirs, `_write_database`)."""
        for dbp in self.databases.values():
            for column in dbp.columns:
                prop = column.prop
                if prop is None or prop.get("type") != "unique_id":
                    continue
                numbers = [r.props.get(prop["id"]) for r in dbp.rows]
                top = max((n for n in numbers if isinstance(n, int)), default=0)
                cfg = prop.setdefault("unique_id", {"prefix": "", "next": 1})
                if top + 1 > int(cfg.get("next") or 1):
                    cfg["next"] = top + 1
                    dbp.schema_changed = True
            # A unique ID added in Taylis (not Notion's): the rows the run makes take the next
            # numbers, as a row made in Taylis does.
            synced = {id(c.prop) for c in dbp.columns if c.prop is not None}
            for prop in dbp.schema.get("properties", []):
                if prop.get("type") != "unique_id" or id(prop) in synced:
                    continue
                cfg = prop.setdefault("unique_id", {"prefix": "", "next": 1})
                for row in dbp.rows:
                    if row.state == "new" and prop["id"] not in row.props:
                        number = int(cfg.get("next") or 1)
                        row.props = {**row.props, prop["id"]: number}
                        cfg["next"] = number + 1
                        dbp.schema_changed = True

    async def _plan_cell_files(self) -> None:
        """M229: each row's files cells: Notion's own files, fetched as the row's attachments (a
        file fetched before is used again, without reading it; the key is the one the links at the
        end of the body had, so those files are the cell's now)."""
        for dbp in self.databases.values():
            columns = [c for c in dbp.columns if c.guess.type == "files"]
            if not columns:
                continue
            for plan in dbp.rows:
                found = self.found.get(plan.key)
                if found is None or plan.state not in ("new", "same"):
                    continue
                props = found.obj.get("properties")
                for column in columns:
                    value = (props or {}).get(column.name) if isinstance(props, dict) else None
                    if not isinstance(value, dict) or value.get("type") != "files":
                        continue
                    ids: list[uuid.UUID] = []
                    for entry in value.get("files") or []:
                        if not isinstance(entry, dict) or entry.get("type") == "external":
                            continue
                        url = str((entry.get("file") or {}).get("url", ""))
                        if not url:
                            continue
                        name = attachments.sanitize_filename(str(entry.get("name") or "file"))
                        where = f"{value.get('id')}:{urlsplit(url).path}"
                        fp = await self._fetch(
                            plan, f"{plan.key}:p:{_sha(where, 24)}", url, name, False
                        )
                        if fp is not None and fp.target not in ids:
                            ids.append(fp.target)
                    if ids:
                        self.cell_files[(plan.key, column.name)] = ids[:MAX_CELL_FILES]

    async def _write_database(self, plan: Plan) -> None:
        """The database as the zip import writes it.

        Before that (M229): a unique ID's next number never goes back (rows made in Taylis
        during the run keep theirs), and the views of a database whose value columns became
        rollups / unique IDs lose the filters, sorts and calculations those no longer take.
        After it (M222): its views from Notion, merged under its lock into what it has now
        (notion_views.merge), and what the sync made remembered (import_refs `view`,
        `linked`)."""
        dbp = self.databases[plan.key]
        record = await self.db.get(WikiDatabase, plan.target, with_for_update=True)
        if record is not None and dbp.schema_changed:
            stored = ds.props_by_id(record.schema_doc)
            for prop in dbp.schema.get("properties", []):
                before = stored.get(prop["id"]) or {}
                if prop["type"] == "unique_id" and before.get("type") == "unique_id":
                    cfg = prop.setdefault("unique_id", {"prefix": "", "next": 1})
                    cfg["next"] = max(
                        int(cfg.get("next") or 1),
                        int((before.get("unique_id") or {}).get("next") or 1),
                    )
        adopted = self.adopted_props.get(plan.key)
        if record is not None and adopted:
            props = ds.props_by_id(dbp.schema)
            views = json.loads(json.dumps(record.views))
            for view in views:
                ds.prune_conditions(view.get("filter"), lambda c: c["prop_id"] in adopted)
                view["sort"] = [
                    s for s in view.get("sort") or [] if s.get("prop_id") not in adopted
                ]
                view["calcs"] = {
                    k: v
                    for k, v in (view.get("calcs") or {}).items()
                    if k not in adopted or (k in props and v in ds.calcs_of(props[k]))
                }
                if (view.get("group_by") or {}).get("prop_id") in adopted:
                    view["group_by"] = None
            record.views = views
            dbp.schema_changed = True
        await super()._write_database(plan)
        incoming = self.view_plans.get(plan.key)
        if incoming is None:
            return
        record = await self.db.get(
            WikiDatabase, plan.target, with_for_update=True, populate_existing=True
        )
        if record is None:
            return
        made = {vid for target, vid in self.view_refs.values() if target == plan.target and vid}
        merged = nv.merge(
            record.views,
            [doc for _, doc in incoming],
            deleted=made - {v["id"] for v in record.views},
            force=self.only == plan.key,
            now=utcnow().isoformat(),
        )
        for _ in merged.edited:
            self.dropped.add("views_edited", plan.key)
        if merged.too_many:
            self.dropped.add("views:too_many", plan.key, merged.too_many)
        if merged.changed:
            record.views = merged.views
            if plan.state != "new":
                record.schema_version += 1
                self._views_written.add(plan.target)
            self.report.counts["views written"] += 1
            await self.db.flush()
        present = {v["id"] for v in record.views}
        remember: list[tuple[str, str, str]] = []
        for nid, doc in incoming:
            if doc["id"] in present and self.view_refs.get(nid) != (plan.target, doc["id"]):
                self.view_refs[nid] = (plan.target, doc["id"])
                remember.append(("view", nid, doc["id"]))
        for container, linked in sorted(self.linked.items()):
            if linked.database != plan.key or linked.host is None:
                continue  # a page this run did not place (N14 reads no pages) keeps its ref
            found = self.linked_embed(container)
            vid = found[1] if found is not None and found[1] in present else None
            if self.linked_refs.get(container) != (plan.target, vid):
                self.linked_refs[container] = (plan.target, vid)
                remember.append(("linked", container, vid or ""))
        for kind, sid, version in remember:
            await self.db.execute(
                pg_insert(ImportRef)
                .values(
                    source=SOURCE,
                    kind=kind,
                    source_id=sid,
                    target_id=plan.target,
                    source_version=version,
                )
                .on_conflict_do_update(
                    index_elements=[ImportRef.source, ImportRef.kind, ImportRef.source_id],
                    set_={"target_id": plan.target, "source_version": version},
                )
            )

    def _pair_dual_relations(self) -> None:
        """Notion's two-way relation (dual_property) is the Docs' two-way relation: the side
        met first (databases by id) is the primary, the other its reverse (WIKI.md §5.7)."""
        columns = [
            (dbp, c)
            for _, dbp in sorted(self.databases.items())
            for c in dbp.columns
            if c.guess.type == "relation" and isinstance(c, SyncColumn)
        ]
        paired: set[int] = set()
        for dbp, column in columns:
            assert isinstance(column, SyncColumn)
            relation = column.notion.get("relation") or {}
            if id(column) in paired or relation.get("type") != "dual_property":
                continue
            synced = (relation.get("dual_property") or {}).get("synced_property_id")
            target_dbp = self.databases.get(column.guess.target or "")
            if target_dbp is None:
                continue
            for other in target_dbp.columns:
                if (
                    other is column
                    or id(other) in paired
                    or not isinstance(other, SyncColumn)
                    or other.guess.type != "relation"
                    or other.notion.get("id") != synced
                    or other.guess.target != dbp.plan.key
                ):
                    continue
                column.guess.note = f"双方向（{target_dbp.plan.title} / {other.name}）"
                other.guess.note = f"双方向の逆側（{dbp.plan.title} / {column.name}）"
                other.guess.target = f"pair:{id(column)}"
                paired |= {id(column), id(other)}
                break

    def _options(self, dbp: DatabasePlan, column: Column) -> None:
        assert column.prop is not None
        options: list[dict[str, Any]] = column.prop.setdefault("options", [])
        names = {o["name"] for o in options}
        schema = column.notion if isinstance(column, SyncColumn) else {}
        kind = str(schema.get("type"))
        listed = (schema.get(kind) or {}).get("options") or []
        for option in listed:
            if not isinstance(option, dict):
                continue
            name = str(option.get("name", "")).strip()[:100]
            if not name or name in names:
                continue
            if len(options) >= ds.MAX_OPTIONS:
                break
            options.append(
                {
                    "id": ds.new_id(o["id"] for o in options),
                    "name": name,
                    "color": NOTION_COLORS.get(str(option.get("color")), "gray"),
                }
            )
            names.add(name)
            dbp.schema_changed = True
        if kind == "status":
            self._status_groups(dbp, column, schema.get("status") or {})

    def _status_groups(self, dbp: DatabasePlan, column: Column, status: dict[str, Any]) -> None:
        """M229: a status's options in Notion's groups (by the group's name, else its place:
        To-do, In progress, Complete); an option in no group goes to 未着手."""
        assert column.prop is not None
        names = {
            str(o.get("id")): str(o.get("name", "")).strip()[:100]
            for o in status.get("options") or []
            if isinstance(o, dict)
        }
        group_of: dict[str, str] = {}
        groups = [g for g in status.get("groups") or [] if isinstance(g, dict)]
        for index, group in enumerate(groups):
            key = STATUS_GROUP_NAMES.get(str(group.get("name", "")).strip().casefold())
            if key is None:
                key = ds.STATUS_GROUPS[min(index, 2)]
            for option_id in group.get("option_ids") or []:
                if str(option_id) in names:
                    group_of.setdefault(names[str(option_id)], key)
        before = json.dumps(column.prop.get("options"), sort_keys=True), column.prop.get("status")
        options = [
            {**o, "group": group_of.get(o["name"], o.get("group") or "todo")}
            for o in column.prop.get("options", [])
        ]
        column.prop["options"] = ds.status_options(options)
        column.prop["status"] = True
        if (json.dumps(column.prop["options"], sort_keys=True), True) != before:
            dbp.schema_changed = True

    # ---- views (M222) ----------------------------------------------------------------------

    def _views(self, dbp: DatabasePlan) -> None:
        """The views a database gets from Notion this run (merged into what it has when it is
        written: `_write_database`): its own, and the page-only views of the linked views of it
        that synced pages hold. What they cannot keep is counted when the database or one of its
        views changed in Notion (the first run: all)."""
        super()._views(dbp)
        found = self.found.get(dbp.plan.key)
        if found is None or found.views is None:
            return
        resolver = _ViewResolver(self, dbp, found)
        known = {
            v["id"]: v.get("source_hash")
            for v in self._existing_views.get(dbp.plan.target, [])
            if isinstance(v, dict) and "id" in v
        }
        incoming: list[tuple[str, dict[str, Any]]] = []
        drops: list[tuple[str, str]] = []
        changed = self.is_fresh(found.nid) or not known
        for view in found.views:
            parent = view.get("parent") if isinstance(view.get("parent"), dict) else {}
            container = compact_id(str((parent or {}).get("database_id") or ""))
            if container and container != found.nid:
                continue  # a linked view: below
            mapped = nv.map_view(view, resolver)
            drops.extend((kind, found.nid) for kind in mapped.dropped)
            if mapped.doc is None:
                continue
            doc = ds.view_doc(nv.view_id(str(view["id"])), mapped.doc)
            changed = changed or known.get(doc["id"]) != ds.view_hash(doc)
            incoming.append((compact_id(str(view["id"])), doc))
        for _, linked in sorted(self.linked.items()):
            if linked.database != found.nid:
                continue
            place = linked.host or found.nid
            if linked.extra:
                drops.append(("view_linked:extra", place))
            host = self.page_target(linked.host) if linked.host is not None else None
            if host is None:
                drops.append(("view_linked:unplaced", found.nid))
                continue
            mapped = nv.map_view(linked.view, resolver)
            drops.extend((kind, place) for kind in mapped.dropped)
            if mapped.doc is None:
                continue
            doc = ds.view_doc(
                nv.view_id(str(linked.view["id"])), {**mapped.doc, "host_page_id": str(host)}
            )
            changed = changed or known.get(doc["id"]) != ds.view_hash(doc)
            incoming.append((compact_id(str(linked.view["id"])), doc))
        if changed:
            for kind, key in drops:
                self.dropped.add(kind, key)
        self.view_plans[dbp.plan.key] = incoming

    # ---- values ----------------------------------------------------------------------------

    def _date(self, value: Any, *, local: bool = False) -> dict[str, Any] | None:
        if isinstance(value, str):
            value = {"start": value}
        if not isinstance(value, dict) or not isinstance(value.get("start"), str):
            return None
        start, end = value["start"], value.get("end")
        end = end if isinstance(end, str) and end else None
        zone: Any = self.zone
        if isinstance(value.get("time_zone"), str):
            try:
                zone = ZoneInfo(value["time_zone"])
            except (ZoneInfoNotFoundError, ValueError):
                pass
        if "T" not in start and (end is None or "T" not in end):
            return {"start": start[:10], "end": end[:10] if end else None, "time": False}

        def moment(raw: str) -> str:
            if "T" in raw:
                at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            else:
                at = datetime.combine(date.fromisoformat(raw[:10]), dtime(0, 0))
            if at.tzinfo is None:
                at = at.replace(tzinfo=zone)
            if local:
                at = at.astimezone(self.zone)
            return at.isoformat()

        try:
            return {"start": moment(start), "end": moment(end) if end else None, "time": True}
        except ValueError:
            return None

    def _people_value(self, users: Any, label: str) -> list[str] | None:
        if isinstance(users, dict):
            users = [users]
        if not isinstance(users, list):
            return None
        ids: list[str] = []
        for user in users:
            if not isinstance(user, dict):
                continue
            uid = self.person_id(user)
            if uid is None:
                self.report.counts["people not matched by email (left out)"] += 1
                name = self.person_name(user)
                if name not in self.unmatched:
                    self.unmatched.add(name)
                    self.report.warn(f"{label}: 「{name}」はメールで Taylis の人に対応しない")
            elif uid not in ids:
                ids.append(uid)
        return ids or None

    def _value_text(self, value: dict[str, Any]) -> str:
        """A formula's or a rollup's value, or a relation to rows not synced, as text."""
        kind = value.get("type")
        inner = value.get(kind) if isinstance(kind, str) else None
        if kind in ("title", "rich_text"):
            return plain_text(inner)
        if kind == "relation":
            titles = [
                self.found[compact_id(str(r.get("id")))].title
                for r in inner or []
                if isinstance(r, dict) and compact_id(str(r.get("id"))) in self.found
            ]
            return ", ".join(t for t in titles if t)
        if kind in ("formula", "rollup") and isinstance(inner, dict):
            result = inner.get("type")
            item = inner.get(result) if isinstance(result, str) else None
            if result == "array" and isinstance(item, list):
                return ", ".join(
                    t for t in (self._value_text(i) for i in item if isinstance(i, dict)) if t
                )
            if result == "date":
                found = self._date(item)
                return found["start"] if found else ""
            if isinstance(item, bool):
                return "✓" if item else ""
            return "" if item is None else str(item)
        if kind in ("number", "url", "email", "phone_number"):
            return "" if inner is None else str(inner)
        if kind in ("select", "status") and isinstance(inner, dict):
            return str(inner.get("name", ""))
        if kind == "multi_select" and isinstance(inner, list):
            return ", ".join(str(o.get("name", "")) for o in inner if isinstance(o, dict))
        if kind == "date":
            found = self._date(inner)
            return found["start"] if found else ""
        if kind == "checkbox":
            return "✓" if inner else ""
        return ""

    def _raw_value(
        self, prop: dict[str, Any], schema: dict[str, Any], value: dict[str, Any], label: str
    ) -> Any:
        kind = prop["type"]
        notion_kind = value.get("type")
        inner = value.get(notion_kind) if isinstance(notion_kind, str) else None
        if notion_kind in ("formula", "rollup") and isinstance(inner, dict):
            result = inner.get("type")
            inner = inner.get(result) if isinstance(result, str) else None
            notion_kind = {"string": "rich_text", "boolean": "checkbox"}.get(
                str(result), str(result)
            )
            if notion_kind == "array" or kind == "text":
                return self._value_text(value) or None
        if kind == "text":
            if notion_kind in ("rich_text", "title"):
                return inline_text(inner, _Hooks(self, {})) or None
            if notion_kind == "unique_id" and isinstance(inner, dict):
                number = inner.get("number")
                if number is None:
                    return None
                prefix = inner.get("prefix")
                return f"{prefix}-{number}" if prefix else str(number)
            return self._value_text(value) or None
        if kind == "unique_id":  # M229: Notion's number
            number = inner.get("number") if isinstance(inner, dict) else None
            return number if isinstance(number, int) and not isinstance(number, bool) else None
        if kind == "number":
            return inner if isinstance(inner, int | float) and not isinstance(inner, bool) else None
        if kind == "checkbox":
            return True if inner is True else None
        if kind == "url":
            return inner if isinstance(inner, str) and ds.is_url(inner) else None
        if kind == "date":
            if notion_kind in ("created_time", "last_edited_time"):
                return self._date(inner, local=True)
            return self._date(inner)
        if kind == "person":
            return self._people_value(inner, label)
        if kind == "select":
            name = str(inner.get("name", ""))[:100] if isinstance(inner, dict) else ""
            return next((o["id"] for o in prop.get("options", []) if o["name"] == name), None)
        if kind == "multi_select":
            names = [str(o.get("name", ""))[:100] for o in inner or [] if isinstance(o, dict)]
            return [
                o["id"] for n in names for o in prop.get("options", []) if o["name"] == n
            ] or None
        return None

    def _values(self, dbp: DatabasePlan, row: Plan) -> dict[str, Any]:
        found = self.found.get(row.key)
        if found is None:
            return dict(row.current[2] or {}) if row.current else {}
        props = found.obj.get("properties")
        props = props if isinstance(props, dict) else {}
        out: dict[str, Any] = {}
        for column in dbp.columns:
            prop = column.prop
            if prop is None or prop.get("type") == "relation" or not isinstance(column, SyncColumn):
                continue
            if prop["type"] == "files":  # M229: fetched by _plan_cell_files
                ids = self.cell_files.get((row.key, column.name))
                if ids:
                    out[prop["id"]] = [str(i) for i in ids]
                continue
            value = props.get(column.name)
            if not isinstance(value, dict):
                continue
            raw = self._raw_value(prop, column.notion, value, row.label)
            if raw is None:
                continue
            if prop["type"] == "text" and isinstance(raw, str) and len(raw) > ds.MAX_TEXT:
                self.report.warn(
                    f"{row.label}: 「{column.name}」が {ds.MAX_TEXT} 字を超える（切った）"
                )
                raw = raw[: ds.MAX_TEXT]
            try:
                normalized = ds.normalize_value(prop, raw, known_users=None)
            except ds.InvalidValue:
                self.report.counts["cells not fitting their type (left empty)"] += 1
                continue
            if normalized is not None:
                out[prop["id"]] = normalized
        return out

    def _relation_targets(self, column: Column, row: Plan) -> list[str] | None:
        found = self.found.get(row.key)
        if found is None or not isinstance(column, SyncColumn):
            return None
        value = (found.obj.get("properties") or {}).get(column.name)
        if not isinstance(value, dict) or value.get("type") != "relation":
            return None
        return [
            compact_id(str(r["id"]))
            for r in value.get("relation") or []
            if isinstance(r, dict) and r.get("id")
        ]

    def _live_row(self, nid: str) -> uuid.UUID | None:
        target = super()._live_row(nid)
        if target is None and self.only is not None and nid not in self.by_nid:
            return self._ref("page", nid)  # N14: the other rows are not planned
        return target

    # ---- bodies and files ------------------------------------------------------------------

    def _fail(
        self,
        kind: str,
        title: str,
        nid: str | None,
        plan: Plan | None,
        reason: str,
        *,
        note: str | None = None,
    ) -> None:
        self.items.append(
            {
                "kind": kind,
                "title": title,
                "notion_id": nid,
                "page_id": str(plan.target) if plan is not None and plan.state != "new" else None,
                "result": "failed",
                "reason": f"{reason}:{note}" if note else reason,
            }
        )
        if kind == "file":
            self.dropped.add(f"file:{reason}", plan.key if plan is not None else None)

    async def _fetch(
        self, plan: Plan, key: str, url: str, name: str, image: bool
    ) -> FilePlan | None:
        """One file of a page: referenced again, used again (same content already on the page),
        or fetched now. None when it cannot be (reported)."""
        existing = self._ref("file", key)
        if existing is not None:
            fp = SyncFile(key, name, None, None, existing, image, True)
            fp.content_type = self.attachment_types.get(existing, "application/octet-stream")
            plan.files.append(fp)
            return fp
        if len(plan.files) >= attachments.MAX_ATTACHMENTS_PER_PAGE:
            self._fail("file", name, None, plan, "too_many_files")
            return None
        dest = self.downloads.path_for(key)
        try:
            size = await self.client.download(url, dest, self.settings.attachment_max_bytes)
        except FileTooLarge:
            dest.unlink(missing_ok=True)
            self._fail("file", name, None, plan, "too_large")
            return None
        except FileNotFetched as exc:
            dest.unlink(missing_ok=True)
            self._fail("file", name, None, plan, "fetch_failed", note=exc.reason)
            return None
        if size == 0:
            dest.unlink(missing_ok=True)
            self._fail("file", name, None, plan, "empty")
            return None
        with dest.open("rb") as fh:
            head = fh.read(attachments.SNIFF_BYTES)
        content_type = sniff.content_type(head)
        if plan.state != "new":
            digest = await run_in_threadpool(_sha256, dest)
            same = await self.db.scalar(
                select(Attachment.id).where(
                    Attachment.page_id == plan.target,
                    Attachment.sha256 == digest,
                    Attachment.size_bytes == size,
                    Attachment.status == "attached",
                )
            )
            if same is not None:
                dest.unlink(missing_ok=True)
                fp = SyncFile(key, name, None, None, same, image, True, content_type, adopt=True)
                plan.files.append(fp)
                return fp
        self.downloads.add(key, dest, size)
        fp = SyncFile(key, name, key, None, uuid7(), image, False, content_type)
        plan.files.append(fp)
        return fp

    async def _page_files(self, plan: Plan, blocks: list[Block]) -> dict[str, FilePlan | None]:
        out: dict[str, FilePlan | None] = {}
        for block in _walk(blocks):
            if block.type not in FILE_TYPES or block.value.get("type") != "file":
                continue
            url = str((block.value.get("file") or {}).get("url", ""))
            if not url:
                continue
            name = attachments.sanitize_filename(
                str(block.value.get("name") or "") or file_name(url, f"{block.type}")
            )
            # The block and the stored file in Notion (its link's path, without the signature):
            # import_refs.source_id holds 64 characters.
            key = f"{plan.key}:f:{_sha(f'{block.id}:{urlsplit(url).path}', 24)}"
            out[block.id] = await self._fetch(plan, key, url, name, block.type == "image")
        return out

    async def _row_files(self, plan: Plan, found: Found) -> list[str]:
        """A row's `files` properties: links at the end of its body (as the zip import does).
        M229: Notion's own files of a files column are the row's files cell (_plan_cell_files);
        only an outside link stays here (a files cell holds attachments)."""
        lines: list[str] = []
        props = found.obj.get("properties")
        columns = plan.database.columns if plan.database is not None else []
        cells = {c.name for c in columns if c.guess.type == "files"}
        for prop_name, value in props.items() if isinstance(props, dict) else []:
            if not isinstance(value, dict) or value.get("type") != "files":
                continue
            for entry in value.get("files") or []:
                if not isinstance(entry, dict):
                    continue
                name = attachments.sanitize_filename(str(entry.get("name") or "file"))
                if entry.get("type") == "external":
                    url = str((entry.get("external") or {}).get("url", ""))
                    if url.startswith(("http://", "https://")):
                        lines.append(f"[{label_text(name) or url}]({url})")
                    continue
                if prop_name in cells:
                    continue
                url = str((entry.get("file") or {}).get("url", ""))
                if not url:
                    continue
                where = f"{value.get('id')}:{urlsplit(url).path}"
                key = f"{plan.key}:p:{_sha(where, 24)}"
                fp = await self._fetch(plan, key, url, name, False)
                if fp is not None:
                    lines.append(f"[{label_text(fp.name)}](attachment:{fp.target})")
        return lines

    async def convert(self) -> None:
        """Each page's body: its blocks as Markdown (read this run), or what it has (unchanged in
        Notion: N6)."""
        for plan in self.plans:
            if plan.state not in ("new", "same"):
                continue
            found = self.found.get(plan.key)
            if found is None:
                continue
            if found.kind == "database":
                if self.is_fresh(found.nid):
                    description = (found.source or {}).get("description") or found.obj.get(
                        "description"
                    )
                    body = inline_text(description, _Hooks(self, {})).strip()
                    plan.body = body + "\n" if body else ""
                elif plan.current is not None:
                    plan.body = plan.current[1]
                continue
            if not self.is_fresh(found.nid) or found.blocks is None:
                if plan.current is not None:
                    plan.body = plan.current[1]
                continue
            files = await self._page_files(plan, found.blocks)
            rendered = render(found.blocks, _Hooks(self, files, plan.key), self.zone)
            self.report.unsupported.update(rendered.unsupported)
            for kind, n in rendered.dropped.items():
                self.dropped.add(kind, plan.key, n)
            self.report.unresolved_links.extend(f"{plan.label} → {u}" for u in rendered.unresolved)
            body = rendered.body
            if found.comments:
                # M227: where each block's comments go (moved to the head when they are written).
                self.rendered[plan.key] = (body, rendered.lines)
            if found.kind == "row":
                lines = await self._row_files(plan, found)
                if lines:
                    body = (body.rstrip("\n") + "\n\n" if body else "") + "\n".join(lines) + "\n"
            plan.body = body
        await self._plan_looks()
        await self.db.commit()  # nothing written: no transaction stays open while Notion is read

    # ---- icons and covers (M220) -----------------------------------------------------------

    async def _plan_looks(self) -> None:
        """The icon and cover of each page, database and row read this run, when Taylis has
        none (and the page is not locked)."""
        plans = [
            p
            for p in self.plans
            if p.state in ("new", "same")
            and p.key in self.found
            and self.is_fresh(p.key)
            and (self.found[p.key].kind == "database" or self.found[p.key].blocks is not None)
        ]
        now: dict[uuid.UUID, tuple[str | None, uuid.UUID | None, bool]] = {}
        existing = [p.target for p in plans if p.state == "same"]
        if existing:
            rows = await self.db.execute(
                select(
                    WikiPage.id, WikiPage.icon, WikiPage.cover_attachment_id, WikiPage.locked
                ).where(WikiPage.id.in_(existing))
            )
            now = {pid: (icon, cover, locked) for pid, icon, cover, locked in rows.all()}
        for plan in plans:
            obj = self.found[plan.key].obj
            icon, cover, locked = now.get(plan.target, (None, None, False))
            if locked:
                continue
            look = Look()
            if icon is None:
                look.icon = self._icon(obj.get("icon"), plan.key)
            if cover is None:
                look.cover = await self._cover(plan, obj.get("cover"))
            if look.icon is not None or look.cover is not None:
                self.looks[plan.key] = look

    def _icon(self, raw: Any, key: str) -> str | None:
        """A Notion icon as the page's icon: an emoji, or a custom emoji Taylis has by name.
        Pictures (an uploaded or linked image, Notion's own icons) are counted."""
        if not isinstance(raw, dict):
            return None
        kind = str(raw.get("type"))
        if kind == "emoji":
            emoji = str(raw.get("emoji") or "").strip()
            if emoji and len(emoji) <= 16 and not any(c.isspace() or ord(c) < 32 for c in emoji):
                return emoji
            return None
        if kind == "custom_emoji":
            value = raw.get("custom_emoji") if isinstance(raw.get("custom_emoji"), dict) else {}
            assert isinstance(value, dict)
            name = str(value.get("name") or "").strip().lower()
            if name in self.custom_emoji and _CUSTOM_ICON.match(f":{name}:"):
                return f":{name}:"
            self.dropped.add("icon:custom_emoji", key)
            return None
        self.dropped.add(
            f"icon:{'image' if kind in ('external', 'file', 'file_upload') else kind[:20]}", key
        )
        return None

    async def _cover(self, plan: Plan, raw: Any) -> FilePlan | None:
        """A Notion cover fetched into the page's attachments (an image), or None (counted)."""
        if not isinstance(raw, dict):
            return None
        kind = str(raw.get("type"))
        url = ""
        if kind == "file":
            url = str((raw.get("file") or {}).get("url", ""))
        elif kind == "external":
            url = str((raw.get("external") or {}).get("url", "")).strip()
            if url.startswith("/images/page-cover/"):
                url = f"https://www.notion.so{url}"
            if not _GALLERY_COVER.match(url):
                self.dropped.add("cover:external", plan.key)
                return None
        else:
            self.dropped.add(f"cover:{kind[:20]}", plan.key)
            return None
        if not url:
            return None
        name = attachments.sanitize_filename(file_name(url, "cover"))
        key = f"{plan.key}:c:{_sha(urlsplit(url).path, 24)}"
        fp = await self._fetch(plan, key, url, name, True)
        if fp is None:
            return None  # reported as a file that could not be fetched
        if fp.content_type not in IMAGE_TYPES:
            plan.files.remove(fp)
            self.downloads.entries.pop(key, None)
            self.dropped.add("cover:not_image", plan.key)
            return None
        return fp

    async def _after_files(self, plan: Plan, seq: int) -> bool:
        """The icon and cover planned for a page just written (its files are there now)."""
        look = self.looks.get(plan.key)
        if look is None:
            return False
        page = await self.db.get(WikiPage, plan.target)
        if page is None or page.locked or page.is_deleted:
            return False
        changed = False
        if look.icon is not None and page.icon is None:
            page.icon = look.icon
            changed = True
        if look.cover is not None and page.cover_attachment_id is None:
            cover = await self.db.get(Attachment, look.cover.target)
            if (
                cover is not None
                and cover.page_id == page.id
                and cover.status == "attached"
                and cover.content_type in IMAGE_TYPES
            ):
                page.cover_attachment_id = cover.id
                changed = True
        if not changed:
            return False
        self.report.counts["icons and covers set"] += 1
        if plan.state == "new":
            return False  # made in this batch: what tells of it tells of these
        # As PATCH /wiki/pages/{id} does: a new version number, the tree's change feed, the event.
        page.version += 1
        page.updated_by = self.actor.id
        page.updated_at = utcnow()
        page.meta_seq = seq
        await self.db.flush()
        await events.emit_page_updated(self.db, page, "meta")
        plan.seen = self._seen(page, await self._latest(page.id))
        if page.kind == "row":
            if plan.database is not None:
                self._rows_looked.add(plan.database.plan.target)
            return False
        return True

    async def _write_pages(self) -> None:
        await super()._write_pages()
        # M220: rows whose icon or cover came; M222: databases whose views changed.
        touched = self._rows_looked | self._views_written
        if touched:
            await events.emit_rows_changed(self.db, touched)
            await self.db.commit()

    async def _store_file(self, plan: Plan, fp: FilePlan) -> None:
        if isinstance(fp, SyncFile) and fp.adopt:
            if self._ref("file", fp.key) is None:
                self.db.add(
                    ImportRef(source=SOURCE, kind="file", source_id=fp.key, target_id=fp.target)
                )
                self.refs[("file", fp.key)] = fp.target
            return
        await super()._store_file(plan, fp)

    async def _audit(self) -> None:
        """The service writes wiki.notion_synced (N12) for every run, failed ones too."""

    async def _write_comments(self) -> None:
        """M227: the comments read this run as the pages' threads (notion_comments.py)."""
        if not self.comments_read:
            return
        writer = nc.CommentSync(self)
        await writer.write()
        self.comment_tally = writer.tally

    # ---- what is gone from Notion (N10) ----------------------------------------------------

    async def check_gone(self) -> None:
        if not self.discovered or self.only is not None:
            return
        candidates = [
            sid
            for sid, version in self.versions.items()
            if version and version != DELETED and sid not in self.found and ":" not in sid
        ]
        if not candidates:
            return
        targets = {sid: self.refs[("page", sid)] for sid in candidates}
        pages = {
            p.id: p
            for p in (
                await self.db.execute(
                    select(WikiPage).where(WikiPage.id.in_(list(targets.values())))
                )
            ).scalars()
        }
        await self.db.commit()
        for sid in candidates[:MAX_GONE_CHECKS]:
            page = pages.get(targets[sid])
            try:
                if page is not None and page.kind == "database":
                    obj = await self.client.database(sid)
                else:
                    obj = await self.client.page(sid)
            except (NotionNotFound, NotionForbidden):
                reason: str | None = "deleted_or_unshared"
            else:
                reason = gone_reason(obj)
            if reason is None:
                continue  # still there (search did not list it): the next run sees it
            self.gone.append(sid)
            self.items.append(
                {
                    "kind": page.kind if page is not None else "page",
                    "title": page.title if page is not None else "",
                    "notion_id": sid,
                    "page_id": str(page.id)
                    if page is not None and page.deleted_at is None
                    else None,
                    "result": "deleted_in_notion",
                    "reason": reason,
                }
            )

    # ---- after the writes ------------------------------------------------------------------

    async def remember(self) -> None:
        """N6: the version each page, row and database was read (or found unchanged) at, so the
        next run reads only what changes; what is gone is marked so it is reported once."""
        rows: list[dict[str, Any]] = []
        for plan in self.plans:
            found = self.found.get(plan.key)
            if found is None or not found.edited or plan.key in self.deferred or plan.changed:
                continue
            if plan.key in self.unsettled:
                continue
            if plan.state in ("new", "update", "same", "edited", "trashed", "gone"):
                version = stamp(found.edited)
                unread = stamp(found.edited, comments=False)
                if found.kind == "database":
                    pass
                elif found.blocks is not None and self.is_fresh(plan.key):
                    # M227: read now; its comments too, or it is read again for them.
                    if found.comments is None or not found.comments_complete:
                        version = unread
                elif not self.is_fresh(plan.key) and self.versions.get(plan.key) == unread:
                    version = unread  # not read now: still waiting for its comments
                if self.versions.get(plan.key) != version or plan.key in self.adopted_refs:
                    rows.append({"sid": plan.key, "v": version, "t": plan.target})
        for sid in self.gone:
            rows.append({"sid": sid, "v": DELETED, "t": self.refs[("page", sid)]})
        for row in rows:
            await self.db.execute(
                pg_insert(ImportRef)
                .values(
                    source=SOURCE,
                    kind="page",
                    source_id=row["sid"],
                    target_id=row["t"],
                    source_version=row["v"],
                )
                .on_conflict_do_update(
                    index_elements=[ImportRef.source, ImportRef.kind, ImportRef.source_id],
                    set_={"source_version": row["v"]},
                )
            )
        await self.db.commit()

    def result(self) -> SyncResult:
        items: list[dict[str, Any]] = []
        out = SyncResult(items=items)
        for plan in self.plans:
            found = self.found.get(plan.key)
            if found is None:
                continue
            fresh = self.is_fresh(plan.key)
            result: str | None = None
            reason: str | None = None
            if plan.state == "new":
                result = "added"
                out.added += 1
            elif plan.state == "update":
                result = "updated"
                out.updated += 1
            elif plan.state == "edited" and fresh:
                result, reason = "skipped_edited", "edited_in_taylis"
                out.skipped_edited += 1
            elif plan.state in ("trashed", "gone") and fresh:
                result = "skipped_trashed"
                reason = "in_taylis_trash" if plan.state == "trashed" else "deleted_in_taylis"
            elif plan.state == "skipped" and plan.key not in self.deferred:
                result = "failed"
                too_deep = plan.parent is not None and len(plan.parent.path) + 1 > MAX_DEPTH
                reason = "too_deep" if too_deep else "parent_not_in_taylis"
            if result is None:
                continue
            items.append(
                {
                    "kind": plan.kind,
                    "title": plan.title,
                    "notion_id": plan.key,
                    "page_id": str(plan.target) if plan.state not in ("gone", "skipped") else None,
                    "result": result,
                    "reason": reason,
                }
            )
        items.extend(self.items)
        out.failed = sum(1 for i in items if i["result"] == "failed")
        out.deleted_in_notion = sum(1 for i in items if i["result"] == "deleted_in_notion")
        if len(items) > MAX_ITEMS:
            del items[MAX_ITEMS:]
        out.deferred = len(self.deferred)
        out.incomplete = self.cut
        out.workspace_name = self.workspace_name
        out.shared_count = self.shared_count
        out.requests = self.client.requests
        out.dropped = self.dropped.report(self._example)
        out.comments = self.comment_tally.out() if self.comment_tally is not None else None
        return out

    def _example(self, key: str) -> dict[str, Any] | None:
        """A page of the `dropped` report: its title, its Notion id, the Taylis page."""
        plan = self.by_nid.get(key)
        found = self.found.get(key)
        if plan is None and found is None:
            return None
        title = plan.title if plan is not None else found.title if found is not None else ""
        written = plan is not None and plan.state not in ("gone", "skipped")
        return {
            "title": title[:200],
            "notion_id": key if _NID.match(key) else None,
            "page_id": str(plan.target) if plan is not None and written else None,
        }

    # ---- the run ---------------------------------------------------------------------------

    def _force(self) -> None:
        """N14: the page to overwrite is written whatever Taylis has (a page in Taylis' trash is
        refused before)."""
        plan = self.by_nid.get(self.only or "")
        if plan is not None and plan.state == "edited":
            plan.state = "same"

    async def _load_state(self, *, only_new_keys: bool = False) -> None:
        await super()._load_state(only_new_keys=only_new_keys)
        if self.only is not None and not only_new_keys:
            self._force()

    async def run(self) -> SyncResult:
        try:
            if self.only is None:
                await self._load_parent()
            await self._load_people()
            await self._load_refs()
            await self._load_csv_titles()
            self.custom_emoji = set((await self.db.scalars(select(CustomEmoji.name))).all())
            await self.db.commit()
            if self.only is None:
                await self.discover()
            else:
                kind = await self.db.scalar(
                    select(WikiPage.kind).where(WikiPage.id == self.refs[("page", self.only)])
                )
                await self.discover_one(self.only, str(kind))
            self._plan_tree()
            await self._load_state()
            await self.load_databases()
            await self.db.commit()
            await self.read_blocks()
            self.reorder()
            self._plan_databases()
            await self.convert()
            await self._plan_cell_files()  # M229
            self._split_long_bodies()
            await self._load_state(only_new_keys=True)
            self._plan_places_and_values()
            self._plan_rollups()  # M229
            self._plan_unique_ids()
            if self.only is not None:
                plan = self.by_nid.get(self.only)
                if plan is not None and plan.state == "same":
                    plan.state = "update"  # a new version of kind import, even when equal
            self._count()
            await self.check_gone()
            await self.db.commit()
            await self.blobs.ensure_bucket()
            self._tmp = tempfile.TemporaryDirectory(prefix="notion-files-")
            try:
                await self._write_pages()
                await self._write_links_and_relations()
                await self._write_comments()
                await self.remember()
            finally:
                self._tmp.cleanup()
        except BaseException:
            await self.db.rollback()
            raise
        finally:
            self.downloads.close()
        return self.result()


class _ViewResolver:
    """M222: what mapping a database's Notion views asks (notion_views.Resolver): its
    properties by their Notion id or name, people, rows."""

    def __init__(self, job: NotionSync, dbp: DatabasePlan, found: Found) -> None:
        self.job = job
        self.schema = dbp.schema
        self.zone = job.zone
        # M231: a timeline's arrows follow a relation of the database to itself.
        self.database_id: str | None = str(dbp.plan.target)
        self._by_ref: dict[str, nv.Prop] = {}
        self._props: list[nv.Prop] = []
        source = (found.source or {}).get("properties")
        source = source if isinstance(source, dict) else {}
        title = next((p for p in dbp.schema["properties"] if p["type"] == "title"), None)
        name = dbp.header[0] if dbp.header else "Name"
        if title is not None:
            schema = source.get(name) if isinstance(source.get(name), dict) else {}
            assert isinstance(schema, dict)
            self._add(nv.Prop(str(schema.get("id") or "title"), name, "title", title))
        for column in dbp.columns:
            prop = column.prop
            if not isinstance(column, SyncColumn) or not prop or "id" not in prop:
                continue
            notion_type = str(column.notion.get("type") or "")
            self._add(nv.Prop(str(column.notion.get("id") or ""), column.name, notion_type, prop))

    def _add(self, prop: nv.Prop) -> None:
        if prop.prop["type"] != "title":
            self._props.append(prop)
        for ref in (prop.notion_id, unquote(prop.notion_id)):
            if ref:
                self._by_ref.setdefault(f"id:{ref}", prop)
        self._by_ref.setdefault(f"name:{prop.name}", prop)

    def prop(self, ref: str) -> nv.Prop | None:
        return (
            self._by_ref.get(f"id:{ref}")
            or self._by_ref.get(f"id:{unquote(ref)}")
            or self._by_ref.get(f"name:{ref}")
        )

    def props(self) -> list[nv.Prop]:
        return list(self._props)

    def timestamp(self, kind: str) -> nv.Prop | None:
        return next((p for p in self._props if p.notion_type == kind), None)

    def person(self, notion_user_id: str) -> str | None:
        return self.job.person_id({"id": notion_user_id})

    def row(self, notion_page_id: str) -> str | None:
        plan = self.job.by_nid.get(notion_page_id)
        if plan is not None and plan.kind != "row":
            return None
        target = self.job.page_target(notion_page_id)
        return str(target) if target is not None else None


def _walk(blocks: list[Block]) -> list[Block]:
    out: list[Block] = []
    for block in blocks:
        out.append(block)
        if block.type not in ("child_page", "child_database"):
            out.extend(_walk(block.children))
    return out
