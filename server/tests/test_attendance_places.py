"""部屋ごとの在室 (M240, docs/PRESENCE.md §12): a place on the workspace's states, my home place
(PUT /attendance/me/home-place), the event to my own devices only, `place` in the webhook body
and migration 0152 down and up (the test migrates its worker's database, as
test_hidden_preview_keys_migration.py)."""

import argparse
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ratelimit import RateLimiter
from app.modules.attendance import webhooks
from app.modules.attendance.models import AttendancePrefs
from app.modules.channels.service import resolve_event_audience
from app.modules.users.models import User
from tests.conftest import SERVER_DIR, _run_in_thread
from tests.helpers import make_user
from tests.test_attendance import FakeSender, _drain, _enable, _events, _integration, _with_secrets

STATES = "/api/v1/admin/attendance/states"
HOME = "/api/v1/attendance/me/home-place"


async def _state(client: AsyncClient, label: str, kind: str, **extra: Any) -> dict[str, Any]:
    made = await client.post(STATES, json={"label": label, "kind": kind, **extra})
    assert made.status_code == 201, made.text
    data: dict[str, Any] = made.json()
    return data


async def _campuses(client: AsyncClient) -> tuple[dict[str, Any], dict[str, Any]]:
    """In the room on two campuses, as the lab of the request (§12): 日立 and 水戸."""
    hitachi = await _state(client, "在室（日立）", "in_room", place=" 日立 ", color="green")
    mito = await _state(client, "在室（水戸）", "in_room", place="水戸", color="green")
    return hitachi, mito


# --- the place of a state (P1) ---------------------------------------------------------------


async def test_places_on_workspace_states_only(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    as_user(root)
    settings = await _enable(client, personal_rule="everyone")
    assert all(s["place"] is None for s in settings["states"])
    configs = len(await _events(db, "attendance.config_updated"))

    hitachi, mito = await _campuses(client)
    assert hitachi["place"] == "日立" and mito["place"] == "水戸"  # trimmed
    assert len(await _events(db, "attendance.config_updated")) == configs + 2
    # At most 20 characters (after trimming); empty is none.
    longest = await _state(client, "長い", "on_site", place=" " + "あ" * 20 + " ")
    assert longest["place"] == "あ" * 20
    too_long = await client.post(STATES, json={"label": "x", "kind": "on_site", "place": "あ" * 21})
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "validation_error"
    blank = await _state(client, "空", "on_site", place="   ")
    assert blank["place"] is None

    # PATCH: only what is sent changes; "" and null remove the place.
    path = f"{STATES}/{hitachi['id']}"
    renamed = (await client.patch(path, json={"label": "日立の部屋"})).json()
    assert renamed["place"] == "日立"
    moved = (await client.patch(path, json={"place": "東海"})).json()
    assert moved["place"] == "東海"
    assert len(await _events(db, "attendance.config_updated")) == configs + 6
    assert (await client.patch(path, json={"place": ""})).json()["place"] is None
    await client.patch(path, json={"place": "日立"})
    assert (await client.patch(path, json={"place": None})).json()["place"] is None
    assert (await client.patch(path, json={"place": "a" * 21})).status_code == 422

    listed = (await client.get("/api/v1/admin/attendance/settings")).json()["states"]
    assert {s["label"]: s["place"] for s in listed}["在室（水戸）"] == "水戸"

    # Personal states never take one (422 validation_error); the board shows the places.
    as_user(alice)
    refused = await client.post(
        "/api/v1/attendance/my-states", json={"label": "会議", "kind": "on_site", "place": "日立"}
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "validation_error"
    own = await client.post(
        "/api/v1/attendance/my-states", json={"label": "会議", "kind": "on_site"}
    )
    assert own.status_code == 201 and own.json()["place"] is None
    patched = await client.patch(
        f"/api/v1/attendance/my-states/{own.json()['id']}", json={"place": "日立"}
    )
    assert patched.status_code == 422
    assert patched.json()["error"]["code"] == "validation_error"
    board = (await client.get("/api/v1/attendance")).json()
    places = {s["label"]: s["place"] for s in board["states"]}
    assert places["在室（水戸）"] == "水戸" and places["会議"] is None
    assert board["home_place"] is None


# --- my home place (P5, §12.3) ---------------------------------------------------------------


async def test_home_place_rules_and_events(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    guest = await make_user(db, "visitor", role="guest")
    as_user(root)
    await _enable(client)
    await _campuses(client)
    tokai = await _state(client, "Tokai lab", "on_site", place="Tokai")
    gone = await _state(client, "旧館", "in_room", place="旧館")
    assert (await client.delete(f"{STATES}/{gone['id']}")).status_code == 204
    before = len(await _events(db, "attendance.config_updated"))

    as_user(alice)
    chosen = await client.put(HOME, json={"place": " 水戸 "})
    assert chosen.status_code == 200, chosen.text
    assert chosen.json() == {"home_place": "水戸"}
    assert (await client.get("/api/v1/attendance")).json()["home_place"] == "水戸"
    assert (await client.get("/api/v1/sync/bootstrap")).json()["attendance"]["home_place"] == "水戸"
    # Case-insensitive, stored as the state writes it; any kind's place counts.
    assert (await client.put(HOME, json={"place": "TOKAI"})).json() == {"home_place": "Tokai"}
    # Only my own devices hear of it (the others' boards do not change).
    events = await _events(db, "attendance.config_updated")
    assert len(events) == before + 2
    audience = await resolve_event_audience(db, events[-1])
    assert audience.kind == "users" and audience.ids == (alice.id,)
    # The same again: nothing to tell.
    assert (await client.put(HOME, json={"place": "Tokai"})).status_code == 200
    assert len(await _events(db, "attendance.config_updated")) == before + 2

    # A name no workspace state has (an archived state's, a personal state's, a typo): 422.
    for wrong in ("旧館", "日立市", "あ" * 21):
        refused = await client.put(HOME, json={"place": wrong})
        assert refused.status_code == 422, wrong
        assert refused.json()["error"]["code"] == "attendance_place_invalid"
    assert (await client.get("/api/v1/attendance")).json()["home_place"] == "Tokai"
    # null, empty and a missing key clear it.
    assert (await client.put(HOME, json={"place": None})).json() == {"home_place": None}
    await client.put(HOME, json={"place": "日立"})
    assert (await client.put(HOME, json={"place": "  "})).json() == {"home_place": None}
    await client.put(HOME, json={"place": "日立"})
    assert (await client.put(HOME, json={})).json() == {"home_place": None}
    assert (await client.put(HOME, json={"place": "日立", "x": 1})).status_code == 422

    # A place renamed away later: the stored name stays (the clients keep the given order).
    await client.put(HOME, json={"place": "Tokai"})
    as_user(root)
    await client.patch(f"{STATES}/{tokai['id']}", json={"place": "東海"})
    as_user(alice)
    assert (await client.get("/api/v1/attendance")).json()["home_place"] == "Tokai"
    # Someone else's board carries their own (none).
    as_user(bob)
    assert (await client.get("/api/v1/attendance")).json()["home_place"] is None

    # Guests: 403 guest_restricted. Turned off: 409 attendance_disabled.
    as_user(guest)
    denied = await client.put(HOME, json={"place": "日立"})
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "guest_restricted"
    as_user(root)
    await client.patch("/api/v1/admin/attendance/settings", json={"enabled": False})
    as_user(alice)
    off = await client.put(HOME, json={"place": "日立"})
    assert off.status_code == 409 and off.json()["error"]["code"] == "attendance_disabled"
    assert (await client.get("/api/v1/attendance")).json()["home_place"] is None


async def test_home_place_shares_the_limit_of_my_state(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    as_user(root)
    settings = await _enable(client)
    await _campuses(client)
    app.state.limiters["attendance"] = RateLimiter(2)
    in_room = next(s["id"] for s in settings["states"] if s["kind"] == "in_room")
    assert (
        await client.put("/api/v1/attendance/me", json={"state_id": in_room})
    ).status_code == 200
    assert (await client.put(HOME, json={"place": "日立"})).status_code == 200
    limited = await client.put(HOME, json={"place": "水戸"})
    assert limited.status_code == 429 and limited.json()["error"]["code"] == "rate_limited"
    blocked = await client.put("/api/v1/attendance/me", json={"state_id": in_room})
    assert blocked.status_code == 429


async def test_anonymizing_forgets_the_home_place(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    as_user(root)
    await _enable(client)
    await _campuses(client)
    as_user(alice)
    assert (await client.put(HOME, json={"place": "日立"})).status_code == 200
    as_user(root)
    done = await client.post(f"/api/v1/admin/users/{alice.id}/anonymize")
    assert done.status_code == 200, done.text
    assert await db.scalar(select(func.count()).select_from(AttendancePrefs)) == 0


# --- the webhook body (P7) -------------------------------------------------------------------


async def test_webhook_body_names_the_places(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    tmp_path: Path,
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    as_user(root)
    settings = await _enable(client)
    hitachi, mito = await _campuses(client)
    gone = next(s["id"] for s in settings["states"] if s["kind"] == "gone")
    await _integration(client, "site")
    secrets_settings = _with_secrets(app.state.settings, tmp_path)

    as_user(alice)
    for state_id in (hitachi["id"], mito["id"], gone):
        response = await client.put("/api/v1/attendance/me", json={"state_id": state_id})
        assert response.status_code == 200, response.text
    await _drain(app)
    sender = FakeSender()
    factory = app.state.db.session_factory
    assert await webhooks.process_due(factory, secrets_settings, sender) == 3
    bodies = sorted((json.loads(call[2]) for call in sender.calls), key=lambda b: b["at"])
    assert [(b["from"], b["to"]["place"]) for b in bodies[:1]] == [(None, "日立")]
    assert bodies[1]["from"] == {
        "id": hitachi["id"],
        "label": "在室（日立）",
        "kind": "in_room",
        "place": "日立",
    }
    assert bodies[1]["to"]["place"] == "水戸"
    assert bodies[2]["from"]["place"] == "水戸" and bodies[2]["to"]["place"] is None


# --- migration 0152 --------------------------------------------------------------------------


def _config(database_url: str) -> Config:
    cfg = Config(str(SERVER_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_DIR / "migrations"))
    cfg.cmd_opts = argparse.Namespace(x=[])
    os.environ["DATABASE_URL"] = database_url
    return cfg


async def test_migration_0152_down_and_up(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    migrated_database: str,
) -> None:
    root = await make_user(db, "root", role="admin")
    as_user(root)
    await _enable(client)
    hitachi, _ = await _campuses(client)
    assert (await client.put(HOME, json={"place": "日立"})).status_code == 200

    async def shape() -> tuple[bool, bool, int]:
        async with app.state.db.engine.connect() as conn:
            column = await conn.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name = 'attendance_states' AND column_name = 'place'"
                )
            )
            table = await conn.scalar(text("SELECT to_regclass('attendance_prefs') IS NOT NULL"))
            states = await conn.scalar(text("SELECT count(*) FROM attendance_states"))
        return bool(column), bool(table), int(states or 0)

    assert await shape() == (True, True, 6)
    await db.close()
    try:
        _run_in_thread(lambda: command.downgrade(_config(migrated_database), "0151"))
        await app.state.db.engine.dispose()
        # The states stay (without their places); the home places go.
        assert await shape() == (False, False, 6)
        _run_in_thread(lambda: command.upgrade(_config(migrated_database), "head"))
        await app.state.db.engine.dispose()
        assert await shape() == (True, True, 6)
        board = (await client.get("/api/v1/attendance")).json()
        assert board["home_place"] is None
        assert {s["id"]: s["place"] for s in board["states"]}[hitachi["id"]] is None
    finally:
        _run_in_thread(lambda: command.upgrade(_config(migrated_database), "head"))
        await app.state.db.engine.dispose()
