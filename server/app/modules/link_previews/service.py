"""Link previews (M11g): one URL in, cached Open Graph data out. The fetcher is injected (app
state) so tests never touch the network; rejected URLs raise 400 and are not cached."""

import hashlib
import logging
from datetime import timedelta
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import bad_request
from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.link_previews import repository as repo
from app.modules.link_previews.fetcher import (
    Fetcher,
    PreviewError,
    UrlNotAllowed,
    validate_public_url,
)
from app.modules.link_previews.models import LinkPreview
from app.modules.link_previews.parser import PageMeta, parse_page
from app.modules.link_previews.schemas import LinkPreviewOut
from app.modules.link_previews.x_posts import is_blank_page, oembed_url, parse_oembed

log = logging.getLogger("app.link_previews")
MAX_URL_LENGTH = 2048


def normalize_url(url: str) -> str:
    """Drop the fragment; the rest (query included) identifies the page."""
    parts = urlsplit(url.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc, parts.path or "/", parts.query, ""))


def to_out(row: LinkPreview) -> LinkPreviewOut:
    return LinkPreviewOut(
        url=row.url,
        status="ok" if row.status == "ok" else "failed",
        title=row.title,
        description=row.description,
        image_url=row.image_url,
        site_name=row.site_name,
        fetched_at=row.fetched_at,
    )


async def _read(url: str, fetch: Fetcher) -> PageMeta:
    """The page's data; a post on X, linked directly or through a redirect, comes from oEmbed."""
    post = oembed_url(url)
    if post is None:
        final_url, html = await fetch(url)
        post = oembed_url(final_url)
        if post is None:
            meta = parse_page(html, final_url)
            blank = is_blank_page(final_url, meta.title, meta.description)
            return PageMeta() if blank else meta
    _, answer = await fetch(post)
    return parse_oembed(answer)


async def get_preview(
    db: AsyncSession, url: str, *, settings: Settings, fetch: Fetcher
) -> LinkPreviewOut:
    if len(url) > MAX_URL_LENGTH:
        raise bad_request("url_not_allowed", "Link is too long")
    try:
        normalized = normalize_url(url)
        await validate_public_url(normalized)
    except ValueError as exc:  # a malformed host or port ("http://[::1/", ":99999")
        raise bad_request("url_not_allowed", "This link cannot be previewed") from exc
    except UrlNotAllowed as exc:
        raise bad_request(exc.code, str(exc)) from exc
    except PreviewError:
        pass  # DNS failures are cached as a failed preview below
    key = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    now = utcnow()
    cached = await repo.get(db, key)
    if cached is not None:
        ttl = timedelta(
            hours=settings.link_preview_ttl_hours
            if cached.status == "ok"
            else settings.link_preview_negative_ttl_hours
        )
        # Cards that say only "X", stored before posts were read from oEmbed, are read again.
        blank = cached.status == "ok" and is_blank_page(
            cached.url, cached.title, cached.description
        )
        if cached.fetched_at + ttl > now and not blank:
            return to_out(cached)
    row = LinkPreview(url_hash=key, url=normalized, status="failed", fetched_at=now)
    try:
        meta = await _read(normalized, fetch)
        if meta.title or meta.description:
            row.status = "ok"
            row.title = meta.title
            row.description = meta.description
            row.image_url = meta.image_url if (meta.image_url or "").startswith("http") else None
            row.site_name = meta.site_name
    except UrlNotAllowed as exc:  # a redirect went somewhere private: refuse, remember nothing
        raise bad_request(exc.code, str(exc)) from exc
    except PreviewError as exc:
        log.info("link preview failed for %s: %s", normalized, exc.code)
    except Exception as exc:  # network / TLS / decoding problems: cached as failed
        log.info("link preview failed for %s: %s", normalized, type(exc).__name__)
    saved = await repo.put(db, row)
    await db.commit()
    return to_out(saved)
