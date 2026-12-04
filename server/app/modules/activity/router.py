from datetime import datetime

from fastapi import APIRouter, Query

from app.core.db import Db
from app.modules.activity import service
from app.modules.activity.schemas import (
    ActivityFilter,
    ActivityItemsReadIn,
    ActivityListOut,
    ActivityReadIn,
    ActivitySummaryOut,
)
from app.modules.auth.deps import CurrentUser

router = APIRouter(tags=["activity"])

# M76 (CANVAS.md §20): kinds only a client that names them gets (the phones before M77 fail on
# an item without `message`); the summary counts them only then, so the badge matches the list.
Include = Query(
    default=[],
    description=(
        "Extra kinds this client shows (repeat for several): canvas_mention (M76), "
        "reservation (M112), page_mention and page_shared (M120), lending (M169), "
        "page_comment (M226), page_update (M228, under all only). "
        "Unknown values are ignored."
    ),
)


@router.get("/activity", response_model=ActivityListOut)
async def list_activity(
    user: CurrentUser,
    db: Db,
    filter: ActivityFilter = "all",
    cursor: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    include: list[str] = Include,
) -> ActivityListOut:
    """Mentions of me, reactions to my messages and replies in threads I follow, newest first
    (M39); with `include=canvas_mention`, canvases that mention me too (M76, under all and
    mentions); with `include=reservation`, reservation notices (M112, under all); with
    `include=lending`, equipment notices (M169, under all)."""
    return await service.list_activity(
        db, user, kind=filter, cursor=cursor, limit=limit, include=include
    )


@router.get("/activity/summary", response_model=ActivitySummaryOut)
async def activity_summary(
    user: CurrentUser, db: Db, include: list[str] = Include
) -> ActivitySummaryOut:
    """The activity tab's badge: items after my read position (the `include`d kinds too), less
    mentions and thread replies already read in their conversation (MOBILE_UI.md §6.4)."""
    return await service.summary(db, user, include)


@router.put("/activity/read", response_model=ActivitySummaryOut)
async def mark_activity_read(
    user: CurrentUser,
    body: ActivityReadIn,
    db: Db,
    include: list[str] = Include,
) -> ActivitySummaryOut:
    """Everything up to `read_at` is read (it only moves forward); every kind shares the one
    position."""
    return await service.mark_read(db, user, body.read_at, include)


@router.put("/activity/items/read", response_model=ActivitySummaryOut)
async def mark_activity_items_read(
    user: CurrentUser,
    body: ActivityItemsReadIn,
    db: Db,
    include: list[str] = Include,
) -> ActivitySummaryOut:
    """I opened these items (their `id` in GET /activity): each is read until it happens again (a
    newer reaction to the message). Idempotent; ids that are not my items are ignored
    (MOBILE_UI.md §6.4, 2026-10-07). A message that mentions me, opened, also reads its
    conversation up to it (a reply: its thread too; read.updated / thread.updated to my devices),
    so its mention badge goes; later messages stay unread (SYNC_PROTOCOL.md §10.7, 2026-10-12)."""
    return await service.mark_items_read(db, user, body.item_ids, include)
