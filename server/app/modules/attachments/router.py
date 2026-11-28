from uuid import UUID

from fastapi import APIRouter, File, Header, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse

from app.core.db import Db
from app.core.errors import not_found, rate_limited
from app.modules.attachments import service
from app.modules.attachments.schemas import AttachmentOut, FileListOut
from app.modules.auth.deps import CurrentUser

router = APIRouter(tags=["attachments"])


@router.post("/attachments", response_model=AttachmentOut, status_code=201)
async def upload(
    request: Request, user: CurrentUser, db: Db, file: UploadFile = File(...)
) -> AttachmentOut:
    limiter = request.app.state.limiters["upload"]
    key = str(user.id)
    if not limiter.try_acquire(key):
        raise rate_limited(limiter.retry_after_seconds(key))
    out = await service.upload(db, user, file, request.app.state.settings, request.app.state.blobs)
    if out.preview is not None and out.preview.status == "pending":
        request.app.state.preview_wake.set()  # M108: the preview loop starts on it now
    return out


@router.get("/files", response_model=FileListOut)
async def list_files(
    user: CurrentUser,
    db: Db,
    channel_id: UUID | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
) -> FileListOut:
    """M11i: attached files in my channels (optionally one channel), newest first."""
    return await service.list_files(
        db, user, channel_id=channel_id, query=q, cursor=cursor, limit=limit
    )


@router.get("/attachments/{attachment_id}", response_model=AttachmentOut)
async def get_attachment(attachment_id: UUID, user: CurrentUser, db: Db) -> AttachmentOut:
    row = await service.get_for_access(db, user, attachment_id)
    return await service.attachment_out_for(db, user, row)


# GET and HEAD as two routes with their own operation ids (as the share links' content).
@router.get(
    "/attachments/{attachment_id}/content",
    operation_id="download_api_v1_attachments__attachment_id__content_get",
)
@router.head(
    "/attachments/{attachment_id}/content",
    operation_id="download_api_v1_attachments__attachment_id__content_head",
)
async def download(
    attachment_id: UUID,
    request: Request,
    user: CurrentUser,
    db: Db,
    inline: bool = Query(default=False),
) -> Response:
    """The file (M160: one byte range with Range, 206; a resumed download, a video's seek). HEAD:
    the same headers without the bytes (2026-10-27, docs/PREVIEWS.md §12)."""
    attachment = await service.get_for_access(db, user, attachment_id)
    return service.ranged_response(
        request.app.state.blobs,
        attachment.storage_key,
        attachment.size_bytes,
        service.content_headers(attachment, inline=inline),
        range_header=request.headers.get("range"),
        if_range=request.headers.get("if-range"),
        head=request.method == "HEAD",
    )


# M193: a thumbnail or a document's first page can be made again under the same URL (the
# attachment's id), so an hour as before (docs/PREVIEWS.md §17), never `immutable`; with an ETag
# (the bytes' hash) a copy past its hour comes back as a 304, not as the bytes again.
DERIVED_IMAGE_CACHE = "private, max-age=3600"


@router.get(
    "/attachments/{attachment_id}/thumbnail",
    responses={304: {"description": "If-None-Match matched the thumbnail's ETag"}},
)
async def thumbnail(
    attachment_id: UUID,
    request: Request,
    user: CurrentUser,
    db: Db,
    if_none_match: str | None = Header(default=None),
) -> Response:
    """An image's thumbnail (at most 512 px) or (M79) a video's poster: a JPEG, or a WebP with its
    alpha when the image has see-through pixels (docs/PREVIEWS.md §17); Content-Type says which.
    ETag: the bytes' hash; If-None-Match → 304 (M193)."""
    attachment = await service.get_for_access(db, user, attachment_id)
    if attachment.thumbnail_key is None:
        raise not_found("thumbnail_not_found", "This attachment has no thumbnail")
    return await service.derived_image_response(
        request.app.state.blobs,
        attachment.thumbnail_key,
        cache=DERIVED_IMAGE_CACHE,
        if_none_match=if_none_match,
    )


@router.get(
    "/attachments/{attachment_id}/preview/thumbnail",
    responses={304: {"description": "If-None-Match matched the preview's ETag"}},
)
async def preview_thumbnail(
    attachment_id: UUID,
    request: Request,
    user: CurrentUser,
    db: Db,
    if_none_match: str | None = Header(default=None),
) -> Response:
    """M108: the first page of a document's preview (WebP). ETag: the bytes' hash; If-None-Match
    → 304 (M193)."""
    attachment = await service.get_for_access(db, user, attachment_id)
    if attachment.preview_status != "ready" or attachment.preview_thumb_key is None:
        raise not_found("preview_not_found", "This attachment has no preview")
    return await service.derived_image_response(
        request.app.state.blobs,
        attachment.preview_thumb_key,
        cache=DERIVED_IMAGE_CACHE,
        if_none_match=if_none_match,
        media_type="image/webp",
    )


@router.get("/attachments/{attachment_id}/preview/pdf")
async def preview_pdf(
    attachment_id: UUID, request: Request, user: CurrentUser, db: Db
) -> StreamingResponse:
    """M108: every page of a document's preview as a PDF (the converter's, or a PDF upload
    itself). Inline, and sandboxed by CSP (SECURITY.md §4 「文書のプレビュー」)."""
    attachment = await service.get_for_access(db, user, attachment_id)
    if attachment.preview_status != "ready":
        raise not_found("preview_not_found", "This attachment has no preview")
    key = attachment.preview_pdf_key or attachment.storage_key
    return StreamingResponse(
        service.stream(request.app.state.blobs, key),
        headers=service.preview_pdf_headers(attachment),
    )
