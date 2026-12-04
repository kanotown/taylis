from uuid import UUID

from fastapi import APIRouter, Query, Response

from app.core.db import Db
from app.modules.auth.deps import CurrentUser
from app.modules.reminders import service
from app.modules.reminders.schemas import (
    AckRemindOut,
    PageReminderCreate,
    ReminderCreate,
    ReminderOut,
)

router = APIRouter(tags=["reminders"])

# M233: kinds only a client that names them gets (the clients before M233 decode every row's
# message_id and channel_id as there).
Include = Query(
    default=[],
    description=(
        "Extra reminders this client shows (repeat for several): page (M233, a date mention "
        "on a Docs page: message_id and channel_id null, page_id and mention set). "
        "Unknown values are ignored."
    ),
)


@router.post("/messages/{message_id}/reminders", response_model=ReminderOut, status_code=201)
async def create_reminder(
    message_id: UUID, data: ReminderCreate, user: CurrentUser, db: Db
) -> ReminderOut:
    """M12e 「リマインド」: a nudge about this message at remind_at (at least a minute ahead)."""
    return await service.create(db, user, message_id, data)


@router.post("/wiki/pages/{page_id}/reminders", response_model=ReminderOut, status_code=201)
async def create_page_reminder(
    page_id: UUID, data: PageReminderCreate, user: CurrentUser, db: Db, response: Response
) -> ReminderOut:
    """M233 (docs/WIKI.md §34.24): 「リマインダー」 on a date chip — a nudge only I get at
    remind_at about the date mention `<@date:mention>` of a page I can read (404
    page_not_found otherwise). The page's head must hold it (409 date_mention_not_found: save
    first); a value that is not a date is 400 invalid_date_mention. The same pending reminder
    again (same date and time) answers 200 with it. The server moves it with the date when the
    page changes (mention_state orphaned once the date went; it still fires)."""
    out, made = await service.create_for_page(db, user, page_id, data)
    if not made:
        response.status_code = 200
    return out


@router.post("/messages/{message_id}/ack/remind", response_model=AckRemindOut)
async def remind_unacknowledged(message_id: UUID, user: CurrentUser, db: Db) -> AckRemindOut:
    """L4: the author (or an administrator) reminds the members who have not acknowledged;
    each gets a reminder only they see. Once an hour per message (429 ack_remind_too_soon)."""
    return await service.remind_unacknowledged(db, user, message_id)


@router.get("/reminders", response_model=list[ReminderOut])
async def list_reminders(
    user: CurrentUser, db: Db, include: list[str] = Include
) -> list[ReminderOut]:
    """My open reminders: fired ones first (newest nudge on top), then pending by time. M233:
    with `include=page`, those about date mentions on pages too."""
    return await service.list_mine(db, user, pages="page" in include)


@router.delete("/reminders/{reminder_id}", status_code=204)
async def close_reminder(reminder_id: UUID, user: CurrentUser, db: Db) -> Response:
    """Cancels a pending reminder or marks a fired one done (M233: a page's too)."""
    await service.close(db, user, reminder_id)
    return Response(status_code=204)
