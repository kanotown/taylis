import hashlib
import logging
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Db
from app.core.errors import rate_limited, request_locale
from app.core.time import utcnow
from app.modules.auth.deps import CurrentUser
from app.modules.users.models import User
from app.modules.wiki import favorites, follows, info, service, templates, visits
from app.modules.wiki.db_schemas import PageDuplicateOut
from app.modules.wiki.schemas import (
    AccessOut,
    AccessUpdate,
    AdminPageOut,
    ChangesOut,
    FavoriteIn,
    FavoritesOut,
    FollowOut,
    MoveOut,
    PageActivityPage,
    PageConflictResponse,
    PageContentSave,
    PageCreate,
    PageDuplicate,
    PageInfoOut,
    PageItem,
    PageMeta,
    PageMove,
    PageOut,
    PageRef,
    PageRevisionMeta,
    PageRevisionOut,
    PageRevisionPage,
    PageRevisionRestore,
    PageRevisionUpdate,
    PageSaveOut,
    PageUpdate,
    RecentPagesOut,
    ResolveIn,
    TemplateApply,
    TemplatesOut,
    TreeOut,
)

router = APIRouter(tags=["wiki"])
log = logging.getLogger(__name__)

# docs/WIKI.md §11.2. Every page path answers 404 page_not_found for a page the caller cannot
# read (access.require_level), whether or not it exists.


def _limit_saves(request: Request, user: User) -> None:
    """The same budget as canvases: 120 saves per user per minute (CANVAS.md §4.3)."""
    limiter = request.app.state.limiters["canvas_save"]
    key = str(user.id)
    if not limiter.try_acquire(key):
        raise rate_limited(limiter.retry_after_seconds(key))


def files(request: Request) -> service.FileStore:
    """M145: where a template's or a copy's files are copied."""
    return service.FileStore(blobs=request.app.state.blobs, settings=request.app.state.settings)


def _matches(if_none_match: str | None, etag: str) -> bool:
    return if_none_match is not None and etag in [t.strip() for t in if_none_match.split(",")]


@router.get(
    "/wiki/tree",
    response_model=TreeOut,
    responses={304: {"description": "If-None-Match matched (ETag)"}},
)
async def wiki_tree(
    user: CurrentUser,
    db: Db,
    response: Response,
    if_none_match: str | None = Header(default=None),
) -> TreeOut | Response:
    """Every page I can read (not database rows) with my level, and the change feed's cursor.
    The ETag is a hash of the answer."""
    out = await service.tree(db, user)
    etag = '"' + hashlib.sha256(out.model_dump_json().encode()).hexdigest()[:32] + '"'
    if _matches(if_none_match, etag):
        return Response(status_code=304, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return out


@router.get("/wiki/changes", response_model=ChangesOut)
async def wiki_changes(
    user: CurrentUser, db: Db, since: int = Query(ge=0, description="The last cursor")
) -> ChangesOut:
    """The tree's changes after `since` (SYNC_PROTOCOL.md §17): pages I can read that changed,
    and ids to drop. `reset`: read GET /wiki/tree again."""
    return await service.changes(db, user, since)


@router.get("/wiki/trash", response_model=list[PageMeta])
async def wiki_trash(user: CurrentUser, db: Db) -> list[PageMeta]:
    """Pages in the trash (as the root of what went together) that I have full access to."""
    return await service.list_trash(db, user)


@router.post(
    "/wiki/pages",
    response_model=PageOut,
    status_code=201,
    responses={200: {"model": PageOut, "description": "A retry: the page made before"}},
)
async def create_page(
    user: CurrentUser, body: PageCreate, db: Db, request: Request, response: Response
) -> PageOut:
    """A new page: under a page I can edit, or (not guests) at the top level with `access`.
    From a built-in template (`template_key`) or a page template I can read (`template_page_id`,
    404 template_not_found): the placeholders are put in with `tz`, the files copied.
    `is_template`: a page template (top level, not guests)."""
    _limit_saves(request, user)
    page, created = await service.create(db, user, body, files=files(request))
    response.status_code = 201 if created else 200
    return page


@router.get("/wiki/templates", response_model=TemplatesOut)
async def wiki_templates(user: CurrentUser, db: Db) -> TemplatesOut:
    """M145 (WIKI.md §22.3): the page templates I can read (not in the tree) and the built-in
    templates, for the gallery and the sidebar's 「テンプレート」."""
    return await templates.list_templates(db, user)


@router.post("/wiki/pages/{page_id}/apply-template", response_model=PageOut)
async def apply_page_template(
    page_id: UUID, user: CurrentUser, body: TemplateApply, db: Db, request: Request
) -> PageOut:
    """M145: 「テンプレートから始める」 on an empty page (edit): the template's body (placeholders
    put in, files copied), and its title and icon when the page has none. 409
    wiki_page_not_empty."""
    _limit_saves(request, user)
    return await templates.apply_template(db, user, page_id, body, files=files(request))


@router.post(
    "/wiki/pages/{page_id}/duplicate",
    response_model=PageDuplicateOut,
    status_code=201,
    responses={200: {"model": PageDuplicateOut, "description": "A retry: the copy made before"}},
)
async def duplicate_page(
    page_id: UUID,
    user: CurrentUser,
    body: PageDuplicate,
    db: Db,
    request: Request,
    response: Response,
) -> PageDuplicateOut:
    """M145: 「複製」 (beside the original) and 「テンプレートとして保存」 (`as_template`): the
    title, icon, body, files (copied) and a row's values; not the subpages. Read the original,
    edit where the copy goes. 400 wiki_cannot_duplicate for a database."""
    _limit_saves(request, user)
    page, row, created = await templates.duplicate(
        db, user, page_id, body, files=files(request), locale=request_locale(request)
    )
    response.status_code = 201 if created else 200
    return PageDuplicateOut(page=page, row=row)


@router.post("/wiki/pages/resolve", response_model=list[PageRef])
async def resolve_pages(user: CurrentUser, body: ResolveIn, db: Db) -> list[PageRef]:
    """Titles for `page:` links: only the pages I can read (the others: 「表示できないページ」)."""
    return await service.resolve_refs(db, user, body.ids)


@router.get("/wiki/pages/lookup", response_model=list[PageRef])
async def lookup_pages(
    user: CurrentUser,
    db: Db,
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
) -> list[PageRef]:
    """The `[[` suggestions: pages I can read whose title contains `q`."""
    return await service.lookup(db, user, q, limit)


@router.get(
    "/wiki/pages/{page_id}",
    response_model=PageOut,
    responses={304: {"description": "If-None-Match matched the version (ETag)"}},
)
async def get_page(
    page_id: UUID,
    user: CurrentUser,
    db: Db,
    response: Response,
    if_none_match: str | None = Header(default=None),
) -> PageOut | Response:
    """The page with its body, head_rev_id, my level, breadcrumbs and child pages. ETag is the
    version and my level (M228: and whether I follow it; M236: `-p` when a public link shows
    it). M224: reading it is a visit of mine (my 「最近」, GET /wiki/recent; written at most once
    every 10 minutes, 304 too)."""
    page = await service.get_page(db, user, page_id)
    await _record_visit(db, user, page_id)
    follow = "-f" if page.following else ""
    etag = f'"v{page.version}-{page.my_level}{follow}{"-p" if page.public_link else ""}"'
    if _matches(if_none_match, etag):
        return Response(status_code=304, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return page


async def _record_visit(db: AsyncSession, user: User, page_id: UUID) -> None:
    """M224: a failed write of a visit never fails the read (it is said in the log)."""
    try:
        await visits.record(db, user.id, page_id, utcnow())
        await db.commit()
    except SQLAlchemyError:
        await db.rollback()
        log.warning("could not record a visit of wiki page %s", page_id, exc_info=True)


@router.put(
    "/wiki/pages/{page_id}/content",
    response_model=PageSaveOut,
    responses={409: {"model": PageConflictResponse}},
)
async def save_page_content(
    page_id: UUID, user: CurrentUser, body: PageContentSave, db: Db, request: Request
) -> PageSaveOut:
    """Save the whole body written on `base_rev_id` (as a canvas, CANVAS.md §4.4); edit level.
    409 page_conflict / page_base_expired."""
    _limit_saves(request, user)
    return await service.save_content(db, user, page_id, body)


@router.patch("/wiki/pages/{page_id}", response_model=PageOut)
async def update_page(page_id: UUID, user: CurrentUser, body: PageUpdate, db: Db) -> PageOut:
    """Title, icon and (M145) `is_template` (edit level). 400 wiki_template_invalid: a page
    template is a top-level page without subpages, a row template a row of its database.
    M157 (WIKI.md §33): the cover and its position, 全幅・小さな文字・フォント (edit), and
    `locked` (full: 403 page_manage_restricted otherwise). A locked page refuses everything but
    the lock (409 wiki_page_locked) unless the same request unlocks it; 400 invalid_page_cover."""
    return await service.update(db, user, page_id, body)


@router.get("/wiki/favorites", response_model=FavoritesOut)
async def wiki_favorites(user: CurrentUser, db: Db) -> FavoritesOut:
    """M157 (WIKI.md §33): my 「お気に入り」 in my order, only the live pages I can read now."""
    return await favorites.list_favorites(db, user)


@router.get("/wiki/recent", response_model=RecentPagesOut)
async def wiki_recent(
    user: CurrentUser,
    db: Db,
    limit: int = Query(default=info.DEFAULT_RECENT, ge=1, le=info.MAX_RECENT),
) -> RecentPagesOut:
    """M224 (WIKI.md §34.3-6): the pages I opened lately (GET /wiki/pages/{id}), the newest
    first: only the live pages I can read now (rows and templates too). Nobody else's."""
    return await info.recent(db, user, limit)


@router.get("/wiki/pages/{page_id}/info", response_model=PageInfoOut)
async def wiki_page_info(page_id: UUID, user: CurrentUser, db: Db) -> PageInfoOut:
    """M224 「ページの情報」 (anyone who can read it): created and last changed, the number of
    versions, of pages I can read linking here and of child pages, the authors of its versions,
    and how many people opened it in the last 30 days and how often — counts, never who."""
    return await info.page_info(db, user, page_id)


@router.get("/wiki/pages/{page_id}/activity", response_model=PageActivityPage)
async def wiki_page_activity(
    page_id: UUID,
    user: CurrentUser,
    db: Db,
    cursor: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=info.MAX_ACTIVITY),
) -> PageActivityPage:
    """M224 「ページの記録」 (WIKI.md §7.2; anyone who can read it): edits (a run of one person's
    versions is one entry), title, icon, place, trash, lock and a database's properties and
    views, the newest first, `created` last; changes of access only for people with full access.
    A former parent I cannot read has no id or title."""
    return await info.activity(db, user, page_id, cursor=cursor, limit=limit)


@router.put(
    "/wiki/pages/{page_id}/favorite",
    response_model=FavoritesOut,
    responses={201: {"model": FavoritesOut, "description": "Starred now"}},
)
async def favorite_page(
    page_id: UUID,
    user: CurrentUser,
    db: Db,
    response: Response,
    body: FavoriteIn | None = None,
) -> FavoritesOut:
    """M157: star a page I can read (at the end of my list; 201), or move a starred one just
    before / after another of mine (200). Answers my whole list; wiki.favorites.updated to me."""
    out, created = await favorites.set_favorite(db, user, page_id, body or FavoriteIn())
    response.status_code = 201 if created else 200
    return out


@router.delete("/wiki/pages/{page_id}/favorite", response_model=FavoritesOut)
async def unfavorite_page(page_id: UUID, user: CurrentUser, db: Db) -> FavoritesOut:
    """M157: take a page out of my favorites (no change when it was not there)."""
    return await favorites.remove_favorite(db, user, page_id)


@router.put(
    "/wiki/pages/{page_id}/follow",
    response_model=FollowOut,
    responses={201: {"model": FollowOut, "description": "Followed now"}},
)
async def follow_page(page_id: UUID, user: CurrentUser, db: Db, response: Response) -> FollowOut:
    """M228 (WIKI.md §34.3-9) 「フォロー」: someone else's saves of the page become activity items
    page_update of mine (never a push), and its new comments page_comment. A page I can read
    (404 otherwise); 201 when followed now, 200 when I already did (making a page and commenting
    on one follow it by themselves). wiki.follow.updated to me."""
    out, created = await follows.follow(db, user, page_id)
    response.status_code = 201 if created else 200
    return out


@router.delete("/wiki/pages/{page_id}/follow", response_model=FollowOut)
async def unfollow_page(page_id: UUID, user: CurrentUser, db: Db) -> FollowOut:
    """M228 「フォローをやめる」 (no change when I did not follow it; a later comment of mine
    follows it again). wiki.follow.updated to me."""
    return await follows.unfollow(db, user, page_id)


@router.post("/wiki/pages/{page_id}/move", response_model=MoveOut)
async def move_page(page_id: UUID, user: CurrentUser, body: PageMove, db: Db) -> MoveOut:
    """Move under another page or to the top level (full here, edit there). `dry_run` says who
    would gain or lose access; `keep_access` keeps it as it is."""
    return await service.move(db, user, page_id, body)


@router.delete("/wiki/pages/{page_id}", status_code=204)
async def trash_page(page_id: UUID, user: CurrentUser, db: Db) -> Response:
    """To the trash with everything below it (full access; 30 days)."""
    await service.trash(db, user, page_id)
    return Response(status_code=204)


@router.post("/wiki/pages/{page_id}/restore", response_model=PageOut)
async def restore_page(page_id: UUID, user: CurrentUser, db: Db) -> PageOut:
    """Back from the trash with what went with it (full access)."""
    return await service.restore(db, user, page_id)


@router.get("/wiki/pages/{page_id}/access", response_model=AccessOut)
async def get_page_access(page_id: UUID, user: CurrentUser, db: Db) -> AccessOut:
    """Who has access: the page's own entries and the effective ones with where they come from."""
    return await service.get_access(db, user, page_id)


@router.put("/wiki/pages/{page_id}/access", response_model=AccessOut)
async def set_page_access(
    page_id: UUID, user: CurrentUser, body: AccessUpdate, db: Db
) -> AccessOut:
    """Replace the page's own entries and inherit_access (full access, not guests). 409
    page_last_manager when nobody could manage it afterwards."""
    return await service.set_access(db, user, page_id, body)


@router.get("/wiki/pages/{page_id}/backlinks", response_model=list[PageItem])
async def page_backlinks(page_id: UUID, user: CurrentUser, db: Db) -> list[PageItem]:
    """Pages I can read whose body links here."""
    return await service.backlinks(db, user, page_id)


@router.get(
    "/wiki/pages/{page_id}/export",
    response_class=Response,
    responses={
        200: {
            "content": {"text/markdown": {}, "application/zip": {}},
            "description": "The page as Markdown, or with subtree=true a ZIP",
        }
    },
)
async def export_page(
    page_id: UUID,
    user: CurrentUser,
    db: Db,
    subtree: bool = Query(default=False, description="A ZIP with the pages below I can read"),
) -> Response:
    content, media_type, name = await service.export(db, user, page_id, subtree=subtree)
    return Response(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"export\"; filename*=UTF-8''{quote(name)}"
            ),
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/wiki/pages/{page_id}/revisions", response_model=PageRevisionPage)
async def list_page_revisions(
    page_id: UUID,
    user: CurrentUser,
    db: Db,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
) -> PageRevisionPage:
    return await service.list_revisions(db, user, page_id, cursor=cursor, limit=limit)


@router.get("/wiki/pages/{page_id}/revisions/{revision_id}", response_model=PageRevisionOut)
async def get_page_revision(
    page_id: UUID, revision_id: UUID, user: CurrentUser, db: Db
) -> PageRevisionOut:
    return await service.get_revision(db, user, page_id, revision_id)


@router.post("/wiki/pages/{page_id}/revisions/{revision_id}/restore", response_model=PageOut)
async def restore_page_revision(
    page_id: UUID,
    revision_id: UUID,
    user: CurrentUser,
    body: PageRevisionRestore,
    db: Db,
    request: Request,
) -> PageOut:
    """That version's body as a new version (edit level)."""
    _limit_saves(request, user)
    return await service.restore_revision(db, user, page_id, revision_id, body)


@router.patch("/wiki/pages/{page_id}/revisions/{revision_id}", response_model=PageRevisionMeta)
async def label_page_revision(
    page_id: UUID, revision_id: UUID, user: CurrentUser, body: PageRevisionUpdate, db: Db
) -> PageRevisionMeta:
    return await service.label_revision(db, user, page_id, revision_id, body)


@router.delete("/wiki/pages/{page_id}/revisions/{revision_id}", response_model=PageRevisionMeta)
async def erase_page_revision(
    page_id: UUID, revision_id: UUID, user: CurrentUser, db: Db
) -> PageRevisionMeta:
    """Erase a version's body (full access). Audited."""
    return await service.erase_revision(db, user, page_id, revision_id)


@router.get("/admin/wiki/pages", response_model=list[AdminPageOut])
async def admin_list_pages(user: CurrentUser, db: Db) -> list[AdminPageOut]:
    """Administrators: every page's title and who has access (no bodies), the trash too."""
    return await service.admin_list(db, user)


@router.post(
    "/admin/wiki/pages/{page_id}/takeover",
    response_model=PageOut | None,
)
async def admin_takeover_page(page_id: UUID, user: CurrentUser, db: Db) -> PageOut | None:
    """Administrators: give myself full access to the page (audited as wiki.access_takeover).
    null when the page is in the trash."""
    return await service.takeover(db, user, page_id)


@router.delete("/admin/wiki/pages/{page_id}", status_code=204)
async def admin_purge_page(page_id: UUID, user: CurrentUser, db: Db) -> Response:
    """Administrators: empty a page in the trash (with what went with it) now. Audited."""
    await service.admin_purge(db, user, page_id)
    return Response(status_code=204)
