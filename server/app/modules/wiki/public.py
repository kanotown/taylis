"""Docs pages' public links, the public side (M236, docs/WIKI.md §34.3-17, §34.25).

`/api/v1/shares/{token}/wiki…` needs no sign-in (a session cookie the browser sends is never
read): the token in the path is the whole credential. As the drive's links (app.modules.drive.
public, M163), with which this side shares its rate limits and headers:

- every request finds the link by the token's SHA-256 and checks it works now (shares.link_state);
  an unknown token is 404 share_link_not_found, any other link that does not work (revoked,
  expired, the page in the trash, the creator without full access, the switch off) 410
  share_link_unavailable, never why;
- a page is reachable only by id and only when the link shows it (shares.covered: the shared page,
  or with `subtree` a live page below it that the creator has full access to, as is every page
  between); anything else is 404 page_not_found, whatever exists;
- a password link answers nothing but 401 share_password_required until the browser holds the
  unlock cookie (`taylis_page_share`: the link's id and an expiry, signed with a key derived from
  SECRET_KEY; HttpOnly, SameSite=Lax, Path=/api/v1/shares/<token>);
- the page is its current head with what the link does not show taken out here (`public_body`):
  an embedded database's line goes, a link or an embed of a page the link does not show becomes
  its label as text. Comments, who made or changed the page, where it is and its sharing are never
  sent;
- a picture or file is served only when it is the page's own (attachments.page_id) and named by an
  address this side signed when it sent the page (the link, the page, the file and an expiry,
  WIKI_SHARE_FILE_URL_SECONDS): another page's file, a guessed id or an old address is refused;
- the rate limits: every request and unknown or stopped links per address (the drive's budgets:
  an address that keeps trying unknown links is refused, 429, before any lookup, so a 429 tells
  nothing about a token), passwords per link and per address, the files per address;
- what happened is written to wiki_share_events (open, password_failed, refused).
"""

import hashlib
import hmac
import ipaddress
import re
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlencode

from fastapi import Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext.body import ATTACHMENT_REF, MENTION_GROUP, MENTION_USER
from app.core.errors import AppError, rate_limited
from app.core.ratelimit import RateLimiter
from app.core.security import verify_password
from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.attachments import gifclean
from app.modules.attachments import service as attachments
from app.modules.attachments.models import Attachment
from app.modules.groups.models import UserGroup
from app.modules.users.models import User
from app.modules.wiki import shares
from app.modules.wiki.access import page_not_found
from app.modules.wiki.models import WikiPage, WikiShareEvent, WikiShareLink
from app.modules.wiki.share_schemas import (
    SharedFileOut,
    SharedPageOut,
    SharedPageRef,
    SharedWikiInfoOut,
)

COOKIE = "taylis_page_share"
PREFIX = "/api/v1/shares/"
MAX_TOKEN = 100
_ID = r"[0-9a-fA-F-]{36}"
# M149: an embed `![label](page:<uuid>#view=<id>)` on a line of its own (the clients' EMBED_LINE,
# leading blanks allowed here so that nothing that looks like one is left).
EMBED_LINE = re.compile(rf"^[ \t]*!\[[^\]\n]*\]\(page:({_ID})(?:#[^)\s]*)?\)[ \t]*$", re.MULTILINE)
# A link (or an image-like token) to a page: `[label](page:<uuid>)`, `[label](<server>/p/<uuid>)`.
PAGE_LINK = re.compile(
    rf"!?\[([^\[\]\n]*)\]\((?:page:|https?://[^\s()<>]*?/p/)({_ID})(?:[#?][^)\s]*)?\)"
)
# The pages a body names (links, embeds, permalinks), for the titles the reader draws.
PAGE_NAMED = re.compile(rf"(?:\bpage:|https?://[^\s()<>]+/p/)({_ID})(?![0-9a-fA-F-])")


def _uuid(raw: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def public_body(body: str, shown: set[uuid.UUID]) -> str:
    """The body as the public side sends it: an embed of a page the link does not show (every
    database: they are never shown) is dropped (its line left empty), a link or an image-like
    token of such a page is its label as plain text. Applied to the whole text, code blocks too
    (what is in them stays as text there either way; a page's id never leaves)."""

    def embed(match: re.Match[str]) -> str:
        found = _uuid(match.group(1))
        return match.group(0) if found is not None and found in shown else ""

    def link(match: re.Match[str]) -> str:
        found = _uuid(match.group(2))
        return match.group(0) if found is not None and found in shown else match.group(1)

    return PAGE_LINK.sub(link, EMBED_LINE.sub(embed, body))


def named_pages(body: str) -> set[uuid.UUID]:
    out: set[uuid.UUID] = set()
    for match in PAGE_NAMED.finditer(body):
        found = _uuid(match.group(1))
        if found is not None:
            out.add(found)
    return out


# --- the link, its rate limits and its password ---------------------------------------------------


def client_ip(request: Request) -> str:
    return (request.client.host[:45] if request.client else None) or "unknown"


def _limiter(request: Request, name: str) -> RateLimiter:
    found: RateLimiter = request.app.state.limiters[name]
    return found


def _throttle(request: Request, name: str, key: str) -> None:
    limiter = _limiter(request, name)
    if not limiter.try_acquire(key):
        raise rate_limited(limiter.retry_after_seconds(key))


def _inet(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def _event(
    db: AsyncSession,
    request: Request,
    link: WikiShareLink,
    kind: str,
    *,
    page_id: uuid.UUID | None = None,
) -> None:
    agent = request.headers.get("user-agent")
    db.add(
        WikiShareEvent(
            link_id=link.id,
            page_id=page_id,
            kind=kind,
            ip=_inet(client_ip(request)),
            user_agent=agent[:200] if agent else None,
        )
    )


@dataclass
class Visit:
    link: WikiShareLink
    page: WikiPage
    creator: User
    token: str


async def open_link(
    request: Request, db: AsyncSession, token: str, *, limit: str = "share_ip"
) -> Visit:
    ip = client_ip(request)
    _throttle(request, limit, ip)
    bad = _limiter(request, "share_bad")
    if not bad.has_token(ip):
        raise rate_limited(bad.retry_after_seconds(ip))
    link: WikiShareLink | None = None
    if token.startswith(shares.TOKEN_PREFIX) and len(token) <= MAX_TOKEN:
        link = (
            await db.execute(
                select(WikiShareLink).where(WikiShareLink.token_hash == shares.token_hash(token))
            )
        ).scalar_one_or_none()
    if link is None:
        bad.try_acquire(ip)
        raise shares.link_not_found()
    resolved = await shares.link_state(db, link)
    if resolved.state != "active" or resolved.page is None or resolved.creator is None:
        bad.try_acquire(ip)
        raise shares.link_unavailable()
    return Visit(link=link, page=resolved.page, creator=resolved.creator, token=token)


def _key(settings: Settings, label: bytes) -> bytes:
    return hmac.new(settings.secret_key.encode(), label, hashlib.sha256).digest()


def unlock_value(settings: Settings, link: WikiShareLink, *, now: float | None = None) -> str:
    expires = int((now or time.time()) + settings.wiki_share_unlock_hours * 3600)
    message = f"{link.id}.{expires}"
    mac = hmac.new(
        _key(settings, b"taylis-wiki-share-unlock"), message.encode(), hashlib.sha256
    ).hexdigest()
    return f"{message}.{mac}"


def unlock_valid(settings: Settings, link: WikiShareLink, value: str | None) -> bool:
    if not value or len(value) > 200:
        return False
    parts = value.split(".")
    if len(parts) != 3:
        return False
    link_id, expires, mac = parts
    wanted = hmac.new(
        _key(settings, b"taylis-wiki-share-unlock"),
        f"{link_id}.{expires}".encode(),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(wanted, mac):
        return False
    try:
        return link_id == str(link.id) and int(expires) > time.time()
    except ValueError:
        return False


def unlocked(request: Request, link: WikiShareLink) -> bool:
    if link.password_hash is None:
        return True
    return unlock_valid(request.app.state.settings, link, request.cookies.get(COOKIE))


def require_unlocked(request: Request, visit: Visit) -> None:
    if not unlocked(request, visit.link):
        raise AppError(401, "share_password_required", "This link needs its password")


async def info(request: Request, db: AsyncSession, token: str) -> SharedWikiInfoOut:
    visit = await open_link(request, db, token)
    link = visit.link
    settings: Settings = request.app.state.settings
    is_open = unlocked(request, link)
    out = SharedWikiInfoOut(
        password_required=link.password_hash is not None,
        unlocked=is_open,
        expires_at=link.expires_at,
        workspace_name=settings.workspace_display_name,
        root_id=visit.page.id if is_open else None,
        subtree=link.subtree if is_open else None,
    )
    await db.commit()
    return out


async def unlock(
    request: Request, response: Response, db: AsyncSession, token: str, password: str
) -> None:
    visit = await open_link(request, db, token)
    link = visit.link
    if link.password_hash is None:
        return
    ip = client_ip(request)
    for name, key in (("share_unlock_link", str(link.id)), ("share_unlock_ip", ip)):
        limiter = _limiter(request, name)
        if not limiter.try_acquire(key):
            _event(db, request, link, "refused")
            await db.commit()
            raise rate_limited(limiter.retry_after_seconds(key))
    if not await verify_password(link.password_hash, password):
        _event(db, request, link, "password_failed")
        await db.commit()
        raise AppError(401, "share_password_invalid", "Wrong password")
    settings: Settings = request.app.state.settings
    secure = (request.headers.get("x-forwarded-proto") or request.url.scheme) == "https"
    response.set_cookie(
        COOKIE,
        unlock_value(settings, link),
        max_age=settings.wiki_share_unlock_hours * 3600,
        path=f"{PREFIX}{token}",
        httponly=True,
        secure=secure,
        samesite="lax",
    )
    await db.commit()


# --- the signed addresses of a page's pictures and files ------------------------------------------


def _file_sig(
    settings: Settings, link_id: uuid.UUID, page_id: uuid.UUID, file_id: uuid.UUID, exp: int
) -> str:
    message = f"{link_id}.{page_id}.{file_id}.{exp}".encode()
    return hmac.new(_key(settings, b"taylis-wiki-share-file"), message, hashlib.sha256).hexdigest()


def file_query(
    settings: Settings,
    link_id: uuid.UUID,
    page_id: uuid.UUID,
    file_id: uuid.UUID,
    *,
    now: float | None = None,
) -> dict[str, str]:
    exp = int((now or time.time()) + settings.wiki_share_file_url_seconds)
    return {
        "page": str(page_id),
        "exp": str(exp),
        "sig": _file_sig(settings, link_id, page_id, file_id, exp),
    }


def file_signed(
    settings: Settings,
    link_id: uuid.UUID,
    page_id: uuid.UUID,
    file_id: uuid.UUID,
    exp: int,
    sig: str,
) -> bool:
    if exp <= time.time() or len(sig) != 64:
        return False
    return hmac.compare_digest(_file_sig(settings, link_id, page_id, file_id, exp), sig)


def file_expired() -> AppError:
    return AppError(
        403, "share_file_expired", "This file's address has expired; open the page again"
    )


# --- a page ---------------------------------------------------------------------------------------


def _ref(page: WikiPage) -> SharedPageRef:
    return SharedPageRef(id=page.id, title=page.title, icon=page.icon)


async def _files(
    db: AsyncSession, request: Request, visit: Visit, page: WikiPage, ids: set[uuid.UUID]
) -> list[SharedFileOut]:
    if not ids:
        return []
    rows = (
        await db.execute(
            select(Attachment).where(
                Attachment.id.in_(list(ids)),
                Attachment.page_id == page.id,
                Attachment.status == "attached",
            )
        )
    ).scalars()
    settings: Settings = request.app.state.settings
    base = f"{PREFIX}{visit.token}/wiki/files/"
    out: list[SharedFileOut] = []
    for row in rows:
        query = urlencode(file_query(settings, visit.link.id, page.id, row.id))
        out.append(
            SharedFileOut(
                id=row.id,
                filename=row.filename,
                content_type=row.content_type,
                size_bytes=row.size_bytes,
                width=row.width,
                height=row.height,
                url=f"{base}{row.id}?{query}",
                download_url=f"{base}{row.id}?{query}&dl=1",
            )
        )
    out.sort(key=lambda f: str(f.id))
    return out


async def page(request: Request, db: AsyncSession, token: str, page_id: uuid.UUID) -> SharedPageOut:
    visit = await open_link(request, db, token)
    require_unlocked(request, visit)
    link, root, creator = visit.link, visit.page, visit.creator
    target = (await shares.covered(db, link, root, creator, [page_id])).get(page_id)
    if target is None:
        raise page_not_found()
    body = target.body or ""
    named = named_pages(body)
    shown = await shares.covered(db, link, root, creator, named | {target.id})
    clean = public_body(body, set(shown))
    # From the shared page down to the parent (each covered, since the target is).
    crumbs: list[SharedPageRef] = []
    if target.id != root.id:
        path = list(target.path or [])
        between = path[path.index(root.id) :]
        rows = {
            p.id: p
            for p in (await db.execute(select(WikiPage).where(WikiPage.id.in_(between)))).scalars()
        }
        crumbs = [_ref(rows[i]) for i in between if i in rows]
    children = await shares.covered_children(db, link, creator, target)
    file_ids = {
        u for u in (_uuid(m.group(1)) for m in ATTACHMENT_REF.finditer(clean)) if u is not None
    }
    if target.cover_attachment_id is not None:
        file_ids.add(target.cover_attachment_id)
    files = await _files(db, request, visit, target, file_ids)
    user_ids = {u for u in (_uuid(m) for m in MENTION_USER.findall(clean)) if u is not None}
    group_ids = {u for u in (_uuid(m) for m in MENTION_GROUP.findall(clean)) if u is not None}
    users: dict[str, str] = {}
    if user_ids:
        found = await db.execute(
            select(User.id, User.display_name, User.username).where(User.id.in_(list(user_ids)))
        )
        users = {str(r[0]): r[1] or r[2] for r in found.all()}
    groups: dict[str, str] = {}
    if group_ids:
        found_groups = await db.execute(
            select(UserGroup.id, UserGroup.name).where(UserGroup.id.in_(list(group_ids)))
        )
        groups = {str(r[0]): str(r[1]) for r in found_groups.all()}
    cover = target.cover_attachment_id
    out = SharedPageOut(
        id=target.id,
        parent_id=None if target.id == root.id else target.parent_id,
        title=target.title,
        icon=target.icon,
        body=clean,
        updated_at=target.updated_at,
        cover_attachment_id=cover
        if cover is not None and any(f.id == cover for f in files)
        else None,
        cover_offset=target.cover_offset,
        full_width=target.full_width,
        small_text=target.small_text,
        font=target.font,  # type: ignore[arg-type]
        breadcrumbs=crumbs,
        children=[_ref(c) for c in children],
        pages=[
            _ref(p)
            for p_id, p in sorted(shown.items(), key=lambda kv: str(kv[0]))
            if p_id != target.id
        ],
        files=files,
        users=users,
        groups=groups,
        expires_at=link.expires_at,
    )
    _event(db, request, link, "open", page_id=target.id)
    link.last_used_at = utcnow()
    await db.commit()
    return out


async def file(
    request: Request,
    db: AsyncSession,
    token: str,
    attachment_id: uuid.UUID,
    *,
    page_id: uuid.UUID,
    exp: int,
    sig: str,
    download: bool,
) -> Response:
    """A picture or file of a page the link shows, by the address the page's answer signed: a
    picture's display size (WebP, no metadata) when there is one, else the file — an image, a
    video or a sound inline, anything else (and `dl=1`) as an attachment; Range, nosniff,
    sandboxed. Never counted (a page link has no download limit)."""
    visit = await open_link(request, db, token, limit="wiki_share_file")
    require_unlocked(request, visit)
    settings: Settings = request.app.state.settings
    if not file_signed(settings, visit.link.id, page_id, attachment_id, exp, sig):
        raise file_expired()
    target = (await shares.covered(db, visit.link, visit.page, visit.creator, [page_id])).get(
        page_id
    )
    attachment = await db.get(Attachment, attachment_id)
    if (
        target is None
        or attachment is None
        or attachment.page_id != target.id
        or attachment.status != "attached"
    ):
        raise AppError(404, "attachment_not_found", "Attachment not found")
    await db.commit()
    blobs = request.app.state.blobs
    content_type = attachment.content_type
    if not download and attachment.display_key is not None:
        return StreamingResponse(
            attachments.stream(blobs, attachment.display_key),
            headers={
                "Content-Type": "image/webp",
                "Content-Disposition": "inline",
                "Content-Security-Policy": "sandbox",
            },
        )
    if not download and content_type == "image/gif":
        # As the drive's display (REVIEW-v0.1.82 #4): a GIF without its comments and extensions.
        return StreamingResponse(
            gifclean.scrub(attachments.stream(blobs, attachment.storage_key)),
            headers={
                "Content-Type": "image/gif",
                "Content-Disposition": "inline",
                "Content-Security-Policy": "sandbox",
            },
        )
    inline = not download and (
        content_type in attachments.INLINE_TYPES
        or content_type.startswith("video/")
        or content_type.startswith("audio/")
    )
    headers = {
        "Content-Disposition": attachments.disposition(attachment.filename, inline=inline),
        "Content-Type": attachments.served_type(content_type),
        "Content-Length": str(attachment.size_bytes),
        "Content-Security-Policy": "sandbox",
        "Accept-Ranges": "bytes",
        "ETag": f'"{attachment.id}"',
    }
    return attachments.ranged_response(
        blobs,
        attachment.storage_key,
        attachment.size_bytes,
        headers,
        range_header=request.headers.get("range"),
        if_range=request.headers.get("if-range"),
        head=request.method == "HEAD",
    )


def limiters(settings: Settings) -> dict[str, RateLimiter]:
    """The public files per address, new links per person (app.state.limiters); the rest are the
    drive's (app.modules.drive.public.limiters)."""
    return {
        "wiki_share_file": RateLimiter(settings.wiki_share_file_rate_limit_per_ip),
        "wiki_link_create": RateLimiter(settings.wiki_link_create_rate_limit_per_user),
    }
