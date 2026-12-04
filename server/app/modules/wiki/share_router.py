"""Docs pages' public links' HTTP API (M236, docs/WIKI.md §34.25): the signed-in side (making,
listing and revoking a page's links, their events, the administrators' list and switches) and the
public side (/shares/{token}/wiki…, no sign-in)."""

from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from app.core.db import Db
from app.core.errors import rate_limited
from app.core.roles import ensure_capability
from app.modules.auth.deps import CurrentUser
from app.modules.wiki import public, shares
from app.modules.wiki.share_schemas import (
    SharedPageOut,
    SharedWikiInfoOut,
    SharedWikiUnlockIn,
    WikiPageLinksOut,
    WikiShareEventListOut,
    WikiShareLinkCreate,
    WikiShareLinkCreatedOut,
    WikiShareLinkListOut,
    WikiShareSettingsOut,
    WikiShareSettingsPatch,
)

router = APIRouter(tags=["wiki"])
public_router = APIRouter(tags=["shares"])


# --- the signed-in side ------------------------------------------------------------------------


@router.post("/wiki/pages/{page_id}/links", response_model=WikiShareLinkCreatedOut, status_code=201)
async def create_page_link(
    page_id: UUID, data: WikiShareLinkCreate, request: Request, user: CurrentUser, db: Db
) -> WikiShareLinkCreatedOut:
    """「リンクで公開」: a read-only link to the page (and, with `subtree`, the pages below it that
    I have full access to). Its address is in this answer only. Full access, not a guest: 404
    page_not_found, 403 page_manage_restricted / guest_restricted / wiki_links_disabled, 409
    wiki_link_not_page (a database, a row or a template), 422 share_link_expiry_too_long /
    share_link_password_required."""
    limiter = request.app.state.limiters["wiki_link_create"]
    if not limiter.try_acquire(str(user.id)):
        raise rate_limited(limiter.retry_after_seconds(str(user.id)))
    return await shares.create_link(db, user, request.app.state.settings, page_id, data)


@router.get("/wiki/pages/{page_id}/links", response_model=WikiPageLinksOut)
async def page_links(
    page_id: UUID, request: Request, user: CurrentUser, db: Db
) -> WikiPageLinksOut:
    """The page's links that are not revoked and what the dialog may offer (full access: 403
    page_manage_restricted below it)."""
    return await shares.page_links(db, user, request.app.state.settings, page_id)


@router.delete("/wiki/links/{link_id}", status_code=204)
async def revoke_page_link(link_id: UUID, user: CurrentUser, db: Db) -> Response:
    """For good: its creator, anyone with full access to the page, an administrator."""
    await shares.revoke_link(db, user, link_id)
    return Response(status_code=204)


@router.get("/wiki/links/{link_id}/events", response_model=WikiShareEventListOut)
async def page_link_events(
    link_id: UUID,
    user: CurrentUser,
    db: Db,
    cursor: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=100, ge=1, le=200),
) -> WikiShareEventListOut:
    """How the link was used, newest first (kept 180 days)."""
    return await shares.link_events(db, user, link_id, cursor, limit)


@router.get("/admin/wiki/links", response_model=WikiShareLinkListOut)
async def admin_page_links(
    user: CurrentUser,
    db: Db,
    cursor: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=100, ge=1, le=200),
) -> WikiShareLinkListOut:
    """Administrators (docs.admin): every link that is not revoked (titles, never bodies)."""
    return await shares.all_links(db, user, cursor, limit)


@router.delete("/admin/wiki/links/{link_id}", status_code=204)
async def admin_revoke_page_link(link_id: UUID, user: CurrentUser, db: Db) -> Response:
    """Administrators: audited as wiki.link_revoked with by_admin."""
    await shares.revoke_link(db, user, link_id, as_admin=True)
    return Response(status_code=204)


@router.get("/admin/wiki/link-settings", response_model=WikiShareSettingsOut)
async def get_page_link_settings(
    request: Request, user: CurrentUser, db: Db
) -> WikiShareSettingsOut:
    ensure_capability(user, "docs.admin")
    return shares.settings_out(await shares.policy(db), request.app.state.settings)


@router.patch("/admin/wiki/link-settings", response_model=WikiShareSettingsOut)
async def patch_page_link_settings(
    data: WikiShareSettingsPatch, request: Request, user: CurrentUser, db: Db
) -> WikiShareSettingsOut:
    """The workspace's switch for the links, the longest expiry (null: none required) and whether
    a password is required; audited as workspace.settings_updated."""
    return await shares.update_settings(db, user, request.app.state.settings, data)


# --- the public side (no sign-in) ----------------------------------------------------------------


@public_router.get("/shares/{token}/wiki", response_model=SharedWikiInfoOut)
async def shared_wiki_info(token: str, request: Request, db: Db) -> SharedWikiInfoOut:
    """A page link: 404 share_link_not_found (unknown), 410 share_link_unavailable (revoked,
    expired or stopped); a password link tells nothing more until unlocked."""
    return await public.info(request, db, token)


@public_router.post("/shares/{token}/wiki/unlock", status_code=204)
async def shared_wiki_unlock(
    token: str, data: SharedWikiUnlockIn, request: Request, db: Db
) -> Response:
    """The password: 204 with the unlock cookie (12 hours), 401 share_password_invalid, 429 after
    10 tries in 10 minutes for the link or 20 a minute from one address."""
    response = Response(status_code=204)
    await public.unlock(request, response, db, token, data.password)
    return response


@public_router.get("/shares/{token}/wiki/pages/{page_id}", response_model=SharedPageOut)
async def shared_wiki_page(token: str, page_id: UUID, request: Request, db: Db) -> SharedPageOut:
    """A page the link shows, read only (404 page_not_found for any other)."""
    return await public.page(request, db, token, page_id)


@public_router.get(
    "/shares/{token}/wiki/files/{attachment_id}",
    operation_id="shared_wiki_file_api_v1_shares__token__wiki_files__attachment_id__get",
)
@public_router.head(
    "/shares/{token}/wiki/files/{attachment_id}",
    operation_id="shared_wiki_file_api_v1_shares__token__wiki_files__attachment_id__head",
)
async def shared_wiki_file(
    token: str,
    attachment_id: UUID,
    request: Request,
    db: Db,
    page: UUID = Query(),
    exp: int = Query(),
    sig: str = Query(max_length=64),
    dl: bool = Query(default=False),
) -> Response:
    """A picture or file of the page, by the signed address in the page's answer (403
    share_file_expired once it is old: read the page again)."""
    return await public.file(
        request, db, token, attachment_id, page_id=page, exp=exp, sig=sig, download=dl
    )
