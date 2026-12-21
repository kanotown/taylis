"""Wiki databases (docs/WIKI.md §5, M123): schema and views, rows and their values, relations,
the query (sort, filter, calendar range), CSV.

A database is a page of kind `database`; its rows are pages of kind `row` below it and always take
its access (no own entries), so the database's level is every row's. Rows stay out of the tree
and its change feed; their changes go out as wiki.rows.changed to whoever can read the database.

Relations (§5.7): a link is a wiki_relations row (source row, property, linked row). A two-way
relation has a reverse property on the linked database (`primary: false`, `pair_id` the source
property) that reads the same links from the other end. Whoever reads a cell sees only the
linked rows they can read; the others are one 「アクセスできないページ」 (`hidden_relations`),
never their ids, titles or how many, and writing the cell keeps them.

Locks: a schema or view change takes the tree lock and its databases' rows FOR UPDATE (sorted);
a row's values are written under FOR SHARE on its database (and the linked databases, sorted) and
the row's own FOR UPDATE, so a type change never meets a write of the old type.
"""

import copy
import csv
import io
import json
import re
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext import body as doc_body
from app.core.errors import AppError, bad_request, conflict, forbidden, not_found
from app.core.ids import uuid7
from app.core.time import utcnow
from app.modules.attachments import service as attachments
from app.modules.attachments.models import Attachment
from app.modules.audit import service as audit
from app.modules.canvases import templates as tpl
from app.modules.drive import access as drive_access
from app.modules.drive.models import DriveLocation
from app.modules.lending.csvio import cell as csv_cell
from app.modules.users.models import User
from app.modules.wiki import access, events, follows, ordering
from app.modules.wiki import dbschema as ds
from app.modules.wiki import repository as repo
from app.modules.wiki import service as pages
from app.modules.wiki.db_schemas import (
    Aggregate,
    CsvExportIn,
    DatabaseLimits,
    DatabaseOut,
    DefaultTemplateIn,
    FileRef,
    PropertyOut,
    ReferencedBy,
    RelationIn,
    RelationOut,
    RollupIn,
    RollupOut,
    RollupValue,
    RowCover,
    RowCreate,
    RowDetailOut,
    RowGroup,
    RowMove,
    RowOut,
    RowPropsUpdate,
    RowQuery,
    RowQueryOut,
    RowRef,
    RowWithRefs,
    SchemaChange,
    SelectOption,
    TemplateRef,
    UniqueIdIn,
    UniqueIdOut,
    ViewIn,
    ViewOut,
)
from app.modules.wiki.models import WikiDatabase, WikiPage, WikiPageRevision, WikiPropLegacy
from app.modules.wiki.schemas import level_name

MAX_CANDIDATES = 50

LIMITS = DatabaseLimits(
    rows=ds.MAX_ROWS,
    properties=ds.MAX_PROPERTIES,
    options=ds.MAX_OPTIONS,
    views=ds.MAX_VIEWS,
    page_views=ds.MAX_HOST_VIEWS,
)

# CSV (WIKI.md §5.6): the words a header or a cell needs in the reader's language.
_CSV_WORDS = {
    "ja": {"title": "名前", "hidden": "アクセスできないページ"},
    "en": {"title": "Name", "hidden": "No access"},
    "zh-Hans": {"title": "名称", "hidden": "无法访问的页面"},
}


def invalid_value(message: str) -> AppError:
    return AppError(422, "wiki_invalid_property_value", message)


def invalid_view(message: str) -> AppError:
    return bad_request("wiki_invalid_view", message)


# --- loading -------------------------------------------------------------------------------------


async def _record(db: AsyncSession, page_id: uuid.UUID) -> WikiDatabase:
    record = await db.get(WikiDatabase, page_id)
    if record is None:
        raise access.page_not_found()
    return record


async def _lock_records(
    db: AsyncSession, ids: Iterable[uuid.UUID], *, share: bool
) -> dict[uuid.UUID, WikiDatabase]:
    """The databases' records, locked in id order (FOR SHARE for a row's values, FOR UPDATE for
    the schema), read again after the lock."""
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    stmt = (
        select(WikiDatabase)
        .where(WikiDatabase.page_id.in_(wanted))
        .order_by(WikiDatabase.page_id)
        .execution_options(populate_existing=True)
    )
    stmt = stmt.with_for_update(read=share)
    return {r.page_id: r for r in (await db.execute(stmt)).scalars().all()}


async def _lock_for_new_row(
    db: AsyncSession, database_id: uuid.UUID, targets: Iterable[uuid.UUID]
) -> dict[uuid.UUID, WikiDatabase]:
    """A new row's locks: its database FOR UPDATE (M229: two new rows never take one unique ID
    number; a schema change waits as before) and the linked databases FOR SHARE, in id order
    with every other locker's."""
    out: dict[uuid.UUID, WikiDatabase] = {}
    for found in sorted({database_id, *targets}):
        out.update(await _lock_records(db, [found], share=found != database_id))
    return out


async def _load_database(
    db: AsyncSession, actor: User, database_id: uuid.UUID, level: str
) -> tuple[WikiPage, WikiDatabase, int]:
    page, rank = await access.require_level(db, actor, database_id, level)
    if page.kind != "database":
        raise access.page_not_found()
    return page, await _record(db, page.id), rank


async def _load_row(
    db: AsyncSession, actor: User, row_id: uuid.UUID, level: str
) -> tuple[WikiPage, int]:
    row, rank = await access.require_level(db, actor, row_id, level)
    if row.kind != "row" or row.parent_id is None:
        raise access.page_not_found()
    return row, rank


async def _names(db: AsyncSession) -> dict[str, str]:
    rows = await db.execute(select(User.id, User.display_name))
    return {str(uid): name for uid, name in rows.all()}


async def _people(db: AsyncSession) -> tuple[set[str], dict[str, str]]:
    """Ids a person cell may name (people, deactivated ones too: their names still show), and
    active people's names → ids for conversions."""
    rows = await db.execute(
        select(User.id, User.display_name, User.username, User.deactivated_at).where(
            User.role != "bot"
        )
    )
    known: set[str] = set()
    by_name: dict[str, str] = {}
    for uid, display, username, gone in rows.all():
        known.add(str(uid))
        for name in (display, username):
            if name and gone is None:
                by_name.setdefault(name.casefold(), str(uid))
    return known, by_name


_ROW_COLUMNS = (
    WikiPage.id,
    WikiPage.title,
    WikiPage.icon,
    WikiPage.props,
    WikiPage.position,
    WikiPage.version,
    WikiPage.head_rev_id,
    WikiPage.created_at,
    WikiPage.created_by,
    WikiPage.updated_at,
    WikiPage.updated_by,
)


async def _rows(
    db: AsyncSession, database_id: uuid.UUID, *, trashed_too: bool = False
) -> list[ds.Row]:
    """The database's rows in their own order (no bodies). `trashed_too`: every row there is,
    in the trash and (M145) the row templates too (a schema change rewrites them all); else the
    live rows only (a template is not a row of the table, the calendar or the CSV)."""
    stmt = select(*_ROW_COLUMNS).where(WikiPage.parent_id == database_id, WikiPage.kind == "row")
    if not trashed_too:
        stmt = stmt.where(WikiPage.deleted_at.is_(None), WikiPage.is_template.is_(False))
    stmt = stmt.order_by(WikiPage.position, WikiPage.id)
    return [ds.Row(*r) for r in (await db.execute(stmt)).all()]


async def _row_count(
    db: AsyncSession, database_id: uuid.UUID, *, templates_too: bool = False
) -> int:
    stmt = select(func.count()).where(
        WikiPage.parent_id == database_id, WikiPage.kind == "row", WikiPage.deleted_at.is_(None)
    )
    if not templates_too:
        stmt = stmt.where(WikiPage.is_template.is_(False))
    return int((await db.execute(stmt)).scalar_one())


async def _templates(
    db: AsyncSession, record: WikiDatabase
) -> tuple[list[TemplateRef], uuid.UUID | None]:
    """M145: the database's live row templates (oldest first) and its default among them."""
    rows = await db.execute(
        select(WikiPage.id, WikiPage.title, WikiPage.icon)
        .where(
            WikiPage.parent_id == record.page_id,
            WikiPage.kind == "row",
            WikiPage.is_template.is_(True),
            WikiPage.deleted_at.is_(None),
        )
        .order_by(WikiPage.created_at, WikiPage.id)
    )
    refs = [TemplateRef(id=i, title=t, icon=c) for i, t, c in rows.all()]
    default = record.default_template_id
    if default is not None and all(r.id != default for r in refs):
        default = None  # in the trash (or no longer a template)
    return refs, default


def _storage(database_id: uuid.UUID, prop: Mapping[str, Any]) -> tuple[uuid.UUID, str, bool] | None:
    """Where a relation property's links are kept: (source database, property, forward). A
    reverse property reads its pair's links from the other end."""
    cfg = prop.get("relation") or {}
    if cfg.get("primary", True):
        return database_id, prop["id"], True
    if not cfg.get("database_id") or not cfg.get("pair_id"):
        return None
    return uuid.UUID(str(cfg["database_id"])), str(cfg["pair_id"]), False


# --- relation cells ------------------------------------------------------------------------------


class Cells:
    """Relation cells as one person reads them."""

    def __init__(self) -> None:
        self.links: dict[str, dict[uuid.UUID, list[uuid.UUID]]] = defaultdict(dict)
        self.hidden: dict[str, set[uuid.UUID]] = defaultdict(set)
        self.refs: dict[uuid.UUID, RowRef] = {}

    def ctx(self, names: Mapping[str, str], actor: User) -> ds.Ctx:
        return ds.Ctx(
            names=names,
            actor_id=str(actor.id),
            relations=self.links,
            hidden=self.hidden,
            titles={k: v.title for k, v in self.refs.items()},
        )


async def _raw_links(
    db: AsyncSession,
    database_id: uuid.UUID,
    prop: Mapping[str, Any],
    row_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Every link of the property for these rows (readable or not), in the cell's order."""
    where = _storage(database_id, prop)
    if where is None or not row_ids:
        return {}
    source_db, prop_id, forward = where
    if forward:
        sql = (
            "SELECT src_page_id, dst_page_id FROM wiki_relations "
            "WHERE src_database_id = :db AND prop_id = :prop "
            "AND src_page_id = ANY(CAST(:rows AS uuid[])) ORDER BY position, seq"
        )
    else:
        sql = (
            "SELECT dst_page_id, src_page_id FROM wiki_relations "
            "WHERE src_database_id = :db AND prop_id = :prop "
            "AND dst_page_id = ANY(CAST(:rows AS uuid[])) ORDER BY seq"
        )
    found: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    rows = await db.execute(text(sql), {"db": source_db, "prop": prop_id, "rows": list(row_ids)})
    for row_id, target in rows.all():
        found[row_id].append(target)
    return found


async def _visibility(
    db: AsyncSession, actor: User, targets: Iterable[uuid.UUID]
) -> tuple[dict[uuid.UUID, RowRef], set[uuid.UUID]]:
    """(the live rows the actor can read, as refs; the live rows they cannot). Rows in the
    trash and (M145) row templates are neither (they are not shown at all, nor linked to)."""
    ids = list(dict.fromkeys(targets))
    if not ids:
        return {}, set()
    rows = (
        await db.execute(
            select(WikiPage.id, WikiPage.parent_id, WikiPage.title, WikiPage.icon).where(
                WikiPage.id.in_(ids),
                WikiPage.kind == "row",
                WikiPage.deleted_at.is_(None),
                WikiPage.is_template.is_(False),
            )
        )
    ).all()
    levels = await access.levels_of(db, actor, [r[0] for r in rows])
    readable: dict[uuid.UUID, RowRef] = {}
    unreadable: set[uuid.UUID] = set()
    for row_id, parent_id, title, icon in rows:
        if levels.get(row_id, 0) >= 1 and parent_id is not None:
            readable[row_id] = RowRef(id=row_id, database_id=parent_id, title=title, icon=icon)
        else:
            unreadable.add(row_id)
    return readable, unreadable


async def _cells(
    db: AsyncSession,
    actor: User,
    database_id: uuid.UUID,
    schema: Mapping[str, Any],
    row_ids: Sequence[uuid.UUID],
    only: set[str] | None = None,
) -> Cells:
    out = Cells()
    raw: dict[str, dict[uuid.UUID, list[uuid.UUID]]] = {}
    for prop in schema.get("properties", []):
        if prop["type"] == "relation" and (only is None or prop["id"] in only):
            raw[prop["id"]] = await _raw_links(db, database_id, prop, row_ids)
    targets = {t for cells in raw.values() for links in cells.values() for t in links}
    readable, unreadable = await _visibility(db, actor, targets)
    out.refs = readable
    for prop_id, cells in raw.items():
        for row_id, links in cells.items():
            seen = [t for t in links if t in readable]
            if seen:
                out.links[prop_id][row_id] = seen
            if any(t in unreadable for t in links):
                out.hidden[prop_id].add(row_id)
    return out


def _row_out(
    row: ds.Row,
    database_id: uuid.UUID,
    cells: Cells,
    files: Mapping[uuid.UUID, Mapping[str, list[FileRef]]] | None = None,
) -> RowOut:
    relations = {
        prop_id: list(links[row.id]) for prop_id, links in cells.links.items() if row.id in links
    }
    hidden = sorted(prop_id for prop_id, rows in cells.hidden.items() if row.id in rows)
    # M229: the rollups worked out for the reader and the files still there.
    computed: dict[str, RollupValue | list[FileRef]] = {
        prop_id: RollupValue(value=rolled.value, partial=rolled.partial)
        for prop_id, rolled in row.computed.items()
    }
    computed.update((files or {}).get(row.id, {}))
    return RowOut(
        computed=computed,
        id=row.id,
        database_id=database_id,
        title=row.title,
        icon=row.icon,
        position=row.position,
        version=row.version,
        head_rev_id=row.head_rev_id,
        props={k: v for k, v in (row.props or {}).items() if v is not None},
        relations=relations,
        hidden_relations=hidden,
        created_at=row.created_at,
        created_by=row.created_by,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _refs_for(rows: Iterable[RowOut], cells: Cells) -> list[RowRef]:
    wanted = {t for r in rows for links in r.relations.values() for t in links}
    return [cells.refs[t] for t in sorted(wanted) if t in cells.refs]


# --- rollups and files (M229, WIKI.md §34.3-10) --------------------------------------------------


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


async def _readable_record(
    db: AsyncSession, actor: User, database_id: uuid.UUID
) -> WikiDatabase | None:
    """A live database the actor can read (None: gone, in the trash, or not theirs to read)."""
    page = await db.get(WikiPage, database_id)
    if page is None or page.kind != "database" or page.deleted_at is not None:
        return None
    if await access.level_of(db, actor, database_id) < 1:
        return None
    return await db.get(WikiDatabase, database_id)


async def _rows_by_id(
    db: AsyncSession, ids: Iterable[uuid.UUID], *, parent: uuid.UUID
) -> dict[uuid.UUID, ds.Row]:
    """Live rows (no templates) of the database `parent` by id, without bodies."""
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return {}
    found = await db.execute(
        select(*_ROW_COLUMNS).where(
            WikiPage.id.in_(wanted),
            WikiPage.parent_id == parent,
            WikiPage.kind == "row",
            WikiPage.deleted_at.is_(None),
            WikiPage.is_template.is_(False),
        )
    )
    return {r[0]: ds.Row(*r) for r in found.all()}


async def _live_rows(db: AsyncSession, ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """Which of these are live rows (not in the trash, not templates)."""
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return set()
    found = await db.execute(
        select(WikiPage.id).where(
            WikiPage.id.in_(wanted),
            WikiPage.kind == "row",
            WikiPage.deleted_at.is_(None),
            WikiPage.is_template.is_(False),
        )
    )
    return set(found.scalars().all())


# Past this many rows, a rollup reads all the links of its relation (and all the related rows)
# instead of naming each row: one plain scan beats a long id list (5,000 rows, WIKI.md §34.3-10).
_BULK = 300


async def _links_of(
    db: AsyncSession, database_id: uuid.UUID, prop: Mapping[str, Any], rows: Sequence[ds.Row]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Every link of a relation property for these rows (readable or not), in the cell's order."""
    if len(rows) <= _BULK:
        return await _raw_links(db, database_id, prop, [r.id for r in rows])
    where = _storage(database_id, prop)
    if where is None:
        return {}
    source_db, prop_id, forward = where
    # One line per cell (the links in its order), not one per link.
    sql = (
        "SELECT src_page_id, array_agg(dst_page_id ORDER BY position, seq) FROM wiki_relations "
        "WHERE src_database_id = :db AND prop_id = :prop GROUP BY src_page_id"
        if forward
        else "SELECT dst_page_id, array_agg(src_page_id ORDER BY seq) FROM wiki_relations "
        "WHERE src_database_id = :db AND prop_id = :prop GROUP BY dst_page_id"
    )
    wanted = {r.id for r in rows}
    found = await db.execute(text(sql), {"db": source_db, "prop": prop_id})
    return {row_id: list(targets) for row_id, targets in found.all() if row_id in wanted}


def _rollup_ids(schema: Mapping[str, Any]) -> list[str]:
    return [p["id"] for p in schema.get("properties", []) if p["type"] == ds.ROLLUP]


def _rollups_in(
    schema: Mapping[str, Any],
    sort: Sequence[Mapping[str, Any]],
    group: Mapping[str, Any] | None,
    calcs: Mapping[str, str],
) -> set[str]:
    """The rollups a query sorts, filters or calculates on (worked out for every row)."""
    rollups = set(_rollup_ids(schema))
    used = {str(k.get("prop_id")) for k in sort} | set(calcs)
    used |= {str(c.get("prop_id")) for c in ds.iter_conditions(group)}
    return rollups & used


async def _roll(
    db: AsyncSession,
    actor: User,
    database_id: uuid.UUID,
    schema: Mapping[str, Any],
    rows: Sequence[ds.Row],
    prop_ids: Iterable[str],
    *,
    tz: str | None = None,
    names: Mapping[str, str] | None = None,
) -> None:
    """M229 (WIKI.md §34.3-10): the rollups `prop_ids` of `rows` as the actor reads them, into
    `Row.computed`. Over the related rows they can read (live, not templates): the links to rows
    they cannot read count nowhere and only mark the cell `partial`. A rollup over a database
    they cannot read (or whose relation is gone) gets no value at all: the cell is empty."""
    props = ds.props_by_id(schema)
    by_relation: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for prop_id in dict.fromkeys(prop_ids):
        prop = props.get(prop_id)
        if prop is None or prop["type"] != ds.ROLLUP:
            continue
        if all(prop_id in r.computed for r in rows):
            continue
        relation = props.get(str((prop.get("rollup") or {}).get("relation_prop_id")))
        if relation is not None and relation["type"] == "relation":
            by_relation[relation["id"]].append(prop)
    if not by_relation or not rows:
        return
    zone = ZoneInfo(tz) if tz else None
    if names is None:
        names = await _names(db)
    ctx = ds.Ctx(names=names, actor_id=str(actor.id), zone=zone)
    for relation_id, rollups in by_relation.items():
        target_id = _uuid((props[relation_id].get("relation") or {}).get("database_id"))
        target = await _readable_record(db, actor, target_id) if target_id else None
        if target is None or target_id is None:
            continue
        target_props = ds.props_by_id(target.schema_doc)
        links = await _links_of(db, database_id, props[relation_id], rows)
        # A row is read with its database (rows have no access of their own, §4): the related
        # database's live rows are the readable ones. A link to a live row elsewhere (one the
        # reader may not read) only marks the cell `partial`; one to a row in the trash or a
        # template counts nowhere (it is not shown either).
        targets = {t for ids in links.values() for t in ids}
        if len(targets) > _BULK:
            linked = {r.id: r for r in await _rows(db, target_id)}
        else:
            linked = await _rows_by_id(db, targets, parent=target_id)
        elsewhere = await _live_rows(db, targets - linked.keys())
        hidden = {k for k, ids in links.items() if any(t in elsewhere for t in ids)}
        cells = [
            (row, [linked[t] for t in links.get(row.id, ()) if t in linked], row.id in hidden)
            for row in rows
        ]
        for rollup in rollups:
            cfg = rollup.get("rollup") or {}
            target_prop = target_props.get(str(cfg.get("target_prop_id")))
            cell = ds.roller(target_prop, str(cfg.get("fn")), ctx)
            for row, found, partial in cells:
                row.computed[rollup["id"]] = cell(found, partial)


async def _file_refs(
    db: AsyncSession, schema: Mapping[str, Any], rows: Sequence[ds.Row]
) -> dict[uuid.UUID, dict[str, list[FileRef]]]:
    """M229: each row's files cells as the files that are still there (attached to the row's
    page), in the cell's order. Reading the row is reading its files (they are its page's)."""
    file_props = [p["id"] for p in schema.get("properties", []) if p["type"] == "files"]
    wanted = {
        found
        for row in rows
        for prop_id in file_props
        for found in (_uuid(v) for v in (row.props or {}).get(prop_id) or [])
        if found is not None
    }
    if not wanted:
        return {}
    found = await db.execute(
        select(Attachment).where(Attachment.id.in_(wanted), Attachment.status == "attached")
    )
    by_id = {a.id: a for a in found.scalars().all()}
    out: dict[uuid.UUID, dict[str, list[FileRef]]] = {}
    for row in rows:
        for prop_id in file_props:
            refs = []
            for value in (row.props or {}).get(prop_id) or []:
                attachment = by_id.get(_uuid(value))  # type: ignore[arg-type]
                if attachment is None or attachment.page_id != row.id:
                    continue
                refs.append(
                    FileRef(
                        id=attachment.id,
                        filename=attachment.filename,
                        content_type=attachment.content_type,
                        size_bytes=attachment.size_bytes,
                        width=attachment.width,
                        height=attachment.height,
                        has_thumbnail=attachment.thumbnail_key is not None
                        and attachment.content_type.startswith("image/"),
                    )
                )
            if refs:
                out.setdefault(row.id, {})[prop_id] = refs
    return out


async def _check_files(db: AsyncSession, actor: User, row: WikiPage, ids: list[str]) -> None:
    """M229: a files cell names files of the row's page or the writer's own uploads (attached to
    the row's page now, as an image of its body). Anything else is the same 422 (whether it is
    there or not)."""
    if not ids:
        return
    wanted = [uuid.UUID(v) for v in ids]
    found = {a.id: a for a in await attachments.get_many(db, wanted)}
    pending: list[uuid.UUID] = []
    for attachment_id in wanted:
        attachment = found.get(attachment_id)
        if attachment is not None and attachment.status == "attached":
            if attachment.page_id == row.id:
                continue
        elif (
            attachment is not None
            and attachment.status == "pending"
            and attachment.uploader_id == actor.id
        ):
            pending.append(attachment_id)
            continue
        raise invalid_value("A file is one of the row's files or your upload")
    await attachments.bind_to_page_in_tx(db, actor.id, page_id=row.id, attachment_ids=pending)


# --- the database --------------------------------------------------------------------------------


def _relation_values(
    record: WikiDatabase,
) -> list[tuple[dict[str, Any], int, uuid.UUID]]:
    """(view, condition index, row id) of every saved relation condition naming a row."""
    props = ds.props_by_id(record.schema_doc)
    found: list[tuple[dict[str, Any], int, uuid.UUID]] = []
    for view in record.views:
        # M221: depth first through the filter's groups (the marker's numbering).
        for index, cond in enumerate(ds.iter_conditions(view.get("filter"))):
            if props.get(str(cond.get("prop_id")), {}).get("type") != "relation":
                continue
            try:
                found.append((view, index, uuid.UUID(str(cond.get("value")))))
            except ValueError:
                continue
    return found


def _shown_views(record: WikiDatabase, include: str | None) -> list[dict[str, Any]]:
    """M222 (WIKI.md §34.3-3): the database's own views in order, then the page-only view
    `include` names (an embed's), if there is one."""
    own = [v for v in record.views if ds.host_of(v) is None]
    extra = [v for v in record.views if ds.host_of(v) is not None and v["id"] == include]
    return own + extra


async def _views_out(
    db: AsyncSession, actor: User, record: WikiDatabase, include: str | None = None
) -> list[ViewOut]:
    """The saved views as this person reads them (REVIEW-v0.1.43 #2, WIKI.md §5.7): a relation
    condition on a row they cannot read (or one in the trash, or gone) shows the marker
    "restricted:<index>" instead of the row's id. The stored view keeps the id (the condition
    still applies, and a re-save with the marker keeps it: put_view). M222: the database's own
    views and the page-only view `include` names; never the private keys."""
    shown = _shown_views(record, include)
    values = [v for v in _relation_values(record) if any(v[0] is s for s in shown)]
    readable, _ = await _visibility(db, actor, (row_id for _, _, row_id in values))
    masked: dict[tuple[str, int], str] = {
        (view["id"], index): f"{ds.RESTRICTED}{index}"
        for view, index, row_id in values
        if row_id not in readable
    }
    out: list[ViewOut] = []
    for view in shown:
        doc = ds.public_view(view)
        if any(key[0] == view["id"] for key in masked):
            doc = copy.deepcopy(doc)
            for index, cond in enumerate(ds.iter_conditions(doc["filter"])):
                marker = masked.get((view["id"], index))
                if marker is not None:
                    cond["value"] = marker
        host = ds.host_of(doc)
        if host is not None and await _hidden_host(db, actor, host):
            # M222: a page-only view of a page this person cannot read (a duplicated page's embed
            # names it): which page is not said, only that it is a page's (§5.7).
            doc = {**doc, "host_page_id": ds.HIDDEN_HOST}
        out.append(ViewOut(**doc))
    return out


async def _hidden_host(db: AsyncSession, actor: User, host: str) -> bool:
    try:
        host_id = uuid.UUID(host)
    except ValueError:
        return True
    return await access.level_of(db, actor, host_id) < access.LEVELS["view"]


TIMELINE_KEYS = ("end_prop_id", "zoom", "arrows_by")


def _keep_timeline(
    doc: dict[str, Any], stored: Mapping[str, Any] | None, sent: Iterable[str]
) -> None:
    """M231 (WIKI.md §34.22): a client before M231 saves a timeline without its end date, scale
    and arrows (it does not know them: a desktop renaming the view, a phone saving its filter);
    a key left out of the PUT keeps the stored value, as M222's private keys do."""
    if doc.get("type") != "timeline" or not stored or stored.get("type") != "timeline":
        return
    given = set(sent)
    for key in TIMELINE_KEYS:
        if key not in given and key in stored:
            doc[key] = stored[key]


def _keep_restricted(doc: dict[str, Any], stored: Mapping[str, Any] | None) -> None:
    """A saved view comes back with the markers its saver was shown: each takes the row id of
    the stored view's condition it names (same property), so a re-save by someone who cannot
    read that row keeps the condition as it was. A marker that names nothing is refused.
    M221: the conditions are numbered depth first, the filter's groups' included (the condition
    may have moved into or out of a group since)."""
    stored_conditions = list(ds.iter_conditions((stored or {}).get("filter")))
    for cond in ds.iter_conditions(doc.get("filter")):
        value = cond.get("value")
        if not isinstance(value, str) or not ds.is_restricted(value):
            continue
        index = ds.restricted_index(value)
        if index is None or index >= len(stored_conditions):
            raise invalid_view("A restricted filter value names no saved condition")
        original = stored_conditions[index]
        if original.get("prop_id") != cond.get("prop_id") or ds.is_restricted(
            original.get("value")
        ):
            raise invalid_view("A restricted filter value names no saved condition")
        cond["value"] = original.get("value")


def _rollup_out(
    prop: Mapping[str, Any],
    props: Mapping[str, Mapping[str, Any]],
    target_schemas: Mapping[uuid.UUID, Mapping[str, Mapping[str, Any]]],
) -> RollupOut | None:
    """M229: a rollup's settings; what it reads (`target_type`, `number_format`) only when the
    reader can read the related database and the rollup still fits it."""
    if prop["type"] != ds.ROLLUP:
        return None
    cfg = prop.get("rollup") or {}
    fn = str(cfg.get("fn") or "count_all")
    relation_prop = props.get(str(cfg.get("relation_prop_id")))
    target_db = _uuid(((relation_prop or {}).get("relation") or {}).get("database_id"))
    target = (
        target_schemas.get(target_db, {}).get(str(cfg.get("target_prop_id")))
        if target_db is not None
        and relation_prop is not None
        and relation_prop["type"] == "relation"
        else None
    )
    fits = target is not None and ds.rollup_fits(target, fn)
    number = fits and target is not None and target["type"] == "number"
    return RollupOut(
        relation_prop_id=str(cfg.get("relation_prop_id") or ""),
        target_prop_id=str(cfg.get("target_prop_id") or ""),
        fn=fn,  # type: ignore[arg-type]
        result=ds.rollup_result(fn),  # type: ignore[arg-type]
        target_type=target["type"] if fits and target is not None else None,
        number_format=(
            target.get("number_format")
            if number and target is not None and fn in ds.NUMBER_CALCS
            else None
        ),
    )


async def _database_out(
    db: AsyncSession, actor: User, record: WikiDatabase, rank: int, include: str | None = None
) -> DatabaseOut:
    props = record.schema_doc.get("properties", [])
    targets: set[uuid.UUID] = set()
    for prop in props:
        target = (prop.get("relation") or {}).get("database_id")
        if prop["type"] == "relation" and target:
            targets.add(uuid.UUID(str(target)))
    levels = await access.levels_of(db, actor, targets)
    titles: dict[uuid.UUID, str] = {}
    if targets:
        rows = await db.execute(
            select(WikiPage.id, WikiPage.title).where(
                WikiPage.id.in_(targets),
                WikiPage.kind == "database",
                WikiPage.deleted_at.is_(None),
            )
        )
        titles = {pid: title for pid, title in rows.all() if levels.get(pid, 0) >= 1}
    # M229: the schemas a rollup reads (of the related databases the reader can read).
    by_id = ds.props_by_id(record.schema_doc)
    target_schemas: dict[uuid.UUID, dict[str, dict[str, Any]]] = {}
    for prop in props:
        if prop["type"] != ds.ROLLUP:
            continue
        relation_prop = by_id.get(str((prop.get("rollup") or {}).get("relation_prop_id")))
        target = _uuid(((relation_prop or {}).get("relation") or {}).get("database_id"))
        if target is not None and target in titles and target not in target_schemas:
            found = await db.get(WikiDatabase, target)
            target_schemas[target] = ds.props_by_id(found.schema_doc) if found else {}
    out: list[PropertyOut] = []
    for prop in props:
        relation = None
        if prop["type"] == "relation":
            cfg = prop.get("relation") or {}
            target = uuid.UUID(str(cfg["database_id"])) if cfg.get("database_id") else None
            known = target is not None and target in titles
            relation = RelationOut(
                database_id=target if known else None,
                database_title=titles.get(target) if target is not None else None,
                pair_id=cfg.get("pair_id") if known else None,
                primary=bool(cfg.get("primary", True)),
            )
        out.append(
            PropertyOut(
                id=prop["id"],
                name=prop.get("name", ""),
                type=prop["type"],
                options=[SelectOption(**o) for o in prop.get("options", [])],
                number_format=prop.get("number_format"),
                relation=relation,
                status=ds.is_status(prop),
                rollup=_rollup_out(prop, by_id, target_schemas),
                unique_id=(
                    UniqueIdOut(
                        prefix=str((prop.get("unique_id") or {}).get("prefix") or ""),
                        next=int((prop.get("unique_id") or {}).get("next") or 1),
                    )
                    if prop["type"] == "unique_id"
                    else None
                ),
            )
        )
    templates, default = await _templates(db, record)
    locked = await db.scalar(select(WikiPage.locked).where(WikiPage.id == record.page_id))
    return DatabaseOut(
        page_id=record.page_id,
        locked=bool(locked),
        schema_version=record.schema_version,
        properties=out,
        views=await _views_out(db, actor, record, include),
        my_level=level_name(rank),
        row_count=await _row_count(db, record.page_id),
        limits=LIMITS,
        templates=templates,
        default_template_id=default,
    )


async def get_database(
    db: AsyncSession, actor: User, database_id: uuid.UUID, view: str | None = None
) -> DatabaseOut:
    """M222: `view` names a page-only view (an embed's) to list with the database's own views."""
    _, record, rank = await _load_database(db, actor, database_id, "view")
    return await _database_out(db, actor, record, rank, view.lower() if view else None)


# --- the query -----------------------------------------------------------------------------------


def _offset(cursor: str | None) -> int:
    if cursor is None:
        return 0
    try:
        kind, raw = cursor.split(":", 1)
        value = int(raw)
    except ValueError as exc:
        raise bad_request("invalid_cursor", "Malformed cursor") from exc
    if kind != "o" or value < 0:
        raise bad_request("invalid_cursor", "Malformed cursor")
    return value


def _view(record: WikiDatabase, view_id: str | None) -> dict[str, Any] | None:
    if view_id is None:
        return None
    for view in record.views:
        if view["id"] == view_id:
            return view
    raise bad_request("wiki_view_not_found", "No such view")


def _relation_props_in(schema: Mapping[str, Any], group: Mapping[str, Any] | None) -> set[str]:
    props = ds.props_by_id(schema)
    return {
        c["prop_id"]
        for c in ds.iter_conditions(group)
        if props.get(c["prop_id"], {}).get("type") == "relation"
    }


def _with_zone(ctx: ds.Ctx, tz: str | None) -> ds.Ctx:
    """M221: the query's zone and today (a relative date), from the server's clock."""
    ctx.zone = ZoneInfo(tz) if tz else None
    ctx.today = utcnow().astimezone(ctx.zone or ds.LAB_ZONE).date()
    return ctx


async def _search(
    db: AsyncSession, database_id: uuid.UUID, rows: list[ds.Row], words: Sequence[str]
) -> list[ds.Row]:
    """M221 (WIKI.md §34.3-2): the rows whose title or `props_text` (the stored values as words;
    no relations, so a linked row's title is not found through this one, §5.7) hold every word,
    NFKC and case folded. In Python over the database's rows (5,000 at most), not PGroonga: a
    part of a word matches, as the view's filter does."""
    found = await db.execute(
        select(WikiPage.id, WikiPage.props_text).where(
            WikiPage.parent_id == database_id, WikiPage.kind == "row"
        )
    )
    texts = {row_id: text_ for row_id, text_ in found.all()}
    out = []
    for row in rows:
        folded = ds.fold(f"{row.title}\n{texts.get(row.id) or ''}")
        if all(word in folded for word in words):
            out.append(row)
    return out


async def _select(
    db: AsyncSession,
    actor: User,
    record: WikiDatabase,
    *,
    sort: Sequence[Mapping[str, Any]],
    group: Mapping[str, Any] | None,
    date_range: Mapping[str, Any] | None,
    names: Mapping[str, str],
    tz: str | None = None,
    search: str | None = None,
    rollups: Iterable[str] = (),
) -> list[ds.Row]:
    """The rows that match, in order (WIKI.md §5.4: the server sorts and filters). M221: a
    relative date is counted from today in `tz` (Asia/Tokyo without one), and `search` keeps
    the rows whose title or text values (`props_text`) hold each of its words. M229: the
    `rollups` (those the query sorts, filters or calculates on) are worked out for every row
    first, as the actor reads them."""
    schema = record.schema_doc
    rows = await _rows(db, record.page_id)
    words = ds.search_words(search)
    if words:
        rows = await _search(db, record.page_id, rows, words)
    await _roll(db, actor, record.page_id, schema, rows, rollups, tz=tz, names=names)
    needed = _relation_props_in(schema, group)
    cells = (
        await _cells(db, actor, record.page_id, schema, [r.id for r in rows], needed)
        if needed
        else Cells()
    )
    ctx = _with_zone(cells.ctx(names, actor), tz)
    try:
        test = ds.compile_filter(schema, group, ctx)
        if test is not None:
            rows = [r for r in rows if test(r)]
        if date_range is not None:
            props = ds.props_by_id(schema)
            prop = props.get(date_range["prop_id"])
            if prop is None or prop["type"] not in ds.DATEISH:
                raise ds.InvalidView("The range needs a date property")
            # M231 (WIKI.md §34.3-12): a timeline's window may end on a second date.
            end_id = date_range.get("end_prop_id")
            end_prop = props.get(end_id) if end_id is not None else None
            if end_id is not None and (
                end_prop is None or end_prop["type"] not in ds.DATEISH or end_id == prop["id"]
            ):
                raise ds.InvalidView("The range ends on another date property")
            first = ds.day_of(date_range["start"])
            last = ds.day_of(date_range["end"])
            span = ds.in_range(
                prop, first, last, end_prop=end_prop, undated=bool(date_range.get("undated"))
            )
            rows = [r for r in rows if span(r)]
        return ds.sort_rows(rows, schema, sort, ctx)
    except ds.InvalidView as exc:
        raise invalid_view(str(exc)) from exc


def _grouping(
    record: WikiDatabase, view: Mapping[str, Any] | None, q: RowQuery | CsvExportIn
) -> tuple[dict[str, Any] | None, bool]:
    """(the group_by the answer uses, whether it is answered in groups) — M147. A client before
    M147 (`grouped` left out) gets the view's groups as an order, without hidden groups' rows."""
    if q.grouped is False:
        return None, False
    group: dict[str, Any] | None = (
        q.group_by.model_dump(mode="json")
        if q.grouped and q.group_by is not None
        else (view or {}).get("group_by")
    )
    view_type = (view or {}).get("type") or "table"
    if not group:
        return None, bool(q.grouped)
    try:
        ds.check_group(record.schema_doc, view_type, group)
    except ds.InvalidView as exc:
        if q.grouped:
            raise invalid_view(str(exc)) from exc
        return None, False  # a stale saved group (an older client): no order from it
    return group, bool(q.grouped)


# M156: an image's fragment (`#w=60&align=center`) may follow its id.
_FIRST_IMAGE = r"!\[[^\]\n]*\]\(attachment:([0-9a-fA-F-]{36})(?:#[^)\s]*)?\)"


_PAGE_COVERS = text(
    "SELECT p.id, a.id, a.thumbnail_key IS NOT NULL, a.width, a.height, p.cover_offset "
    "FROM wiki_pages p "
    "JOIN attachments a ON a.id = p.cover_attachment_id AND a.page_id = p.id "
    "AND a.status = 'attached' AND a.content_type LIKE 'image/%' "
    "WHERE p.id = ANY(CAST(:ids AS uuid[]))"
)
# M265: the current version of drive files that can be a picture (an image, or a file with a
# thumbnail: a PDF's first page, a video's frame), not in the trash.
_DRIVE_COVERS = text(
    "SELECT i.id, i.location_id, a.id, a.thumbnail_key IS NOT NULL, a.width, a.height, "
    "a.content_type "
    "FROM drive_items i "
    "JOIN drive_file_versions v ON v.id = i.current_version_id "
    "JOIN attachments a ON a.id = v.attachment_id AND a.status = 'attached' "
    "AND (a.thumbnail_key IS NOT NULL OR a.content_type LIKE 'image/%') "
    "WHERE i.id = ANY(CAST(:ids AS uuid[])) AND i.kind = 'file' AND i.trashed_at IS NULL"
)
# A link to a drive item (`<server>/d/<id>`, as the clients' permalink rules and the MCP tools
# read it): the id at the end of the link's path.
_DRIVE_LINK = re.compile(r"(?:^|/)d/([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})/?$")


def drive_link_id(value: Any) -> uuid.UUID | None:
    """M265: the drive item a url cell links to (`https://<host>/d/<id>`, or the path alone);
    None for any other value. The host is not checked: the id must be a drive item here that
    the reader can read."""
    if not isinstance(value, str):
        return None
    text_value = value.strip()
    if not text_value.startswith(("http://", "https://", "/d/")):
        return None
    found = _DRIVE_LINK.search(urlsplit(text_value).path)
    return uuid.UUID(found.group(1)) if found is not None else None


async def _drive_covers(
    db: AsyncSession, actor: User, rows: Sequence[ds.Row], prop_id: str | None
) -> dict[uuid.UUID, RowCover]:
    """M265 (WIKI.md §34.27): the picture of the drive file each row's url cell links to,
    when the reader can read that file (its location: the drive's own rule) and it has one
    (`offset` 0 for a document's page: its top shows; 50 for a photo or a video)."""
    linked = {
        row.id: item_id
        for row in rows
        if (item_id := drive_link_id((row.props or {}).get(prop_id or ""))) is not None
    }
    if not linked:
        return {}
    found = await db.execute(_DRIVE_COVERS, {"ids": list(set(linked.values()))})
    files = {item_id: rest for item_id, *rest in found.all()}
    readable: dict[uuid.UUID, bool] = {}
    for location_id in {rest[0] for rest in files.values()}:
        location = await db.get(DriveLocation, location_id)
        readable[location_id] = (
            location is not None and (await drive_access.access(db, actor, location)).can_read
        )
    out: dict[uuid.UUID, RowCover] = {}
    for row_id, item_id in linked.items():
        file = files.get(item_id)
        if file is None or not readable[file[0]]:
            continue
        _, attachment_id, thumbnail, width, height, content_type = file
        # A document's first page is cut at its top (its title), a photo or a video's frame in
        # the middle (as a body's image).
        media = str(content_type or "").startswith(("image/", "video/"))
        out[row_id] = RowCover(
            attachment_id=attachment_id,
            thumbnail=thumbnail,
            width=width,
            height=height,
            offset=50 if media else 0,
        )
    return out


async def _covers(
    db: AsyncSession,
    row_ids: Sequence[uuid.UUID],
    source: str = "body",
    *,
    actor: User,
    rows: Sequence[ds.Row] = (),
    files: Mapping[uuid.UUID, Mapping[str, list[FileRef]]] | None = None,
    prop_id: str | None = None,
) -> dict[uuid.UUID, RowCover]:
    """M147: each row's gallery picture, the first image of its body when that is an image
    attached to the row (an image of another page is not shown: it is not the row's).
    M157: `page_cover`: the row's page cover instead. M229: `files`: the first image of the
    files property `prop_id` (`files`: the rows' files as _file_refs gives them). M265: `link`:
    the drive file the url property `prop_id` links to."""
    if not row_ids or source == "none":
        return {}
    if source == "link":
        return await _drive_covers(db, actor, rows, prop_id)
    if source == "files":
        out: dict[uuid.UUID, RowCover] = {}
        for row in rows:
            image = next(
                (
                    f
                    for f in (files or {}).get(row.id, {}).get(prop_id or "", [])
                    if f.content_type.startswith("image/")
                ),
                None,
            )
            if image is not None:
                out[row.id] = RowCover(
                    attachment_id=image.id,
                    thumbnail=image.has_thumbnail,
                    width=image.width,
                    height=image.height,
                )
        return out
    if source == "page_cover":
        covers = await db.execute(_PAGE_COVERS, {"ids": list(row_ids)})
        return {
            row_id: RowCover(attachment_id=aid, thumbnail=thumb, width=w, height=h, offset=off)
            for row_id, aid, thumb, w, h, off in covers.all()
        }
    found = await db.execute(
        text(
            "SELECT p.id, a.id, a.thumbnail_key IS NOT NULL, a.width, a.height "
            "FROM wiki_pages p "
            "CROSS JOIN LATERAL (SELECT (regexp_match(p.body, :pattern))[1] AS ref) m "
            "JOIN attachments a ON a.id = CAST(m.ref AS uuid) AND a.page_id = p.id "
            "AND a.status = 'attached' AND a.content_type LIKE 'image/%' "
            "WHERE p.id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"ids": list(row_ids), "pattern": _FIRST_IMAGE},
    )
    return {
        row_id: RowCover(attachment_id=aid, thumbnail=thumb, width=w, height=h)
        for row_id, aid, thumb, w, h in found.all()
    }


async def query(db: AsyncSession, actor: User, database_id: uuid.UUID, q: RowQuery) -> RowQueryOut:
    _, record, _ = await _load_database(db, actor, database_id, "view")
    view = _view(record, q.view_id)
    sort = (
        [s.model_dump() for s in q.sort]
        if q.sort is not None
        else list((view or {}).get("sort") or [])
    )
    group = q.filter.model_dump(mode="json") if q.filter is not None else (view or {}).get("filter")
    names = await _names(db)
    # M221: the query's own calculations must fit (400); a saved one that no longer does (its
    # property gone or of another type) is skipped, as a stale group.
    if q.calcs is not None:
        try:
            ds.check_calcs(record.schema_doc, q.calcs)
        except ds.InvalidView as exc:
            raise invalid_view(str(exc)) from exc
    calcs = ds.live_calcs(
        record.schema_doc, q.calcs if q.calcs is not None else (view or {}).get("calcs")
    )
    matched = await _select(
        db,
        actor,
        record,
        sort=sort,
        group=group,
        date_range=q.range.model_dump() if q.range is not None else None,
        names=names,
        tz=q.tz,
        search=q.q,
        rollups=_rollups_in(record.schema_doc, sort, group, calcs),
    )
    group_by, grouped = _grouping(record, view, q)
    groups: list[RowGroup] | None = [] if grouped else None
    keys: list[str] = []
    # M221: the rows of each shown group (their calculations).
    members: dict[str, list[ds.Row]] = {}
    if group_by is not None:
        prop = ds.props_by_id(record.schema_doc)[group_by["prop_id"]]
        zone = ZoneInfo(q.tz or "UTC")
        ctx = ds.Ctx(names=names, actor_id=str(actor.id))
        if grouped:
            found = ds.group_rows(matched, prop, group_by, ctx, zone=zone)
            hidden = set(group_by.get("hidden") or ())
            groups = [
                RowGroup(key=k, count=found.counts[k], hidden=k in hidden) for k in found.order
            ]
            keys = [k for k, _ in found.entries]
            matched = [r for _, r in found.entries]
            if calcs:
                for k, row in found.entries:
                    members.setdefault(k, []).append(row)
        else:
            matched = ds.in_group_order(matched, prop, group_by, ctx, zone=zone)
    aggregates = None
    if calcs:
        aggregates = await _aggregates(db, actor, record, calcs, matched, members, groups, q.tz)
    start = _offset(q.cursor)
    page = matched[start : start + q.limit]
    unique = list(dict.fromkeys(r.id for r in page))
    by_id = {r.id: r for r in page}
    cells = await _cells(db, actor, record.page_id, record.schema_doc, unique)
    # M229: the page's other rollups, and its files.
    shown = list(by_id.values())
    await _roll(
        db,
        actor,
        record.page_id,
        record.schema_doc,
        shown,
        _rollup_ids(record.schema_doc),
        tz=q.tz,
        names=names,
    )
    files = await _file_refs(db, record.schema_doc, shown)
    source = q.cover or str((view or {}).get("cover") or "body")
    cover_prop = q.cover_prop_id if q.cover is not None else (view or {}).get("cover_prop_id")
    covers = (
        await _covers(db, unique, source, actor=actor, rows=shown, files=files, prop_id=cover_prop)
        if q.covers
        else {}
    )
    outs: dict[uuid.UUID, RowOut] = {}
    for row_id in unique:
        out = _row_out(by_id[row_id], record.page_id, cells, files)
        out.cover = covers.get(row_id)
        outs[row_id] = out
    rows = [outs[r.id] for r in page]
    more = start + q.limit < len(matched)
    return RowQueryOut(
        rows=rows,
        refs=_refs_for(outs.values(), cells),
        total=len(matched),
        next_cursor=f"o:{start + q.limit}" if more else None,
        schema_version=record.schema_version,
        groups=groups,
        row_groups=keys[start : start + q.limit] if grouped else None,
        aggregates=aggregates,
    )


async def _aggregates(
    db: AsyncSession,
    actor: User,
    record: WikiDatabase,
    calcs: Mapping[str, str],
    matched: Sequence[ds.Row],
    members: Mapping[str, Sequence[ds.Row]],
    groups: list[RowGroup] | None,
    tz: str | None,
) -> dict[str, Aggregate]:
    """M221 (WIKI.md §34.3-2): the calculations over every row of the answer (each once, a row
    of several groups too) and, grouped, over each shown group's rows (in `groups`). A relation
    counts only the linked rows the asker can read (§5.7, §34.2)."""
    schema = record.schema_doc
    props = ds.props_by_id(schema)
    unique = list({r.id: r for r in matched}.values())
    relations = {p for p in calcs if props[p]["type"] == "relation"}
    cells = (
        await _cells(db, actor, record.page_id, schema, [r.id for r in unique], relations)
        if relations
        else Cells()
    )
    ctx = cells.ctx({}, actor)
    ctx.zone = ZoneInfo(tz) if tz else None
    # Each row's values read once per property, for the answer's and its groups' calculations.
    memos: dict[str, ds.CellItems] = {prop_id: {} for prop_id in calcs}

    def over(rows: Sequence[ds.Row]) -> dict[str, Aggregate]:
        return {
            prop_id: Aggregate.model_validate(
                {
                    "fn": fn,
                    "value": ds.aggregate(props[prop_id], fn, rows, ctx, memos[prop_id]),
                }
            )
            for prop_id, fn in calcs.items()
        }

    for found in groups or []:
        if not found.hidden:
            found.aggregates = over(members.get(found.key, ()))
    return over(unique)


async def export_csv(
    db: AsyncSession, actor: User, database_id: uuid.UUID, q: CsvExportIn, locale: str
) -> tuple[bytes, str]:
    """(UTF-8 CSV with a BOM, file name): the rows the view shows, in its order — its sort,
    filter and groups (the rows of hidden groups left out, a row in several groups once, by its
    first shown group), with its columns (all properties in schema order without a view). What
    `q` gives replaces the saved view's (a change not saved yet). People by name, options by name,
    dates ISO 8601, relations by the titles the reader can read (WIKI.md §5.6). A text a
    spreadsheet would read as a formula gets a `'` in front (as the lending CSV, LENDING.md §18)."""
    page, record, _ = await _load_database(db, actor, database_id, "view")
    words = _CSV_WORDS.get(locale, _CSV_WORDS["ja"])
    view = _view(record, q.view_id) or next((v for v in record.views if ds.host_of(v) is None), {})
    names = await _names(db)
    sort = [s.model_dump() for s in q.sort] if q.sort is not None else view.get("sort") or []
    group = q.filter.model_dump(mode="json") if q.filter is not None else view.get("filter")
    rows = await _select(
        db,
        actor,
        record,
        sort=sort,
        group=group,
        date_range=None,
        names=names,
        tz=q.tz,
        search=q.q,
        rollups=_rollups_in(record.schema_doc, sort, group, {}),
    )
    # Review v0.1.84 #2: the groups the view hides are left out of the file as of the screen.
    # A given group_by is used (`grouped: true` with RowQuery); a stale saved one is skipped.
    if q.group_by is not None and q.grouped is None:
        q = q.model_copy(update={"grouped": True})
    group_by, _ = _grouping(record, view, q)
    if group_by is not None:
        rows = ds.in_group_order(
            rows,
            ds.props_by_id(record.schema_doc)[group_by["prop_id"]],
            group_by,
            ds.Ctx(names=names, actor_id=str(actor.id)),
            zone=ZoneInfo(q.tz or "UTC"),
        )
    props = record.schema_doc.get("properties", [])
    by_id = {p["id"]: p for p in props}
    columns: list[dict[str, Any]] = []
    listed = set()
    view_columns = (
        [c.model_dump() for c in q.columns] if q.columns is not None else view.get("columns") or []
    )
    for column in view_columns:
        prop = by_id.get(column["prop_id"])
        listed.add(column["prop_id"])
        if prop is not None and not column.get("hidden"):
            columns.append(prop)
    columns.extend(p for p in props if p["id"] not in listed)
    if not any(p["type"] == "title" for p in columns):
        columns.insert(0, by_id[ds.TITLE_ID])
    cells = await _cells(db, actor, record.page_id, record.schema_doc, [r.id for r in rows])
    ctx = cells.ctx(names, actor)
    # M229: rollups as the reader reads them; files by name.
    await _roll(
        db,
        actor,
        record.page_id,
        record.schema_doc,
        rows,
        [p["id"] for p in columns if p["type"] == ds.ROLLUP],
        tz=q.tz,
        names=names,
    )
    files = (
        await _file_refs(db, record.schema_doc, rows)
        if any(p["type"] == "files" for p in columns)
        else {}
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            csv_cell(p.get("name") or (words["title"] if p["type"] == "title" else p["id"]))
            for p in columns
        ]
    )
    for row in rows:
        line = []
        for prop in columns:
            if prop["type"] == "relation":
                line.append(csv_cell(ds.relation_text(prop["id"], row.id, ctx, words["hidden"])))
            elif prop["type"] == ds.ROLLUP:
                line.append(csv_cell(ds.rolled_text(prop, row.computed.get(prop["id"]))))
            elif prop["type"] == "files":
                names_ = [f.filename for f in files.get(row.id, {}).get(prop["id"], [])]
                line.append(csv_cell(", ".join(names_)))
            elif prop["type"] == "number":
                # A number as it is (-5 is a number, not a formula).
                line.append(ds.value_text(prop, ds.cell_value(prop, row), ctx))
            else:
                line.append(csv_cell(ds.value_text(prop, ds.cell_value(prop, row), ctx)))
        writer.writerow(line)
    name = pages._file_name(page)
    return ("\ufeff" + buffer.getvalue()).encode("utf-8"), f"{name}.csv"


async def candidates(
    db: AsyncSession,
    actor: User,
    database_id: uuid.UUID,
    prop_id: str,
    q: str,
    limit: int,
) -> list[RowRef]:
    """Rows a relation cell may link to: live rows of the linked database the actor can read
    (none when they cannot read it), titles containing `q`, those starting with it first."""
    _, record, _ = await _load_database(db, actor, database_id, "view")
    prop = ds.props_by_id(record.schema_doc).get(prop_id)
    if prop is None or prop["type"] != "relation":
        raise invalid_view("Not a relation property")
    target = (prop.get("relation") or {}).get("database_id")
    if not target:
        return []
    target_id = uuid.UUID(str(target))
    stmt = select(WikiPage.id, WikiPage.parent_id, WikiPage.title, WikiPage.icon).where(
        WikiPage.parent_id == target_id,
        WikiPage.kind == "row",
        WikiPage.deleted_at.is_(None),
        WikiPage.is_template.is_(False),
        access.readable_clause(actor, WikiPage.id),
    )
    words = " ".join(q.split())
    if words:
        like = pages._like(words)
        stmt = stmt.where(WikiPage.title.ilike(f"%{like}%", escape="\\")).order_by(
            WikiPage.title.ilike(f"{like}%", escape="\\").desc(),
            WikiPage.updated_at.desc(),
            WikiPage.id,
        )
    else:
        stmt = stmt.order_by(WikiPage.updated_at.desc(), WikiPage.id)
    rows = (await db.execute(stmt.limit(min(limit, MAX_CANDIDATES)))).all()
    return [RowRef(id=i, database_id=target_id, title=t, icon=c) for i, _, t, c in rows]


# --- rows ----------------------------------------------------------------------------------------


def _settable(prop: Mapping[str, Any] | None) -> bool:
    """A person sets it (M229: not a unique ID, which the server numbers, nor a rollup)."""
    if prop is None or prop["type"] in ds.SERVER_SET:
        return False
    return prop["type"] in ds.STORED or prop["type"] in ("title", "relation")


def _relation_targets(schema: Mapping[str, Any], keys: Iterable[str]) -> set[uuid.UUID]:
    props = ds.props_by_id(schema)
    out = set()
    for key in keys:
        cfg = (props.get(key) or {}).get("relation") or {}
        if props.get(key, {}).get("type") == "relation" and cfg.get("database_id"):
            out.add(uuid.UUID(str(cfg["database_id"])))
    return out


async def _check_links(
    db: AsyncSession, actor: User, target_db: uuid.UUID, raw: Any
) -> list[uuid.UUID]:
    """A relation value: live rows of `target_db` the actor can read, in order. Any other id
    (missing, in the trash, elsewhere or unreadable) is the same 422."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 200:
        raise invalid_value("A relation is a list of up to 200 row ids")
    try:
        ids = list(dict.fromkeys(uuid.UUID(str(v)) for v in raw))
    except ValueError as exc:
        raise invalid_value("Not a row id") from exc
    if not ids:
        return []
    readable, _ = await _visibility(db, actor, ids)
    if any(i not in readable or readable[i].database_id != target_db for i in ids):
        raise invalid_value("Link to rows of the related database that you can read")
    return ids


async def _write_links(
    db: AsyncSession,
    actor: User,
    database_id: uuid.UUID,
    prop: Mapping[str, Any],
    row_id: uuid.UUID,
    wanted: list[uuid.UUID],
) -> tuple[list[str], list[str]]:
    """Set a relation cell to `wanted` (rows the actor can read), keeping the links to rows they
    cannot read. Returns (before, after) as the ids the actor can see, for the version."""
    where = _storage(database_id, prop)
    if where is None:
        raise invalid_value("This relation's other side is gone")
    source_db, prop_id, forward = where
    current = (await _raw_links(db, database_id, prop, [row_id])).get(row_id, [])
    readable, _ = await _visibility(db, actor, current)
    before = [t for t in current if t in readable]
    removed = [t for t in before if t not in wanted]
    added = [t for t in wanted if t not in current]
    if forward:
        if removed:
            await db.execute(
                text(
                    "DELETE FROM wiki_relations WHERE src_page_id = :row AND prop_id = :prop "
                    "AND dst_page_id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"row": row_id, "prop": prop_id, "ids": removed},
            )
        kept_hidden = [t for t in current if t not in readable]
        order = [*wanted, *kept_hidden]
        for target in added:
            await db.execute(
                text(
                    "INSERT INTO wiki_relations (src_page_id, prop_id, dst_page_id, "
                    "src_database_id, position) VALUES (:row, :prop, :dst, :db, 0)"
                ),
                {"row": row_id, "prop": prop_id, "dst": target, "db": source_db},
            )
        if order:
            await db.execute(
                text(
                    "UPDATE wiki_relations r SET position = o.n FROM unnest(CAST(:ids AS uuid[])) "
                    "WITH ORDINALITY AS o(id, n) "
                    "WHERE r.src_page_id = :row AND r.prop_id = :prop AND r.dst_page_id = o.id"
                ),
                {"row": row_id, "prop": prop_id, "ids": order},
            )
    else:
        if removed:
            await db.execute(
                text(
                    "DELETE FROM wiki_relations WHERE dst_page_id = :row AND prop_id = :prop "
                    "AND src_database_id = :db AND src_page_id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"row": row_id, "prop": prop_id, "db": source_db, "ids": removed},
            )
        for source in added:
            await db.execute(
                text(
                    "INSERT INTO wiki_relations (src_page_id, prop_id, dst_page_id, "
                    "src_database_id, position) SELECT :src, CAST(:prop AS varchar), :row, :db, "
                    "coalesce(max(position), 0) + 1 FROM wiki_relations "
                    "WHERE src_page_id = :src AND prop_id = :prop"
                ),
                {"src": source, "prop": prop_id, "row": row_id, "db": source_db},
            )
    return [str(t) for t in before], [str(t) for t in wanted]


async def _apply_values(
    db: AsyncSession,
    actor: User,
    database_id: uuid.UUID,
    schema: Mapping[str, Any],
    row: WikiPage,
    values: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], set[uuid.UUID]]:
    """Validate and write the cells (title, stored values, relations). Returns (before, after)
    of the cells that changed and the other databases whose cells changed (two-way)."""
    props = ds.props_by_id(schema)
    known, _ = await _people(db)
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    touched: set[uuid.UUID] = set()
    stored = dict(row.props or {})
    for key, raw in values.items():
        prop = props.get(key)
        if prop is not None and (prop["type"] in ds.SERVER_SET or prop["type"] == ds.ROLLUP):
            raise invalid_value(f"{prop.get('name') or key}: worked out by the server")
        if not _settable(prop):
            raise invalid_value(f"No property {key} to set")
        assert prop is not None
        if prop["type"] == "title":
            if raw is not None and not isinstance(raw, str):
                raise invalid_value("A title is text")
            title = " ".join((raw or "").split())[:200]
            if title != row.title:
                before[key], after[key] = row.title, title
                row.title = title
            continue
        if prop["type"] == "relation":
            target = (prop.get("relation") or {}).get("database_id")
            if not target:
                raise invalid_value("This relation's database is gone")
            target_id = uuid.UUID(str(target))
            ids = await _check_links(db, actor, target_id, raw)
            old, new = await _write_links(db, actor, database_id, prop, row.id, ids)
            if old != new:
                before[key], after[key] = old, new
                if target_id != database_id:
                    touched.add(target_id)
            continue
        # M145: a row template may hold 「今日」 and 「自分」 (put in when a row is made from it).
        normalize = ds.normalize_template_value if row.is_template else ds.normalize_value
        try:
            value = normalize(prop, raw, known_users=known)
        except ds.InvalidValue as exc:
            raise invalid_value(f"{prop.get('name') or key}: {exc}") from exc
        if prop["type"] == "files":  # M229: the row's files or my uploads (attached now)
            await _check_files(db, actor, row, value or [])
        if stored.get(key) != value:
            before[key], after[key] = stored.get(key), value
            if value is None:
                stored.pop(key, None)
            else:
                stored[key] = value
    row.props = stored
    return before, after, touched


async def _props_text(db: AsyncSession, schema: Mapping[str, Any], props: Mapping[str, Any]) -> str:
    return ds.search_text(schema, props, await _names(db))


async def _row_with_refs(
    db: AsyncSession, actor: User, row: WikiPage, schema: Mapping[str, Any]
) -> RowWithRefs:
    assert row.parent_id is not None
    data = _as_row(row)
    cells = await _cells(db, actor, row.parent_id, schema, [row.id])
    # M229: its rollups (as the actor reads them) and files.
    await _roll(db, actor, row.parent_id, schema, [data], _rollup_ids(schema))
    out = _row_out(data, row.parent_id, cells, await _file_refs(db, schema, [data]))
    return RowWithRefs(row=out, refs=_refs_for([out], cells))


def _as_row(page: WikiPage) -> ds.Row:
    return ds.Row(
        page.id,
        page.title,
        page.icon,
        dict(page.props or {}),
        page.position,
        page.version,
        page.head_rev_id,
        page.created_at,
        page.created_by,
        page.updated_at,
        page.updated_by,
    )


async def _row_template(
    db: AsyncSession, database_id: uuid.UUID, template_id: uuid.UUID
) -> WikiPage | None:
    """A live row template of this database (M145), else None."""
    page = await access.load_page(db, template_id)
    if (
        page is None
        or page.is_deleted
        or not page.is_template
        or page.kind != "row"
        or page.parent_id != database_id
    ):
        return None
    return page


async def _template_values(
    db: AsyncSession,
    actor: User,
    database_id: uuid.UUID,
    schema: Mapping[str, Any],
    source: WikiPage,
    *,
    expand: bool,
    today: Any,
) -> dict[str, Any]:
    """A row's (a template's) cells to start another row with: its stored values (「今日」 and
    「自分」 put in when `expand`) and its relation cells as far as the actor can read them (the
    links they cannot read are not copied: they could not have made them)."""
    # M229: a unique ID is the new row's own (numbered when it is made).
    server_set = {p["id"] for p in schema.get("properties", []) if p["type"] in ds.SERVER_SET}
    values = {k: v for k, v in (source.props or {}).items() if k not in server_set}
    if expand:
        values = ds.expand_dynamic(values, today=today, me=str(actor.id))
    primary = [
        p
        for p in schema.get("properties", [])
        if p["type"] == "relation" and (p.get("relation") or {}).get("primary", True)
    ]
    if primary:
        cells = await _cells(
            db, actor, database_id, schema, [source.id], {p["id"] for p in primary}
        )
        for prop in primary:
            links = cells.links.get(prop["id"], {}).get(source.id)
            if links:
                values[prop["id"]] = [str(t) for t in links]
    return values


async def _copy_cell_files(
    db: AsyncSession,
    files: pages.FileStore | None,
    actor: User,
    schema: Mapping[str, Any],
    source: WikiPage,
    row: WikiPage,
    values: Mapping[str, Any],
) -> dict[str, Any]:
    """M229: the files cells taken from `source` (a template, a row copied) name the source's
    files: each gets its own copy for the new row (as the body's files, M145), so trashing one
    never takes the other's. Ids that are not the source's (my uploads given with the row) stay
    as they are; without a file store the source's are left out."""
    file_props = [p["id"] for p in schema.get("properties", []) if p["type"] == "files"]
    wanted = [
        found
        for prop_id in file_props
        for found in (_uuid(v) for v in values.get(prop_id) or [])
        if found is not None
    ]
    if not wanted:
        return dict(values)
    copies: dict[uuid.UUID, uuid.UUID] = {}
    dropped: set[uuid.UUID] = set()
    if files is not None:
        copies = await attachments.copy_page_files_in_tx(
            db,
            files.blobs,
            files.settings,
            actor.id,
            source_page_id=source.id,
            attachment_ids=wanted,
            page_id=row.id,
        )
    else:
        dropped = {a.id for a in await attachments.get_many(db, wanted) if a.page_id == source.id}
    out = dict(values)
    for prop_id in file_props:
        if out.get(prop_id):
            kept = [
                str(copies.get(found, found))
                for found in (_uuid(v) for v in out[prop_id])
                if found is not None and found not in dropped
            ]
            out[prop_id] = kept or None
    return out


async def _insert_row(
    db: AsyncSession,
    actor: User,
    database: WikiPage,
    record: WikiDatabase,
    *,
    title: str,
    icon: str | None,
    body: str,
    values: Mapping[str, Any],
    position: str,
    is_template: bool,
    client_save_id: uuid.UUID,
    files_from: WikiPage | None,
    files: pages.FileStore | None,
    notify: bool,
    values_from: WikiPage | None = None,
) -> tuple[WikiPage, set[uuid.UUID]]:
    """A new row (a template when `is_template`) with its first version; `files_from`: whose
    files the body refers to (copied, M145). Returns the row and the other databases whose
    cells changed (two-way relations). M229: `values_from` (the template or the row copied):
    its files cells' files are copied for the new row; a row (not a template) gets the next
    number of each unique ID (the database's record is locked FOR UPDATE)."""
    seq = await repo.next_seq(db)
    revision_id = uuid7()
    total, done_tasks = doc_body.count_tasks(body)
    row = WikiPage(
        id=uuid7(),
        parent_id=database.id,
        path=[*database.path, database.id],
        position=position,
        kind="row",
        title=title,
        icon=pages._clean_icon(icon),
        body=body,
        version=1,
        head_rev_id=revision_id,
        meta_seq=seq,
        vis_seq=seq,
        created_seq=seq,
        inherit_access=True,
        props={},
        props_text="",
        task_total=total,
        task_done=done_tasks,
        is_template=is_template,
        created_by=actor.id,
        updated_by=actor.id,
    )
    db.add(row)
    await db.flush()
    if files_from is not None:
        copies = await pages.copy_files(db, files, actor, source=files_from, target=row)
        row.body = pages.rewrite_files(row.body, copies)
    db.add(
        WikiPageRevision(
            id=revision_id,
            page_id=row.id,
            version=1,
            kind="create",
            author_id=actor.id,
            title=row.title,
            body=row.body,
            client_save_id=client_save_id,
            lines_added=len(row.body.split("\n")) if row.body else 0,
        )
    )
    await db.flush()
    await access.recompute_subtree(db, row.id)
    if values_from is not None:
        values = await _copy_cell_files(
            db, files, actor, record.schema_doc, values_from, row, values
        )
    _, _, touched = await _apply_values(db, actor, database.id, record.schema_doc, row, values)
    if not is_template:  # M229: the next numbers (never given twice)
        numbered = dict(row.props or {})
        schema = ds.take_numbers(record.schema_doc, numbered)
        if schema is not None:
            row.props = numbered
            record.schema_doc = schema
    row.props_text = await _props_text(db, record.schema_doc, row.props or {})
    await db.flush()
    await pages._after_body_change(
        db, actor, row, before="", revision_id=revision_id, notify=notify
    )
    await follows.auto_follow(db, actor, row.id)  # M228 (U8): I made it
    return row, touched


async def _existing_row(
    db: AsyncSession, actor: User, client_save_id: uuid.UUID
) -> RowWithRefs | None:
    done = await repo.revision_by_save_id(db, actor.id, client_save_id)
    if done is None:
        return None
    if done.kind != "create":
        raise conflict("idempotency_conflict", "client_save_id was already used")
    row, _ = await _load_row(db, actor, done.page_id, "view")
    assert row.parent_id is not None
    schema = (await _record(db, row.parent_id)).schema_doc
    return await _row_with_refs(db, actor, row, schema)


async def create_row(
    db: AsyncSession,
    actor: User,
    database_id: uuid.UUID,
    data: RowCreate,
    *,
    files: pages.FileStore | None = None,
) -> tuple[RowWithRefs, bool]:
    """A new row at the end (edit). A retry with the same client_save_id returns the first.
    M145 (WIKI.md §22.3): from `template_id`, else (not `blank`, not a template) from the
    database's default template; the given values win over the template's."""
    await access.lock_tree(db)
    existing = await _existing_row(db, actor, data.client_save_id)
    if existing is not None:
        return existing, False
    page, _, _ = await _load_database(db, actor, database_id, "edit")
    current = await _record(db, page.id)
    template: WikiPage | None = None
    if data.template_id is not None:
        template = await _row_template(db, page.id, data.template_id)
        if template is None:
            raise not_found("template_not_found", "Template not found")
    elif not data.blank and not data.is_template and current.default_template_id is not None:
        template = await _row_template(db, page.id, current.default_template_id)
    now = utcnow().astimezone(ZoneInfo(data.tz or "UTC"))
    values: dict[str, Any] = {}
    title, icon, body = data.title, data.icon, data.body
    expand = not data.is_template
    if template is not None:
        values = await _template_values(
            db, actor, page.id, current.schema_doc, template, expand=expand, today=now.date()
        )
        ctx = pages.template_context(actor, tz=data.tz, parent=page)
        if not title:
            title = pages.expand_title(template.title, ctx) if expand else template.title
        if "icon" not in data.model_fields_set:
            icon = template.icon
        if body is None:
            body = tpl.expand(template.body, ctx, title=False) if expand else template.body
    values.update(data.props)
    targets = _relation_targets(current.schema_doc, values)
    record = (await _lock_for_new_row(db, page.id, targets))[page.id]
    if await _row_count(db, page.id, templates_too=True) >= ds.MAX_ROWS:
        raise conflict("wiki_too_many_rows", f"A database holds at most {ds.MAX_ROWS} rows")
    last = await db.scalar(
        select(func.max(WikiPage.position)).where(
            WikiPage.parent_id == page.id, WikiPage.kind == "row"
        )
    )
    row, touched = await _insert_row(
        db,
        actor,
        page,
        record,
        title=title,
        icon=icon,
        body=pages.clean_body(body or ""),
        values=values,
        position=ordering.key_between(last, None),
        is_template=data.is_template,
        client_save_id=data.client_save_id,
        files_from=template if template is not None and data.body is None else None,
        files=files,
        notify=True,
        values_from=template,
    )
    await events.emit_rows_changed(db, {page.id, *touched})
    out = await _row_with_refs(db, actor, row, record.schema_doc)
    await db.commit()
    return out, True


async def duplicate_row(
    db: AsyncSession,
    actor: User,
    source: WikiPage,
    *,
    as_template: bool,
    title: str,
    client_save_id: uuid.UUID,
    files: pages.FileStore | None,
) -> RowWithRefs:
    """M145 (WIKI.md §22.3): a copy of a row just after it in its database (edit): title, icon,
    body, files, values and the relation links the actor can read. A row made from a template's
    copy gets 「今日」 and 「自分」 put in; a template keeps them."""
    assert source.parent_id is not None
    page, _, _ = await _load_database(db, actor, source.parent_id, "edit")
    current = await _record(db, page.id)
    values = await _template_values(
        db,
        actor,
        page.id,
        current.schema_doc,
        source,
        expand=source.is_template and not as_template,
        today=utcnow().date(),
    )
    targets = _relation_targets(current.schema_doc, values)
    record = (await _lock_for_new_row(db, page.id, targets))[page.id]
    if await _row_count(db, page.id, templates_too=True) >= ds.MAX_ROWS:
        raise conflict("wiki_too_many_rows", f"A database holds at most {ds.MAX_ROWS} rows")
    after = await db.scalar(
        select(func.min(WikiPage.position)).where(
            WikiPage.parent_id == page.id,
            WikiPage.kind == "row",
            WikiPage.position > source.position,
        )
    )
    row, touched = await _insert_row(
        db,
        actor,
        page,
        record,
        title=title,
        icon=source.icon,
        body=source.body,
        values=values,
        position=ordering.key_between(source.position, after),
        is_template=as_template,
        client_save_id=client_save_id,
        files_from=source,
        files=files,
        notify=False,
        values_from=source,
    )
    await events.emit_rows_changed(db, {page.id, *touched})
    out = await _row_with_refs(db, actor, row, record.schema_doc)
    await db.commit()
    return out


async def set_default_template(
    db: AsyncSession, actor: User, database_id: uuid.UUID, data: DefaultTemplateIn
) -> DatabaseOut:
    """M145: the row template 「新規」 starts from (edit; null: none). 404 template_not_found
    for one that is not a live row template of this database."""
    page, _, rank = await _load_database(db, actor, database_id, "edit")
    access.refuse_locked(page)  # M157: a locked database's settings stay
    record = (await _lock_records(db, [page.id], share=False))[page.id]
    if data.template_id is not None and await _row_template(db, page.id, data.template_id) is None:
        raise not_found("template_not_found", "Template not found")
    if record.default_template_id != data.template_id:
        record.default_template_id = data.template_id
        await db.flush()
        await events.emit_rows_changed(db, [page.id])
    out = await _database_out(db, actor, record, rank)
    await db.commit()
    return out


async def get_row(db: AsyncSession, actor: User, row_id: uuid.UUID) -> RowDetailOut:
    row, _ = await _load_row(db, actor, row_id, "view")
    assert row.parent_id is not None
    page, record, rank = await _load_database(db, actor, row.parent_id, "view")
    detail = await _row_with_refs(db, actor, row, record.schema_doc)
    return RowDetailOut(
        row=detail.row,
        database=await _database_out(db, actor, record, rank),
        database_title=page.title,
        refs=detail.refs,
        referenced_by=await _referenced_by(db, actor, row.id),
    )


async def _referenced_by(db: AsyncSession, actor: User, row_id: uuid.UUID) -> list[ReferencedBy]:
    """Readable rows linking here through one-way relations (two-way ones are the reverse
    property's cells)."""
    rows = (
        await db.execute(
            text(
                "SELECT src_database_id, prop_id, src_page_id FROM wiki_relations "
                "WHERE dst_page_id = :row ORDER BY src_database_id, prop_id, seq"
            ),
            {"row": row_id},
        )
    ).all()
    if not rows:
        return []
    readable, _ = await _visibility(db, actor, [r[2] for r in rows])
    grouped: dict[tuple[uuid.UUID, str], list[RowRef]] = defaultdict(list)
    for source_db, prop_id, src in rows:
        if src in readable:
            grouped[(source_db, prop_id)].append(readable[src])
    out: list[ReferencedBy] = []
    for (source_db, prop_id), refs in grouped.items():
        source = await db.get(WikiPage, source_db)
        record = await db.get(WikiDatabase, source_db)
        if source is None or record is None:
            continue
        prop = ds.props_by_id(record.schema_doc).get(prop_id)
        if prop is None or (prop.get("relation") or {}).get("pair_id"):
            continue
        out.append(
            ReferencedBy(
                database_id=source_db,
                database_title=source.title,
                prop_id=prop_id,
                prop_name=prop.get("name", ""),
                rows=refs,
            )
        )
    return out


async def update_props(
    db: AsyncSession, actor: User, row_id: uuid.UUID, data: RowPropsUpdate
) -> RowWithRefs:
    """Replace the given cells; the last write wins per cell (WIKI.md §5.3). A change is a
    version of kind props (the before and after of the cells, relations as the ids the writer
    could see). A retry of the same client_op_id changes nothing again."""
    row, _ = await _load_row(db, actor, row_id, "edit")
    database_id = row.parent_id
    assert database_id is not None
    done = await repo.revision_by_save_id(db, actor.id, data.client_op_id)
    if done is not None:
        if done.page_id != row.id:
            raise conflict("idempotency_conflict", "client_op_id was already used for another row")
        out = await _row_with_refs(db, actor, row, (await _record(db, database_id)).schema_doc)
        await db.commit()
        return out
    targets = _relation_targets((await _record(db, database_id)).schema_doc, data.set)
    record = (await _lock_records(db, {database_id, *targets}, share=True)).get(database_id)
    if record is None:
        raise access.page_not_found()
    locked = await access.load_page(db, row.id, lock=True)
    if locked is None or locked.is_deleted:
        raise access.page_not_found()
    row = locked
    # M157 (WIKI.md §33): a locked row keeps its values; a locked database's rows do not (Notion).
    access.refuse_locked(row)
    before, after, touched = await _apply_values(
        db, actor, database_id, record.schema_doc, row, data.set
    )
    if before or after:
        row.props_text = await _props_text(db, record.schema_doc, row.props or {})
        row.version += 1
        row.updated_by = actor.id
        row.updated_at = utcnow()
        db.add(
            WikiPageRevision(
                id=uuid7(),
                page_id=row.id,
                version=None,
                kind="props",
                parent_rev_id=row.head_rev_id,
                author_id=actor.id,
                title=row.title,
                body=row.body,
                props={"before": before, "after": after},
                client_save_id=data.client_op_id,
            )
        )
        await db.flush()
        if "title" in after:
            touched |= await repo.linked_databases(db, row.id)
        await events.emit_rows_changed(db, {database_id, *touched})
        await events.emit_page_updated(db, row, "props")
    out = await _row_with_refs(db, actor, row, record.schema_doc)
    await db.commit()
    return out


async def move_row(db: AsyncSession, actor: User, row_id: uuid.UUID, data: RowMove) -> RowWithRefs:
    """M147 (WIKI.md §22.4): a board's drag in one write (edit): the cells of `set` (a version
    of kind props, as PATCH …/props) and the row's place just after `after_id` / before
    `before_id` in the database's own row order (a new fractional key between the neighbours, so
    one row is written). 400 wiki_invalid_move for a neighbour that is not a live row of the same
    database. A retry of the same client_op_id changes no cell again (the place is set again,
    which keeps it)."""
    row, _ = await _load_row(db, actor, row_id, "edit")
    database_id = row.parent_id
    assert database_id is not None
    if row.is_template:
        raise bad_request("wiki_invalid_move", "A row template has no place among the rows")
    targets = _relation_targets((await _record(db, database_id)).schema_doc, data.set)
    placing = data.after_id is not None or data.before_id is not None
    # FOR UPDATE on the database when placing (two drags into one gap never take one key), FOR
    # SHARE on it and the linked databases for the cells (as PATCH …/props).
    records = await _lock_records(db, {database_id, *targets}, share=not placing)
    record = records.get(database_id)
    if record is None:
        raise access.page_not_found()
    locked = await access.load_page(db, row.id, lock=True)
    if locked is None or locked.is_deleted:
        raise access.page_not_found()
    row = locked
    access.refuse_locked(row)  # M157: a locked row neither changes nor moves
    changed: set[uuid.UUID] = set()
    done = await repo.revision_by_save_id(db, actor.id, data.client_op_id) if data.set else None
    if done is not None and done.page_id != row.id:
        raise conflict("idempotency_conflict", "client_op_id was already used for another row")
    if data.set and done is None:
        before, after, touched = await _apply_values(
            db, actor, database_id, record.schema_doc, row, data.set
        )
        if before or after:
            row.props_text = await _props_text(db, record.schema_doc, row.props or {})
            row.version += 1
            row.updated_by = actor.id
            row.updated_at = utcnow()
            db.add(
                WikiPageRevision(
                    id=uuid7(),
                    page_id=row.id,
                    version=None,
                    kind="props",
                    parent_rev_id=row.head_rev_id,
                    author_id=actor.id,
                    title=row.title,
                    body=row.body,
                    props={"before": before, "after": after},
                    client_save_id=data.client_op_id,
                )
            )
            changed |= {database_id, *touched}
            await db.flush()
            if "title" in after:
                changed |= await repo.linked_databases(db, row.id)
            await events.emit_page_updated(db, row, "props")
    if placing:
        position = await _place_between(db, row, data)
        if position != row.position:
            row.position = position
            changed.add(database_id)
    await db.flush()
    if changed:
        await events.emit_rows_changed(db, changed)
    out = await _row_with_refs(db, actor, row, record.schema_doc)
    await db.commit()
    return out


async def _place_between(db: AsyncSession, row: WikiPage, data: RowMove) -> str:
    """The key that puts `row` just after `after_id` (or before `before_id`) among its database's
    rows (every row there, in the trash and templates too, bounds the gap)."""
    anchor_id = data.after_id if data.after_id is not None else data.before_id
    assert anchor_id is not None
    if anchor_id == row.id:
        return row.position
    anchor = await db.get(WikiPage, anchor_id)
    if (
        anchor is None
        or anchor.kind != "row"
        or anchor.parent_id != row.parent_id
        or anchor.deleted_at is not None
        or anchor.is_template
    ):
        raise bad_request("wiki_invalid_move", "Place a row next to a row of its database")
    siblings = (WikiPage.parent_id == row.parent_id, WikiPage.kind == "row", WikiPage.id != row.id)
    if data.after_id is not None:
        upper = await db.scalar(
            select(func.min(WikiPage.position)).where(
                *siblings, WikiPage.position > anchor.position
            )
        )
        return ordering.key_between(anchor.position, upper)
    lower = await db.scalar(
        select(func.max(WikiPage.position)).where(*siblings, WikiPage.position < anchor.position)
    )
    return ordering.key_between(lower, anchor.position)


# --- schema changes ------------------------------------------------------------------------------


class _Change:
    """One PATCH /schema: the schemas it changes (this database and, for two-way relations,
    others), the rows it rewrote and what to tell."""

    def __init__(self, db: AsyncSession, actor: User, records: dict[uuid.UUID, WikiDatabase]):
        self.db = db
        self.actor = actor
        self.records = records
        self.schemas = {k: copy.deepcopy(v.schema_doc) for k, v in records.items()}
        self.views = {k: copy.deepcopy(v.views) for k, v in records.items()}
        self.changed: set[uuid.UUID] = set()

    def props(self, database_id: uuid.UUID) -> list[dict[str, Any]]:
        return self.schemas[database_id]["properties"]  # type: ignore[no-any-return]

    def find(self, database_id: uuid.UUID, prop_id: str) -> dict[str, Any]:
        for prop in self.props(database_id):
            if prop["id"] == prop_id:
                return prop
        raise bad_request("wiki_property_not_found", "No such property")

    def ids(self, database_id: uuid.UUID) -> set[str]:
        return {p["id"] for p in self.props(database_id)}


def _clean_name(name: str | None) -> str:
    return " ".join((name or "").split())[:100]


def _options(
    given: Sequence[Any], old: Sequence[Mapping[str, Any]] = (), *, status: bool = False
) -> list[dict[str, Any]]:
    """The options as given (a known id keeps it). M229, a status: each in its group (a known
    option without one keeps its own, a new one goes to todo), in the groups' order."""
    if len(given) > ds.MAX_OPTIONS:
        raise bad_request("wiki_too_many_options", f"At most {ds.MAX_OPTIONS} options")
    known = {o["id"]: o for o in old}
    out: list[dict[str, Any]] = []
    for option in given:
        oid = option.id if option.id in known else None
        made = {
            "id": oid or ds.new_id([o["id"] for o in out] + list(known)),
            "name": option.name,
            "color": option.color,
        }
        if status:
            made["group"] = option.group or (known.get(oid) or {}).get("group") or "todo"
        out.append(made)
    if len({o["id"] for o in out}) != len(out):
        raise bad_request("validation_error", "Each option once")
    return ds.status_options(out) if status else out


def _status_defaults() -> list[dict[str, Any]]:
    """A new status's options: 未着手 / 進行中 / 完了, one in each group (Notion's)."""
    out: list[dict[str, Any]] = []
    for name, color, group in ds.DEFAULT_STATUS_OPTIONS:
        out.append(
            {"id": ds.new_id(o["id"] for o in out), "name": name, "color": color, "group": group}
        )
    return out


async def _rollup_config(
    change: "_Change", database_id: uuid.UUID, rollup: RollupIn | None
) -> dict[str, Any]:
    """M229: a rollup's settings, checked: a relation property of this database (as the change
    has it), a property of its database that the person can read, and a function that fits."""
    if rollup is None:
        raise bad_request("validation_error", "A rollup property needs `rollup`")
    relation = next(
        (p for p in change.props(database_id) if p["id"] == rollup.relation_prop_id), None
    )
    if relation is None or relation["type"] != "relation":
        raise invalid_view("A rollup reads a relation property of this database")
    target_id = _uuid((relation.get("relation") or {}).get("database_id"))
    target = await _readable_record(change.db, change.actor, target_id) if target_id else None
    if target is None or target_id is None:
        raise invalid_view("A rollup reads a database you can read")
    schema = change.schemas.get(target_id) or target.schema_doc
    target_prop = ds.props_by_id(schema).get(rollup.target_prop_id)
    if target_prop is None or not ds.rollup_fits(target_prop, rollup.fn):
        raise invalid_view(f"{rollup.fn} does not read that property")
    return {
        "relation_prop_id": rollup.relation_prop_id,
        "target_prop_id": rollup.target_prop_id,
        "fn": rollup.fn,
    }


async def _number_all(change: "_Change", database_id: uuid.UUID, prop: dict[str, Any]) -> None:
    """M229: a new unique ID numbers the rows there are (in the trash too; not the templates),
    oldest first; their search text gets it."""
    rows = [r for r in await _rows(change.db, database_id, trashed_too=True)]
    templates = set(
        (
            await change.db.execute(
                select(WikiPage.id).where(
                    WikiPage.parent_id == database_id, WikiPage.is_template.is_(True)
                )
            )
        )
        .scalars()
        .all()
    )
    schema = change.schemas[database_id]
    changed = ds.number_rows(schema, prop["id"], [r for r in rows if r.id not in templates])
    await _write_rows(change.db, schema, changed)


async def _relation_target(
    change: _Change, database_id: uuid.UUID, relation: RelationIn | None
) -> uuid.UUID:
    """The database a new relation points to: one the actor can read (full for two-way, as it
    gets a property too)."""
    if relation is None:
        raise bad_request("validation_error", "A relation property needs `relation`")
    level = "full" if relation.two_way else "view"
    target, _ = await access.require_level(change.db, change.actor, relation.database_id, level)
    if target.kind != "database" or target.id not in change.records:
        raise access.page_not_found()
    return target.id


def _place(props: list[dict[str, Any]], prop: dict[str, Any], after_id: str | None) -> None:
    if after_id is not None:
        for index, existing in enumerate(props):
            if existing["id"] == after_id:
                props.insert(index + 1, prop)
                return
    props.append(prop)


def _check_count(change: _Change, database_id: uuid.UUID, adding: int = 1) -> None:
    if len(change.props(database_id)) + adding > ds.MAX_PROPERTIES:
        raise conflict("wiki_too_many_properties", f"At most {ds.MAX_PROPERTIES} properties")


def _link_relation(
    change: _Change,
    database_id: uuid.UUID,
    prop: dict[str, Any],
    target: uuid.UUID,
    relation: RelationIn,
) -> None:
    prop["relation"] = {"database_id": str(target), "pair_id": None, "primary": True}
    if relation.two_way:
        _check_count(change, target)
        taken = change.ids(target) | ({prop["id"]} if target == database_id else set())
        pair = {
            "id": ds.new_id(taken),
            "name": _clean_name(relation.pair_name),
            "type": "relation",
            "relation": {"database_id": str(database_id), "pair_id": prop["id"], "primary": False},
        }
        prop["relation"]["pair_id"] = pair["id"]
        change.props(target).append(pair)
        change.changed.add(target)


async def _unlink_relation(change: _Change, database_id: uuid.UUID, prop: dict[str, Any]) -> None:
    """A relation property goes (deleted or retyped): its links go with it; a two-way pair's
    reverse property goes too, or (deleting the reverse side) the source becomes one-way."""
    cfg = prop.get("relation") or {}
    other = uuid.UUID(str(cfg["database_id"])) if cfg.get("database_id") else None
    pair_id = cfg.get("pair_id")
    if cfg.get("primary", True):
        await change.db.execute(
            text("DELETE FROM wiki_relations WHERE src_database_id = :db AND prop_id = :prop"),
            {"db": database_id, "prop": prop["id"]},
        )
        if other is not None and pair_id and other in change.records:
            if other != database_id and await access.level_of(change.db, change.actor, other) < 3:
                raise conflict(
                    "wiki_relation_pair_restricted",
                    "The other side of this relation is in a database you cannot manage",
                )
            change.schemas[other]["properties"] = [
                p for p in change.props(other) if p["id"] != pair_id
            ]
            _forget_in_views(change.views[other], pair_id)
            change.changed.add(other)
    elif other is not None and pair_id and other in change.records:
        for source in change.props(other):
            if source["id"] == pair_id:
                source["relation"]["pair_id"] = None
                change.changed.add(other)


def _set_status(change: _Change, database_id: uuid.UUID, prop: dict[str, Any], on: bool) -> None:
    """M229: a select becomes a status (its options go to 未着手, in their order; one without
    options gets 未着手 / 進行中 / 完了) or a plain select again (the groups go, and the filters
    and groups of the views on them)."""
    if on:
        prop["status"] = True
        prop["options"] = ds.status_options(prop.get("options", [])) or _status_defaults()
        return
    prop.pop("status", None)
    prop["options"] = [{k: v for k, v in o.items() if k != "group"} for o in prop["options"]]
    for view in change.views[database_id]:
        ds.prune_conditions(
            view.get("filter"),
            lambda c: c["prop_id"] == prop["id"] and c.get("op") in ("group_is", "group_is_not"),
        )
        grouping = view.get("group_by") or {}
        if grouping.get("prop_id") == prop["id"] and grouping.get("status_group"):
            view["group_by"] = {**grouping, "status_group": False, "hidden": []}


def _rollup_changed(change: _Change, database_id: uuid.UUID, prop: dict[str, Any]) -> None:
    """M229: a rollup now reads as something else (a number, a date, text): the views' filters
    on it go, and the calculations it no longer takes."""
    for view in change.views[database_id]:
        ds.prune_conditions(view.get("filter"), lambda c: c["prop_id"] == prop["id"])
        calcs = view.get("calcs") or {}
        if prop["id"] in calcs and calcs[prop["id"]] not in ds.calcs_of(prop):
            view["calcs"] = {k: v for k, v in calcs.items() if k != prop["id"]}


def _forget_in_views(views: list[dict[str, Any]], prop_id: str, *, keep_sort: bool = False) -> None:
    for view in views:
        view["columns"] = [c for c in view.get("columns") or [] if c["prop_id"] != prop_id]
        if not keep_sort:
            view["sort"] = [s for s in view.get("sort") or [] if s["prop_id"] != prop_id]
        ds.prune_conditions(view.get("filter"), lambda c: c["prop_id"] == prop_id)
        if view.get("date_prop_id") == prop_id:
            view["date_prop_id"] = None
        if view.get("end_prop_id") == prop_id:  # M231: the timeline ends on its start's end
            view["end_prop_id"] = None
        if view.get("arrows_by") == prop_id:  # M231: no arrows
            view["arrows_by"] = None
        if (view.get("group_by") or {}).get("prop_id") == prop_id:
            view["group_by"] = None  # M147: a board then asks for another property
        if prop_id in (view.get("calcs") or {}):  # M221
            view["calcs"] = {k: v for k, v in view["calcs"].items() if k != prop_id}
        if view.get("cover_prop_id") == prop_id:  # M229
            view["cover"], view["cover_prop_id"] = "body", None


async def _legacy(db: AsyncSession, rows: Iterable[tuple[uuid.UUID, str, str, Any]]) -> None:
    items = [
        {"id": uuid7(), "page_id": r, "prop_id": p, "prop_type": t, "value": v}
        for r, p, t, v in rows
    ]
    if items:
        await db.execute(insert(WikiPropLegacy), items)


async def _write_rows(db: AsyncSession, schema: Mapping[str, Any], rows: Sequence[ds.Row]) -> None:
    """Rows whose values a schema change rewrote, with their search text."""
    if not rows:
        return
    names = await _names(db)
    await db.execute(
        text(
            "UPDATE wiki_pages SET props = CAST(:props AS jsonb), props_text = :props_text "
            "WHERE id = :id"
        ),
        [
            {
                "id": r.id,
                "props": _json(r.props),
                "props_text": ds.search_text(schema, r.props, names),
            }
            for r in rows
        ],
    )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


async def _retype(
    change: _Change,
    database_id: uuid.UUID,
    prop: dict[str, Any],
    new_type: str,
    number_format: str | None,
    relation: RelationIn | None,
    extra: Mapping[str, Any] | None = None,
) -> None:
    """`extra`: the new type's settings (M229: a rollup's, a unique ID's)."""
    db = change.db
    if prop["type"] == "title":
        raise bad_request("wiki_title_property", "The title property keeps its type")
    if prop["type"] == new_type and new_type != "relation":
        if number_format is not None and new_type == "number":
            prop["number_format"] = number_format
        return
    old = copy.deepcopy(prop)
    target = None
    if new_type == "relation":
        target = await _relation_target(change, database_id, relation)
    if old["type"] == "relation":
        await _unlink_relation(change, database_id, old)
    new: dict[str, Any] = {"id": prop["id"], "name": prop.get("name", ""), "type": new_type}
    new.update(extra or {})
    if new_type == "number":
        new["number_format"] = number_format or "number"
    rows = await _rows(db, database_id, trashed_too=True)
    names = await _names(db)
    _, people = await _people(db)
    conversion = ds.Conversion(old=old, new=new, ctx=ds.Ctx(names=names), people=people)
    values = {r.id: ds.cell_value(old, r) for r in rows}
    conversion.prepare(values.values())
    for option in new.get("options", []):  # M229: a status's groups stay with the status
        option.pop("group", None)
    legacy = await db.execute(
        select(WikiPropLegacy)
        .where(
            WikiPropLegacy.page_id.in_([r.id for r in rows]),
            WikiPropLegacy.prop_id == prop["id"],
            WikiPropLegacy.prop_type == new_type,
        )
        .order_by(WikiPropLegacy.created_at)
    )
    earlier = {item.page_id: item for item in legacy.scalars().all()}
    lost: list[tuple[uuid.UUID, str, str, Any]] = []
    restored: list[uuid.UUID] = []
    changed_rows: list[ds.Row] = []
    for row in rows:
        value, dropped = conversion.convert(values[row.id])
        if dropped and old["type"] != "relation" and old["type"] not in ds.COMPUTED:
            lost.append((row.id, prop["id"], old["type"], values[row.id]))
        if (
            value is None
            and row.id in earlier
            and new_type in ds.STORED
            and new_type not in ds.SERVER_SET  # M229: a unique ID is numbered again
        ):
            value = earlier[row.id].value
            restored.append(earlier[row.id].id)
        props = dict(row.props or {})
        props.pop(prop["id"], None)
        if value is not None and new_type in ds.STORED:
            props[prop["id"]] = value
        if props != (row.props or {}):
            row.props = props
            changed_rows.append(row)
    prop.clear()
    prop.update(new)
    if target is not None:
        assert relation is not None
        _link_relation(change, database_id, prop, target, relation)
    await _legacy(db, lost)
    if restored:
        await db.execute(
            text("DELETE FROM wiki_props_legacy WHERE id = ANY(CAST(:ids AS uuid[]))"),
            {"ids": restored},
        )
    await _write_rows(db, change.schemas[database_id], changed_rows)
    for view in change.views[database_id]:
        ds.prune_conditions(view.get("filter"), lambda c: c["prop_id"] == prop["id"])
        calcs = view.get("calcs") or {}
        if prop["id"] in calcs and calcs[prop["id"]] not in ds.calcs_of(prop):  # M221
            view["calcs"] = {k: v for k, v in calcs.items() if k != prop["id"]}
        if new_type in ds.UNSORTABLE:
            view["sort"] = [s for s in view.get("sort") or [] if s["prop_id"] != prop["id"]]
        if view.get("cover_prop_id") == prop["id"] and new_type != ds.COVER_PROP_TYPES.get(
            view.get("cover") or ""
        ):  # M229, M265
            view["cover"], view["cover_prop_id"] = "body", None
        if view.get("date_prop_id") == prop["id"] and new_type not in ds.DATEISH:
            view["date_prop_id"] = None
        if view.get("end_prop_id") == prop["id"] and new_type not in ds.DATEISH:  # M231
            view["end_prop_id"] = None
        if view.get("arrows_by") == prop["id"] and not ds.arrows_fit(prop, str(database_id)):
            view["arrows_by"] = None  # M231: not a relation to the database itself any more
        grouping = view.get("group_by") or {}
        if grouping.get("prop_id") == prop["id"]:
            if not ds.fits_group(view.get("type") or "table", prop):
                view["group_by"] = None
            else:  # the old type's group keys (and a date's unit) mean nothing now
                view["group_by"] = {
                    **grouping,
                    "hidden": [],
                    "date_unit": grouping.get("date_unit") if new_type in ds.DATEISH else None,
                    "status_group": False,
                }


async def _delete(change: _Change, database_id: uuid.UUID, prop: dict[str, Any]) -> None:
    db = change.db
    if prop["type"] == "title":
        raise bad_request("wiki_title_property", "The title property cannot be deleted")
    if prop["type"] == "relation":
        await _unlink_relation(change, database_id, prop)
    elif prop["type"] in ds.STORED:
        rows = await _rows(db, database_id, trashed_too=True)
        holding = [r for r in rows if (r.props or {}).get(prop["id"]) is not None]
        await _legacy(db, [(r.id, prop["id"], prop["type"], r.props[prop["id"]]) for r in holding])
        for row in holding:
            row.props = {k: v for k, v in row.props.items() if k != prop["id"]}
        change.schemas[database_id]["properties"] = [
            p for p in change.props(database_id) if p["id"] != prop["id"]
        ]
        await _write_rows(db, change.schemas[database_id], holding)
    change.schemas[database_id]["properties"] = [
        p for p in change.props(database_id) if p["id"] != prop["id"]
    ]
    _forget_in_views(change.views[database_id], prop["id"])


async def _clear_options(
    change: _Change, database_id: uuid.UUID, prop: dict[str, Any], removed: set[str]
) -> None:
    if not removed:
        return
    rows = await _rows(change.db, database_id, trashed_too=True)
    changed: list[ds.Row] = []
    for row in rows:
        value = (row.props or {}).get(prop["id"])
        if value is None:
            continue
        if prop["type"] == "select" and value in removed:
            row.props = {k: v for k, v in row.props.items() if k != prop["id"]}
            changed.append(row)
        elif prop["type"] == "multi_select" and set(value) & removed:
            kept = [v for v in value if v not in removed]
            row.props = (
                {**row.props, prop["id"]: kept}
                if kept
                else {k: v for k, v in row.props.items() if k != prop["id"]}
            )
            changed.append(row)
    await _write_rows(change.db, change.schemas[database_id], changed)
    for view in change.views[database_id]:
        ds.prune_conditions(
            view.get("filter"),
            lambda c: c["prop_id"] == prop["id"] and str(c.get("value")) in removed,
        )
        grouping = view.get("group_by") or {}
        if grouping.get("prop_id") == prop["id"] and grouping.get("hidden"):
            view["group_by"] = {
                **grouping,
                "hidden": [k for k in grouping["hidden"] if k not in removed],
            }


def _involved(record: WikiDatabase, data: SchemaChange) -> set[uuid.UUID]:
    """The databases a change may touch (locked together, in order)."""
    out = {record.page_id}
    props = ds.props_by_id(record.schema_doc)
    for op in data.ops:
        relation = getattr(op, "relation", None)
        if relation is not None:
            out.add(relation.database_id)
        prop_id = getattr(op, "id", None)
        if prop_id is not None and props.get(prop_id, {}).get("type") == "relation":
            target = (props[prop_id].get("relation") or {}).get("database_id")
            if target:
                out.add(uuid.UUID(str(target)))
    return out


def _needs_edit(rank: int) -> None:
    """The database's own views are shaped with edit access (M144, WIKI.md §22.2)."""
    if rank < access.LEVELS["edit"]:
        raise forbidden("page_edit_restricted", "You can read this page but not change it")


def _needs_full(rank: int) -> None:
    """M144 (WIKI.md §22.2): what loses data or changes another database stays with full access."""
    if rank < access.LEVELS["full"]:
        raise forbidden("page_manage_restricted", "Only people with full access can do this")


async def change_schema(
    db: AsyncSession, actor: User, database_id: uuid.UUID, data: SchemaChange
) -> DatabaseOut:
    """Add, rename, retype (converting every row), reorder and delete properties.
    M144 (WIKI.md §22.2): edit access adds, renames and reorders properties, adds options and
    changes their names and colours and a number's format; deleting a property or an option,
    changing a type and a two-way relation stay with full access (403 page_manage_restricted).
    409 wiki_schema_conflict when written on an older schema."""
    await access.lock_tree(db)
    page, record, rank = await _load_database(db, actor, database_id, "edit")
    records = await _lock_records(db, _involved(record, data), share=False)
    record = records[page.id]
    access.refuse_locked(page)  # M157 (WIKI.md §33): a locked database's properties stay
    if record.schema_version != data.base_schema_version:
        raise conflict(
            "wiki_schema_conflict",
            "The properties changed meanwhile; read them again",
            {"schema_version": record.schema_version},
        )
    change = _Change(db, actor, records)
    change.changed.add(page.id)
    for op in data.ops:
        if op.op == "add":
            _check_count(change, page.id)
            prop: dict[str, Any] = {
                "id": ds.new_id(change.ids(page.id)),
                "name": _clean_name(op.name),
                "type": op.type,
            }
            status = op.status and op.type == "select"
            if op.type in ("select", "multi_select"):
                prop["options"] = _options(op.options, status=status)
                if status:  # M229
                    prop["status"] = True
                    prop["options"] = prop["options"] or _status_defaults()
            if op.type == "number":
                prop["number_format"] = op.number_format or "number"
            if op.type == "relation":
                if op.relation is not None and op.relation.two_way:
                    _needs_full(rank)
                target = await _relation_target(change, page.id, op.relation)
                assert op.relation is not None
                _link_relation(change, page.id, prop, target, op.relation)
            if op.type == ds.ROLLUP:  # M229
                prop["rollup"] = await _rollup_config(change, page.id, op.rollup)
            if op.type == "unique_id":
                prop["unique_id"] = {"prefix": (op.unique_id or UniqueIdIn()).prefix, "next": 1}
            _place(change.props(page.id), prop, op.after_id)
            if op.type == "unique_id":
                await _number_all(change, page.id, prop)
        elif op.op == "update":
            prop = change.find(page.id, op.id)
            if op.name is not None:
                prop["name"] = _clean_name(op.name)
            if op.status is not None and op.status != ds.is_status(prop):  # M229
                if prop["type"] != "select":
                    raise bad_request("validation_error", "Only a select becomes a status")
                _set_status(change, page.id, prop, op.status)
            if op.options is not None:
                if prop["type"] not in ("select", "multi_select"):
                    raise bad_request("validation_error", "Only selects have options")
                old_options = prop.get("options", [])
                prop["options"] = _options(op.options, old_options, status=ds.is_status(prop))
                removed = {o["id"] for o in old_options} - {o["id"] for o in prop["options"]}
                if removed:
                    _needs_full(rank)  # the rows holding them lose the value
                await _clear_options(change, page.id, prop, removed)
            if op.number_format is not None and prop["type"] == "number":
                prop["number_format"] = op.number_format
            if op.rollup is not None:  # M229
                if prop["type"] != ds.ROLLUP:
                    raise bad_request("validation_error", "Only a rollup has rollup settings")
                before = ds.family_of(prop)
                prop["rollup"] = await _rollup_config(change, page.id, op.rollup)
                if ds.family_of(prop) != before:
                    _rollup_changed(change, page.id, prop)
            if op.unique_id is not None:
                if prop["type"] != "unique_id":
                    raise bad_request("validation_error", "Only a unique ID has a prefix")
                cfg = prop.get("unique_id") or {}
                if cfg.get("prefix", "") != op.unique_id.prefix:
                    prop["unique_id"] = {**cfg, "prefix": op.unique_id.prefix}
                    rows = await _rows(db, page.id, trashed_too=True)
                    await _write_rows(db, change.schemas[page.id], rows)  # the search text
        elif op.op == "retype":
            prop = change.find(page.id, op.id)
            if prop["type"] != op.type or op.type == "relation":
                _needs_full(rank)  # values convert, some go to wiki_props_legacy
            # M229: what the new type needs (checked before any row changes).
            extra: dict[str, Any] = {}
            if op.type == ds.ROLLUP and prop["type"] != ds.ROLLUP:
                extra["rollup"] = await _rollup_config(change, page.id, op.rollup)
            if op.type == "unique_id" and prop["type"] != "unique_id":
                extra["unique_id"] = {"prefix": (op.unique_id or UniqueIdIn()).prefix, "next": 1}
            await _retype(change, page.id, prop, op.type, op.number_format, op.relation, extra)
            if op.status and op.type == "select" and not ds.is_status(prop):
                _set_status(change, page.id, prop, True)
            if "unique_id" in extra:
                await _number_all(change, page.id, prop)
        elif op.op == "delete":
            _needs_full(rank)
            prop = change.find(page.id, op.id)
            await _delete(change, page.id, prop)
        else:
            current = change.props(page.id)
            if sorted(op.ids) != sorted(p["id"] for p in current):
                raise bad_request("validation_error", "Give every property id once")
            by_id = {p["id"]: p for p in current}
            ordered = [by_id[i] for i in op.ids]
            ordered.sort(key=lambda p: p["type"] != "title")
            change.schemas[page.id]["properties"] = ordered
    # M157: nor do those of a locked database a two-way relation would change (its reverse side).
    others = [d for d in change.changed if d != page.id]
    if others and await db.scalar(
        select(func.count()).where(WikiPage.id.in_(others), WikiPage.locked.is_(True))
    ):
        raise access.page_locked()
    for database in sorted(change.changed):
        target_record = records[database]
        target_record.schema_doc = change.schemas[database]
        target_record.views = change.views[database]
        target_record.schema_version += 1
    # M222 (WIKI.md §34.3-3): page-only views whose embed is gone go with the schema's save.
    await _prune_host_views(db, record)
    await db.flush()
    # M144: now that editors shape databases, who changed what is kept (WIKI.md §22.2).
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="wiki.schema_changed",
        target_type="wiki_page",
        target_id=page.id,
        details={
            "ops": [
                {k: v for k, v in op.model_dump(mode="json").items() if k in ("op", "id", "type")}
                for op in data.ops
            ]
        },
    )
    await events.emit_rows_changed(db, change.changed)
    out = await _database_out(db, actor, record, rank)
    await db.commit()
    return out


# --- views ---------------------------------------------------------------------------------------


def _check_view_id(view_id: str) -> None:
    if not view_id or len(view_id) > 24 or not all(c.isalnum() or c == "_" for c in view_id):
        raise bad_request("validation_error", "A view id is up to 24 letters, digits or _")


def _embeds_view(body: str, database_id: uuid.UUID, view_id: str) -> bool:
    """M222: whether a body holds an embed of this view (`![…](page:<db>#view=<id>)`)."""
    pattern = rf"\(page:{re.escape(str(database_id))}#view={re.escape(view_id)}\)"
    return re.search(pattern, body, re.IGNORECASE) is not None


async def _prune_host_views(
    db: AsyncSession, record: WikiDatabase, keep: str | None = None
) -> bool:
    """M222 (WIKI.md §34.3-3): page-only views left over go when the database's views are saved:
    their page is gone for good, or it was saved after the view and its body no longer embeds
    the view (the embed was deleted). A page in the trash keeps them while its body does. True
    when one went."""
    hosts: set[uuid.UUID] = set()
    for view in record.views:
        host = ds.host_of(view)
        if host is not None and view["id"] != keep:
            try:
                hosts.add(uuid.UUID(host))
            except ValueError:
                continue
    if not hosts:
        return False
    found = await db.execute(
        select(WikiPage.id, WikiPage.body, WikiPage.updated_at).where(WikiPage.id.in_(hosts))
    )
    pages = {str(pid): (body, updated) for pid, body, updated in found.all()}
    kept: list[dict[str, Any]] = []
    for view in record.views:
        host = ds.host_of(view)
        if host is None or view["id"] == keep:
            kept.append(view)
            continue
        page = pages.get(host)
        if page is None:
            continue  # its page is deleted for good (the purge takes them too)
        body, updated = page
        if _embeds_view(body or "", record.page_id, view["id"]):
            kept.append(view)
            continue
        saved = view.get("saved_at")
        try:
            saved_at = datetime.fromisoformat(saved) if isinstance(saved, str) else None
        except ValueError:
            saved_at = None
        if saved_at is None or updated <= saved_at:
            kept.append(view)  # not saved since: its embed may be on its way
    if len(kept) == len(record.views):
        return False
    record.views = kept
    return True


async def _require_host(db: AsyncSession, actor: User, host_id: uuid.UUID) -> WikiPage:
    """M222: a page-only view is made, changed and deleted by whoever may edit its page (and read
    the database): 404 when they cannot read the page, 403 when they only read it, 409 when it
    is locked (M157)."""
    host, _ = await access.require_level(db, actor, host_id, "edit")
    access.refuse_locked(host)
    return host


async def put_view(
    db: AsyncSession, actor: User, database_id: uuid.UUID, view_id: str, data: ViewIn
) -> DatabaseOut:
    """Save a view (create or replace; edit access since M144, WIKI.md §22.2). Everyone who reads
    the database sees it. M222 (WIKI.md §34.3-3): a page-only view (`host_page_id`) needs edit
    access to its page and read access to the database (not edit, as Notion's linked views); it
    is listed only for its embed (`?view=`), apart from the database's 20 views (100 of them)."""
    _check_view_id(view_id)
    view_id = view_id.lower()
    page, loaded, rank = await _load_database(db, actor, database_id, "view")
    host = str(data.host_page_id) if data.host_page_id is not None else None
    before = next((v for v in loaded.views if v["id"] == view_id), None)
    if before is not None and ds.host_of(before) != host:
        raise invalid_view("A view stays one of the database's own or the same page's")
    if host is None:
        _needs_edit(rank)
        access.refuse_locked(page)  # M157: a locked database's views stay
    else:
        await _require_host(db, actor, uuid.UUID(host))
    record = (await _lock_records(db, [page.id], share=False))[page.id]
    stored = next((v for v in record.views if v["id"] == view_id), None)
    if stored is not None and ds.host_of(stored) != host:
        raise invalid_view("A view stays one of the database's own or the same page's")
    doc = ds.view_doc(view_id, data.model_dump(mode="json"))
    _keep_restricted(doc, stored)
    _keep_timeline(doc, stored, data.model_fields_set)
    try:
        ds.check_view(record.schema_doc, doc, database_id=str(page.id))
    except ds.InvalidView as exc:
        raise invalid_view(str(exc)) from exc
    # M222: what the view keeps that the API does not show (the sync's fingerprint) stays.
    for private in ds.PRIVATE_VIEW_KEYS:
        if stored is not None and private in stored:
            doc[private] = stored[private]
    if host is not None:
        doc["saved_at"] = utcnow().isoformat()
    await _prune_host_views(db, record, keep=view_id)
    views = [dict(v) for v in record.views]
    for index, existing in enumerate(views):
        if existing["id"] == doc["id"]:
            views[index] = doc
            break
    else:
        same_kind = sum(1 for v in views if (ds.host_of(v) is None) == (host is None))
        limit = ds.MAX_VIEWS if host is None else ds.MAX_HOST_VIEWS
        if same_kind >= limit:
            raise conflict("wiki_too_many_views", f"At most {limit} views")
        views.append(doc)
    record.views = views
    record.schema_version += 1
    await db.flush()
    details: dict[str, Any] = {"view_id": doc["id"], "type": doc.get("type")}
    if host is not None:
        details["host_page_id"] = host
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="wiki.view_saved",
        target_type="wiki_page",
        target_id=page.id,
        details=details,
    )
    await events.emit_rows_changed(db, [page.id])
    out = await _database_out(db, actor, record, rank, doc["id"] if host else None)
    await db.commit()
    return out


async def delete_view(
    db: AsyncSession, actor: User, database_id: uuid.UUID, view_id: str
) -> DatabaseOut:
    """Delete a view (edit access since M144); the last one stays (409 wiki_last_view). M222: a
    page-only view by whoever may edit its page (its embed then shows the database's first
    view)."""
    page, loaded, rank = await _load_database(db, actor, database_id, "view")
    before = next((v for v in loaded.views if v["id"] == view_id), None)
    if before is None:
        raise bad_request("wiki_view_not_found", "No such view")
    host = ds.host_of(before)
    if host is None:
        _needs_edit(rank)
        access.refuse_locked(page)  # M157
    else:
        await _require_host(db, actor, uuid.UUID(host))
    record = (await _lock_records(db, [page.id], share=False))[page.id]
    views = [v for v in record.views if v["id"] != view_id]
    if len(views) == len(record.views):
        raise bad_request("wiki_view_not_found", "No such view")
    if host is None and not any(ds.host_of(v) is None for v in views):
        raise conflict("wiki_last_view", "A database keeps at least one view")
    record.views = views
    await _prune_host_views(db, record)
    record.schema_version += 1
    await db.flush()
    details: dict[str, Any] = {"view_id": view_id}
    if host is not None:
        details["host_page_id"] = host
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="wiki.view_deleted",
        target_type="wiki_page",
        target_id=page.id,
        details=details,
    )
    await events.emit_rows_changed(db, [page.id])
    out = await _database_out(db, actor, record, rank)
    await db.commit()
    return out
