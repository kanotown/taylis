"""Docs pages' public links 「リンクで公開」, the signed-in side (M236, docs/WIKI.md §34.25).

A link shows one page — and, with `subtree`, the pages below it that the link's creator has full
access to — to anyone holding its token, read only. It is the drive's external share link (M163,
docs/DRIVE.md §9) for a page: the token is `p.` and 32 random bytes in base64url, shown once in the
answer that made it; only its SHA-256 is kept; an optional Argon2id password; an expiry (U5: 30
days by default, the workspace's longest); revocation; the events of its use. Only those with full
access to the page (not guests) make links, and they all see and revoke the page's links.

Whether a link works is decided on every request (`link_state`):

    the workspace's switch (wiki_links_enabled)
    AND not revoked AND not expired
    AND the page is a live page (not in the trash; not a database, a row or a template)
    AND its creator is an active person (not a guest, not a bot) with full access to it now

so the trash, a change of access (the creator losing full access) or the creator leaving stop it
(`paused`: it works again when that is undone). A page below it is shown only while it is a live
page and the creator has full access to it and to every page between (`covered`): a link never
shows a page its creator could not publish by a link of their own. The public side is
app.modules.wiki.public.
"""

import hashlib
import secrets
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, conflict, forbidden, not_found
from app.core.roles import PERSON_ROLES, ensure_capability, has_capability
from app.core.security import hash_password
from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.audit import service as audit
from app.modules.drive.shares import mask_ip
from app.modules.users.models import User
from app.modules.wiki import access
from app.modules.wiki.access import LEVELS
from app.modules.wiki.models import WikiPage, WikiShareEvent, WikiShareLink
from app.modules.wiki.share_schemas import (
    WikiLinkPolicyOut,
    WikiPageLinksOut,
    WikiShareEventListOut,
    WikiShareEventOut,
    WikiShareLinkCreate,
    WikiShareLinkCreatedOut,
    WikiShareLinkListOut,
    WikiShareLinkOut,
    WikiShareLinkState,
    WikiShareSettingsOut,
    WikiShareSettingsPatch,
)
from app.modules.workspace.models import WorkspaceSettings

# A page link's token starts with this: the public page (share.html) tells it from a drive link's
# (43 base64url characters, never a `.`) without asking the server.
TOKEN_PREFIX = "p."
TOKEN_BYTES = 32
# A client's clock may run a little ahead of ours (as the drive's links, M163).
EXPIRY_SLACK = timedelta(hours=1)
PAGE = 100
FULL = LEVELS["full"]


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii", "replace")).digest()


def links_disabled() -> AppError:
    return forbidden("wiki_links_disabled", "Public links of pages are turned off here")


def link_not_found() -> AppError:
    return not_found("share_link_not_found", "Share link not found")


def link_unavailable() -> AppError:
    return AppError(410, "share_link_unavailable", "This link no longer works")


def not_shareable() -> AppError:
    return conflict(
        "wiki_link_not_page",
        "Only a page can be shared by a link (not a database, a database row or a template)",
    )


def is_person(user: User) -> bool:
    """Admins, managers and members who can sign in (not guests, not bots)."""
    return user.role in PERSON_ROLES and user.is_active


def shareable(page: WikiPage) -> bool:
    """A live page (§34.3-17, U5: no databases): not a database or a row, not a template, not in
    the trash."""
    return page.kind == "page" and not page.is_template and page.deleted_at is None


# --- the workspace's switches -------------------------------------------------------------------


@dataclass(frozen=True)
class Policy:
    enabled: bool = True
    max_days: int | None = 90
    password_required: bool = False


async def policy(db: AsyncSession) -> Policy:
    row = (await db.execute(select(WorkspaceSettings))).scalar_one_or_none()
    if row is None:
        return Policy()
    return Policy(
        enabled=row.wiki_links_enabled,
        max_days=row.wiki_link_max_days,
        password_required=row.wiki_link_password_required,
    )


def default_days(found: Policy, settings: Settings) -> int:
    days = settings.wiki_share_default_days
    return min(days, found.max_days) if found.max_days is not None else days


def settings_out(found: Policy, settings: Settings) -> WikiShareSettingsOut:
    return WikiShareSettingsOut(
        links_enabled=found.enabled,
        link_max_days=found.max_days,
        link_password_required=found.password_required,
        default_days=default_days(found, settings),
    )


async def update_settings(
    db: AsyncSession, actor: User, settings: Settings, data: WikiShareSettingsPatch
) -> WikiShareSettingsOut:
    """PATCH /admin/wiki/link-settings (docs.admin), audited as workspace.settings_updated
    (before / after). Off stops every link at once; none is removed."""
    ensure_capability(actor, "docs.admin")
    await db.execute(
        insert(WorkspaceSettings)
        .values(singleton=True)
        .on_conflict_do_nothing(index_elements=["singleton"])
    )
    row = (await db.execute(select(WorkspaceSettings).with_for_update())).scalar_one()
    wanted: dict[str, Any] = {}
    sent = data.model_fields_set
    if "links_enabled" in sent and data.links_enabled is not None:
        wanted["wiki_links_enabled"] = data.links_enabled
    if "link_max_days" in sent:
        wanted["wiki_link_max_days"] = data.link_max_days
    if "link_password_required" in sent and data.link_password_required is not None:
        wanted["wiki_link_password_required"] = data.link_password_required
    changes = {
        column: {"from": getattr(row, column), "to": value}
        for column, value in wanted.items()
        if getattr(row, column) != value
    }
    if changes:
        for column, change in changes.items():
            setattr(row, column, change["to"])
        row.updated_at = utcnow()
        row.updated_by = actor.id
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="workspace.settings_updated",
            target_type="workspace",
            target_id=None,
            details=changes,
        )
    await db.commit()
    return settings_out(await policy(db), settings)


# --- whether a link works -------------------------------------------------------------------------


@dataclass
class Resolved:
    link: WikiShareLink
    state: WikiShareLinkState
    page: WikiPage | None
    creator: User | None


async def link_state(
    db: AsyncSession,
    link: WikiShareLink,
    *,
    found: Policy | None = None,
    now: datetime | None = None,
) -> Resolved:
    now = now or utcnow()
    page = await access.load_page(db, link.page_id)
    if link.revoked_at is not None:
        return Resolved(link, "revoked", page, None)
    if link.expires_at is not None and link.expires_at <= now:
        return Resolved(link, "expired", page, None)
    found = found or await policy(db)
    if page is None or not shareable(page) or not found.enabled:
        return Resolved(link, "paused", page, None)
    creator = await db.get(User, link.created_by)
    if creator is None or not is_person(creator):
        return Resolved(link, "paused", page, None)
    if await access.level_of(db, creator, page.id) < FULL:
        return Resolved(link, "paused", page, None)
    return Resolved(link, "active", page, creator)


async def covered(
    db: AsyncSession, link: WikiShareLink, root: WikiPage, creator: User, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, WikiPage]:
    """Which of `ids` the link shows: the shared page itself and, with `subtree`, a live page below
    it when every page from the one under the shared page down to it is a live page the creator
    has full access to (a restricted child stops what is under it). The others are left out,
    whatever exists."""
    wanted = set(ids)
    out: dict[uuid.UUID, WikiPage] = {root.id: root} if root.id in wanted else {}
    wanted.discard(root.id)
    if not link.subtree or not wanted:
        return out
    rows = list(
        (
            await db.execute(
                select(WikiPage).where(
                    WikiPage.id.in_(list(wanted)), WikiPage.path.contains([root.id])
                )
            )
        ).scalars()
    )
    chains: dict[uuid.UUID, list[uuid.UUID]] = {}
    for row in rows:
        path = list(row.path or [])
        chains[row.id] = [*path[path.index(root.id) + 1 :], row.id]
    every = {page_id for chain in chains.values() for page_id in chain}
    if not every:
        return out
    pages = {
        p.id: p
        for p in (await db.execute(select(WikiPage).where(WikiPage.id.in_(list(every))))).scalars()
    }
    levels = await access.levels_of(db, creator, every)
    for row in rows:
        chain = chains[row.id]
        if all(
            (p := pages.get(page_id)) is not None
            and shareable(p)
            and levels.get(page_id, 0) >= FULL
            for page_id in chain
        ):
            out[row.id] = row
    return out


async def covered_children(
    db: AsyncSession, link: WikiShareLink, creator: User, page: WikiPage
) -> list[WikiPage]:
    """The pages right below a page the link shows that it shows too, in the tree's order."""
    if not link.subtree:
        return []
    rows = list(
        (
            await db.execute(
                select(WikiPage)
                .where(
                    WikiPage.parent_id == page.id,
                    WikiPage.deleted_at.is_(None),
                    WikiPage.kind == "page",
                    WikiPage.is_template.is_(False),
                )
                .order_by(WikiPage.position, WikiPage.id)
            )
        ).scalars()
    )
    levels = await access.levels_of(db, creator, [r.id for r in rows])
    return [r for r in rows if levels.get(r.id, 0) >= FULL]


# --- what the signed-in side shows -------------------------------------------------------------


async def _names(db: AsyncSession, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not user_ids:
        return {}
    rows = await db.execute(
        select(User.id, User.display_name, User.username).where(User.id.in_(list(user_ids)))
    )
    return {row[0]: row[1] or row[2] for row in rows.all()}


async def links_out(
    db: AsyncSession, actor: User, rows: list[WikiShareLink]
) -> list[WikiShareLinkOut]:
    found = await policy(db)
    now = utcnow()
    names = await _names(db, {row.created_by for row in rows})
    admin = has_capability(actor, "docs.admin")
    manage = await access.levels_of(db, actor, {row.page_id for row in rows})
    out: list[WikiShareLinkOut] = []
    for row in rows:
        resolved = await link_state(db, row, found=found, now=now)
        page = resolved.page
        out.append(
            WikiShareLinkOut(
                id=row.id,
                page_id=row.page_id,
                page_title=page.title if page is not None else "",
                created_by=row.created_by,
                created_by_name=names.get(row.created_by, ""),
                created_at=row.created_at,
                expires_at=row.expires_at,
                has_password=row.password_hash is not None,
                subtree=row.subtree,
                note=row.note,
                last_used_at=row.last_used_at,
                state=resolved.state,
                can_revoke=row.revoked_at is None
                and (
                    row.created_by == actor.id
                    or admin
                    or (is_person(actor) and manage.get(row.page_id, 0) >= FULL)
                ),
            )
        )
    return out


def policy_out(found: Policy, settings: Settings, page: WikiPage, actor: User) -> WikiLinkPolicyOut:
    return WikiLinkPolicyOut(
        enabled=found.enabled,
        can_share=found.enabled and is_person(actor) and shareable(page),
        max_days=found.max_days,
        default_days=default_days(found, settings),
        password_required=found.password_required,
    )


async def page_links(
    db: AsyncSession, actor: User, settings: Settings, page_id: uuid.UUID
) -> WikiPageLinksOut:
    """The page's links that are not revoked (everyone with full access manages them all) and
    what the dialog may offer. 404 for whoever cannot read the page, 403 page_manage_restricted
    below full access."""
    page, _ = await access.require_level(db, actor, page_id, "full")
    rows = list(
        (
            await db.execute(
                select(WikiShareLink)
                .where(WikiShareLink.page_id == page.id, WikiShareLink.revoked_at.is_(None))
                .order_by(WikiShareLink.created_at.desc())
            )
        ).scalars()
    )
    return WikiPageLinksOut(
        links=await links_out(db, actor, rows),
        policy=policy_out(await policy(db), settings, page, actor),
    )


def _check_expiry(found: Policy, expires_at: datetime | None, now: datetime) -> None:
    too_long = AppError(
        422,
        "share_link_expiry_too_long",
        f"A link expires within {found.max_days} days",
        details={"max_days": found.max_days},
    )
    if expires_at is None:
        if found.max_days is not None:
            raise too_long
        return
    if expires_at.tzinfo is None:
        raise AppError(422, "validation_error", "expires_at needs a time zone")
    if expires_at <= now:
        raise AppError(422, "validation_error", "expires_at is in the past")
    if (
        found.max_days is not None
        and expires_at > now + timedelta(days=found.max_days) + EXPIRY_SLACK
    ):
        raise too_long


def public_path(token: str) -> str:
    return f"/s/{token}"


async def create_link(
    db: AsyncSession,
    actor: User,
    settings: Settings,
    page_id: uuid.UUID,
    data: WikiShareLinkCreate,
) -> WikiShareLinkCreatedOut:
    """A new link (full access, a person): 404 page_not_found, 403 page_manage_restricted /
    guest_restricted / wiki_links_disabled, 409 wiki_link_not_page, 422
    share_link_expiry_too_long / share_link_password_required. Audited (wiki.link_created)."""
    page, _ = await access.require_level(db, actor, page_id, "full")
    if not is_person(actor):
        raise forbidden("guest_restricted", "Guests cannot make public links")
    if not shareable(page):
        raise not_shareable()
    found = await policy(db)
    if not found.enabled:
        raise links_disabled()
    now = utcnow()
    expires_at = (
        data.expires_at
        if "expires_at" in data.model_fields_set
        else now + timedelta(days=default_days(found, settings))
    )
    _check_expiry(found, expires_at, now)
    if found.password_required and not data.password:
        raise AppError(422, "share_link_password_required", "A password is required for links")
    token = new_token()
    link = WikiShareLink(
        page_id=page.id,
        created_by=actor.id,
        token_hash=token_hash(token),
        password_hash=await hash_password(data.password) if data.password else None,
        expires_at=expires_at,
        subtree=data.subtree,
        note=(data.note or "").strip() or None,
    )
    db.add(link)
    await db.flush()
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="wiki.link_created",
        target_type="wiki_share_link",
        target_id=link.id,
        details={
            "page_id": str(page.id),
            "expires_at": expires_at.isoformat() if expires_at else None,
            "has_password": link.password_hash is not None,
            "subtree": link.subtree,
            "note": link.note,
        },
    )
    await db.commit()
    path = public_path(token)
    base = settings.public_base_url.strip().rstrip("/")
    return WikiShareLinkCreatedOut(
        link=(await links_out(db, actor, [link]))[0],
        url=f"{base}{path}" if base else path,
        path=path,
    )


async def _link_for(
    db: AsyncSession, link_id: uuid.UUID, *, for_update: bool = False
) -> WikiShareLink:
    link = await db.get(
        WikiShareLink, link_id, with_for_update=for_update, populate_existing=for_update
    )
    if link is None or link.revoked_at is not None:
        raise link_not_found()
    return link


async def _manages(db: AsyncSession, actor: User, link: WikiShareLink) -> bool:
    """Its creator, a person with full access to the page now, an administrator (docs.admin)."""
    if link.created_by == actor.id or has_capability(actor, "docs.admin"):
        return True
    return is_person(actor) and await access.level_of(db, actor, link.page_id) >= FULL


async def revoke_link(
    db: AsyncSession, actor: User, link_id: uuid.UUID, *, as_admin: bool = False
) -> None:
    """For good. 404 share_link_not_found for anyone who may not (whatever exists). Audited."""
    link = await _link_for(db, link_id, for_update=True)
    if as_admin:
        ensure_capability(actor, "docs.admin")
    elif not await _manages(db, actor, link):
        raise link_not_found()
    link.revoked_at = utcnow()
    link.revoked_by = actor.id
    link.updated_at = link.revoked_at
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="wiki.link_revoked",
        target_type="wiki_share_link",
        target_id=link.id,
        details={
            "page_id": str(link.page_id),
            "by_admin": as_admin
            or (link.created_by != actor.id and has_capability(actor, "docs.admin")),
            "by_creator": link.created_by == actor.id,
        },
    )
    await db.commit()


def _cursor(raw: str | None) -> uuid.UUID | None:
    if raw is None:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise AppError(400, "invalid_cursor", "Malformed cursor") from exc


async def all_links(
    db: AsyncSession, actor: User, cursor: str | None, limit: int = PAGE
) -> WikiShareLinkListOut:
    """Every link that is not revoked (GET /admin/wiki/links, docs.admin): the page's title, never
    its body."""
    ensure_capability(actor, "docs.admin")
    stmt = select(WikiShareLink).where(WikiShareLink.revoked_at.is_(None))
    after = _cursor(cursor)
    if after is not None:
        stmt = stmt.where(WikiShareLink.id < after)
    rows = list(
        (await db.execute(stmt.order_by(WikiShareLink.id.desc()).limit(limit + 1))).scalars()
    )
    more = len(rows) > limit
    rows = rows[:limit]
    return WikiShareLinkListOut(
        links=await links_out(db, actor, rows),
        next_cursor=str(rows[-1].id) if more and rows else None,
    )


async def link_events(
    db: AsyncSession, actor: User, link_id: uuid.UUID, cursor: str | None, limit: int = PAGE
) -> WikiShareEventListOut:
    """How the link was used, newest first: those who manage it (the addresses cut to their first
    two parts) and the administrators (whole)."""
    link = await db.get(WikiShareLink, link_id)
    if link is None or not await _manages(db, actor, link):
        raise link_not_found()
    full_ip = has_capability(actor, "docs.admin")
    stmt = select(WikiShareEvent).where(WikiShareEvent.link_id == link.id)
    if cursor is not None:
        try:
            stmt = stmt.where(WikiShareEvent.id < int(cursor))
        except ValueError as exc:
            raise AppError(400, "invalid_cursor", "Malformed cursor") from exc
    rows = list(
        (await db.execute(stmt.order_by(WikiShareEvent.id.desc()).limit(limit + 1))).scalars()
    )
    more = len(rows) > limit
    rows = rows[:limit]
    page_ids = {r.page_id for r in rows if r.page_id is not None}
    titles: dict[uuid.UUID, str] = {}
    if page_ids:
        found = await db.execute(
            select(WikiPage.id, WikiPage.title).where(WikiPage.id.in_(list(page_ids)))
        )
        titles = {row[0]: row[1] for row in found.all()}
    return WikiShareEventListOut(
        events=[
            WikiShareEventOut(
                id=row.id,
                kind=row.kind,  # type: ignore[arg-type]
                page_id=row.page_id,
                page_title=titles.get(row.page_id) if row.page_id is not None else None,
                ip=(str(row.ip) if row.ip else None)
                if full_ip
                else mask_ip(str(row.ip) if row.ip else None),
                user_agent=row.user_agent,
                created_at=row.created_at,
            )
            for row in rows
        ],
        next_cursor=str(rows[-1].id) if more and rows else None,
    )


# --- the page bar's 🌐 ----------------------------------------------------------------------------


async def is_public(db: AsyncSession, page: WikiPage) -> bool:
    """Whether a link that is not revoked or expired shows the page: one of its own, or one of a
    page above it with `subtree` that reaches it — the public side's own rule (`covered`): its
    creator is a person with full access to every page from the one under the link's page down to
    this one, each a live page (PageOut.public_link, for everyone who reads the page: what is
    written here can be read outside). A paused link of its own counts (it works again by itself),
    as does a paused one above whose path reaches the page; nothing counts while the workspace's
    switch is off.

    Review v0.1.105-main (P3): only the page itself was checked for the creator's full access, so
    a grandchild below a child the creator may only view showed 「公開」 though the link stops at
    the child."""
    if not shareable(page) or not (await policy(db)).enabled:
        return False
    now = utcnow()
    path = list(page.path or [])
    reaches = WikiShareLink.page_id == page.id
    if path:
        reaches = or_(
            reaches, and_(WikiShareLink.page_id.in_(path), WikiShareLink.subtree.is_(True))
        )
    rows = list(
        (
            await db.execute(
                select(WikiShareLink)
                .where(
                    WikiShareLink.revoked_at.is_(None),
                    or_(WikiShareLink.expires_at.is_(None), WikiShareLink.expires_at > now),
                    reaches,
                )
                .order_by(WikiShareLink.id)
            )
        ).scalars()
    )
    if any(row.page_id == page.id for row in rows):
        return True
    seen: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for row in rows:
        if (row.page_id, row.created_by) in seen:
            continue
        seen.add((row.page_id, row.created_by))
        creator = await db.get(User, row.created_by)
        root = await access.load_page(db, row.page_id)
        if creator is None or not is_person(creator) or root is None:
            continue
        if page.id in await covered(db, row, root, creator, [page.id]):
            return True
    return False


# --- the people who leave, the housekeeping ------------------------------------------------------


async def revoke_created_by_in_tx(db: AsyncSession, user_id: uuid.UUID) -> int:
    """An anonymised person's links end for good; a deactivated one's only pause."""
    result = await db.execute(
        update(WikiShareLink)
        .where(WikiShareLink.created_by == user_id, WikiShareLink.revoked_at.is_(None))
        .values(revoked_at=utcnow(), updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def prune_events(db: AsyncSession, *, days: int, now: datetime, limit: int = 5000) -> int:
    """The public side's events after WIKI_SHARE_EVENTS_DAYS."""
    cutoff = now - timedelta(days=days)
    doomed = (
        select(WikiShareEvent.id)
        .where(WikiShareEvent.created_at < cutoff)
        .order_by(WikiShareEvent.id)
        .limit(limit)
        .scalar_subquery()
    )
    result = await db.execute(delete(WikiShareEvent).where(WikiShareEvent.id.in_(doomed)))
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
