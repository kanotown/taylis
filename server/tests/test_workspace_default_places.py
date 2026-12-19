"""M258 (docs/MOBILE_UI.md §35.6): 「アイコン列の既定」, the administrator's default spot of each
desktop place: saved whole, cleared with an empty list, audited, announced to every device and
sent in bootstrap."""

from collections.abc import Callable

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.models import OutboxEvent
from app.modules.audit.models import AuditLog
from app.modules.users.models import User
from tests.helpers import make_user

API = "/api/v1"
SETTINGS = f"{API}/admin/workspace-settings"


async def test_the_administrator_sets_the_rails_default_for_everyone(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    member = await make_user(db, "alice")
    admin = await make_user(db, "boss", role="admin")
    places = {
        "items": [
            {"key": "calendar", "place": "hidden"},
            {"key": "dms", "place": "sidebar"},
            {"key": "lending", "place": "rail"},
        ]
    }
    as_user(member)
    denied = await client.patch(SETTINGS, json={"default_desktop_places": places})
    assert denied.status_code == 403
    assert (await client.get(f"{API}/sync/bootstrap")).json()["workspace_settings"][
        "default_desktop_places"
    ] is None

    as_user(admin)
    for bad in (
        {"items": [{"key": "calendar", "place": "rail"}, {"key": "calendar", "place": "hidden"}]},
        {"items": [{"key": "calendar", "place": "top"}]},
        {"items": [{"key": "Not A Key!", "place": "rail"}]},
        {"items": [], "rail": False},
    ):
        response = await client.patch(SETTINGS, json={"default_desktop_places": bad})
        assert response.status_code == 422, bad
    saved = await client.patch(SETTINGS, json={"default_desktop_places": places})
    assert saved.status_code == 200, saved.text
    assert saved.json()["default_desktop_places"] == places
    assert (await client.get(SETTINGS)).json()["default_desktop_places"] == places

    as_user(member)
    boot = (await client.get(f"{API}/sync/bootstrap")).json()
    assert boot["workspace_settings"]["default_desktop_places"] == places
    event = (
        (
            await db.execute(
                select(OutboxEvent)
                .where(OutboxEvent.event_type == "workspace.settings_updated")
                .order_by(OutboxEvent.id.desc())
            )
        )
        .scalars()
        .first()
    )
    assert event is not None and event.audience_type == "all"
    assert event.payload["settings"]["default_desktop_places"] == places

    # The same list again changes nothing; an empty one goes back to the clients' default.
    as_user(admin)
    await client.patch(SETTINGS, json={"default_desktop_places": places})
    cleared = await client.patch(SETTINGS, json={"default_desktop_places": {"items": []}})
    assert cleared.json()["default_desktop_places"] is None
    audits = (
        (await db.execute(select(AuditLog).where(AuditLog.action == "workspace.settings_updated")))
        .scalars()
        .all()
    )
    changes = [log.details["default_desktop_places"] for log in audits]
    assert changes == [{"from": None, "to": places}, {"from": places, "to": None}]
