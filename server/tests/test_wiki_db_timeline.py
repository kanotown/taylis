"""Timeline views of wiki databases (M231, docs/WIKI.md §34.3-12): the view's settings (a start
date, a second date for the end, the scale, the arrows' relation to the database itself), what
is stored (only a timeline keeps the new keys, so other views' JSON and the Notion sync's
fingerprints stay), the window a timeline asks for (`range` with `end_prop_id` and `undated`),
lanes (groups), the views after a schema change, what an older phone gets, and who may save."""

from datetime import date
from types import SimpleNamespace
from typing import Any, cast

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.users.models import User
from app.modules.wiki import dbschema as ds
from tests.helpers import make_user
from tests.wiki_helpers import (
    API,
    Actor,
    add_row,
    create_database,
    option_id,
    prop_id,
    query,
    schema,
    set_access,
)


async def _put_view(
    client: AsyncClient, database: dict[str, Any], view_id: str, *, expect: int = 200, **body: Any
) -> dict[str, Any]:
    response = await client.put(
        f"{API}/wiki/databases/{database['page_id']}/views/{view_id}", json=body
    )
    assert response.status_code == expect, response.text
    out: dict[str, Any] = response.json()
    return out


def _view(out: dict[str, Any], view_id: str) -> dict[str, Any]:
    return dict(next(v for v in out["views"] if v["id"] == view_id))


async def _plan(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> tuple[User, dict[str, Any]]:
    alice = await make_user(db, "alice")
    as_user(alice)
    database = await create_database(client, title="Plan")
    await schema(
        client,
        database,
        {"op": "add", "name": "When", "type": "date"},
        {"op": "add", "name": "Start", "type": "date"},
        {"op": "add", "name": "End", "type": "date"},
        {
            "op": "add",
            "name": "Stage",
            "type": "select",
            "options": [{"name": "plan"}, {"name": "run"}],
        },
        {"op": "add", "name": "Tags", "type": "multi_select", "options": [{"name": "A"}]},
        {"op": "add", "name": "Note", "type": "text"},
    )
    await schema(
        client,
        database,
        {
            "op": "add",
            "name": "Blocked by",
            "type": "relation",
            "relation": {"database_id": database["page_id"]},
        },
    )
    return alice, database


def _day(start: str, end: str | None = None) -> dict[str, Any]:
    return {"start": start, "end": end, "time": False}


# --- the view's settings --------------------------------------------------------------------------


async def test_a_timeline_and_its_settings_are_checked(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    _, database = await _plan(client, db, as_user)
    when, start, end = (prop_id(database, n) for n in ("When", "Start", "End"))
    stage, tags, note = (prop_id(database, n) for n in ("Stage", "Tags", "Note"))
    blocked = prop_id(database, "Blocked by")
    # One date with its end; the scale left out is a month; no arrows.
    plain = _view(await _put_view(client, database, "t1", type="timeline", date_prop_id=when), "t1")
    assert (plain["type"], plain["date_prop_id"], plain["end_prop_id"]) == ("timeline", when, None)
    assert (plain["zoom"], plain["arrows_by"]) == ("month", None)
    # Two dates, a quarter, lanes by a multi-select (as a table's groups), arrows by the database's
    # relation to itself, properties on the bars.
    out = await _put_view(
        client,
        database,
        "t2",
        name="Plan",
        type="timeline",
        date_prop_id=start,
        end_prop_id=end,
        zoom="quarter",
        arrows_by=blocked,
        group_by={"prop_id": tags},
        columns=[{"prop_id": stage}, {"prop_id": note, "hidden": True}],
    )
    full = _view(out, "t2")
    assert (full["end_prop_id"], full["zoom"], full["arrows_by"]) == (end, "quarter", blocked)
    assert full["group_by"]["prop_id"] == tags
    # GET reads the same back.
    again = (await client.get(f"{API}/wiki/databases/{database['page_id']}")).json()
    assert _view(again, "t2") == full
    # Not allowed: no date, a start that is not a date, an end on the same or a non-date property,
    # arrows by something other than a relation, an unknown scale.
    for body in (
        {},
        {"date_prop_id": note},
        {"date_prop_id": start, "end_prop_id": start},
        {"date_prop_id": start, "end_prop_id": note},
        {"date_prop_id": start, "arrows_by": stage},
        {"date_prop_id": start, "arrows_by": "nope"},
    ):
        bad = await _put_view(client, database, "bad", expect=400, type="timeline", **body)
        assert bad["error"]["code"] == "wiki_invalid_view", body
    await _put_view(
        client, database, "bad", expect=422, type="timeline", date_prop_id=start, zoom="year"
    )
    # A created time may be the start (its bars are read only on the desktop).
    await schema(client, database, {"op": "add", "name": "Created", "type": "created_time"})
    created = prop_id(database, "Created")
    await _put_view(client, database, "t3", type="timeline", date_prop_id=created)


async def test_arrows_follow_a_relation_to_the_database_itself(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    _, database = await _plan(client, db, as_user)
    other = await create_database(client, title="People")
    await schema(
        client,
        database,
        {
            "op": "add",
            "name": "Who",
            "type": "relation",
            "relation": {"database_id": other["page_id"]},
        },
    )
    when, who = prop_id(database, "When"), prop_id(database, "Who")
    bad = await _put_view(
        client, database, "t", expect=400, type="timeline", date_prop_id=when, arrows_by=who
    )
    assert bad["error"]["code"] == "wiki_invalid_view"
    # A two-way relation to itself works too (Notion's 「ブロック元」 / 「ブロック先」).
    await schema(
        client,
        database,
        {
            "op": "add",
            "name": "Before",
            "type": "relation",
            "relation": {"database_id": database["page_id"], "two_way": True},
        },
    )
    before = prop_id(database, "Before")
    await _put_view(client, database, "t", type="timeline", date_prop_id=when, arrows_by=before)


def test_only_a_timeline_stores_the_new_keys() -> None:
    """A view of another type keeps the JSON (and the M222 fingerprint) it had before M231."""
    table = ds.view_doc("v1", {"type": "table", "zoom": "day", "end_prop_id": "x"})
    assert not {"end_prop_id", "zoom", "arrows_by"} & set(table)
    before_m231: dict[str, Any] = {
        "id": "v1",
        "name": "",
        "type": "calendar",
        "columns": [],
        "sort": [],
        "filter": None,
        "date_prop_id": "d",
        "group_by": None,
        "cover": "body",
        "card_size": "medium",
        "cover_prop_id": None,
        "calcs": {},
    }
    assert ds.view_doc("v1", before_m231) == before_m231
    timeline = ds.view_doc("v2", {"type": "timeline", "date_prop_id": "d"})
    assert (timeline["end_prop_id"], timeline["zoom"], timeline["arrows_by"]) == (
        None,
        "month",
        None,
    )


def test_a_rows_span_with_two_dates() -> None:
    start = {"id": "s", "type": "date"}
    end = {"id": "e", "type": "date"}

    def row(**props: Any) -> ds.Row:
        return cast(ds.Row, SimpleNamespace(props=props))

    one = date(2026, 12, 1)
    assert ds.row_span(start, None, row(s=_day("2026-12-01", "2026-12-04"))) == (
        one,
        date(2026, 12, 4),
    )
    # The end's own end (or its start) closes the bar.
    both = row(s=_day("2026-12-01"), e=_day("2026-12-03", "2026-12-08"))
    assert ds.row_span(start, end, both) == (one, date(2026, 12, 8))
    assert ds.row_span(start, end, row(s=_day("2026-12-01"), e=_day("2026-12-05"))) == (
        one,
        date(2026, 12, 5),
    )
    # No end, or one before the start: the start's own span. No start: no bar.
    assert ds.row_span(start, end, row(s=_day("2026-12-01", "2026-12-02"))) == (
        one,
        date(2026, 12, 2),
    )
    assert ds.row_span(start, end, row(s=_day("2026-12-01"), e=_day("2026-11-20"))) == (one, one)
    assert ds.row_span(start, end, row(e=_day("2026-12-05"))) is None


# --- the window ---------------------------------------------------------------------------------


async def test_the_window_holds_the_rows_that_touch_it(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    _, database = await _plan(client, db, as_user)
    when, start, end = (prop_id(database, n) for n in ("When", "Start", "End"))
    await add_row(client, database, "inside", {when: _day("2026-12-03", "2026-12-05")})
    await add_row(client, database, "across", {when: _day("2026-11-20", "2026-12-20")})
    await add_row(client, database, "starts in", {when: _day("2026-12-14", "2027-01-10")})
    await add_row(client, database, "before", {when: _day("2026-11-01", "2026-11-30")})
    await add_row(client, database, "after", {when: _day("2026-12-15")})
    await add_row(client, database, "undated", {})
    window = {"prop_id": when, "start": "2026-12-01", "end": "2026-12-14"}
    await _put_view(client, database, "t", type="timeline", date_prop_id=when)

    async def names(**extra: Any) -> list[str]:
        answer = await query(client, database, view_id="t", range={**window, **extra}, limit=1000)
        return sorted(r["title"] for r in answer["rows"])

    assert await names() == ["across", "inside", "starts in"]
    # 「日付なし」: the rows with no start come too (the desktop lists them apart).
    assert await names(undated=True) == ["across", "inside", "starts in", "undated"]

    # Two dates: a bar from Start's start to End's end.
    for row in (await query(client, database, limit=1000))["rows"]:
        response = await client.delete(f"{API}/wiki/pages/{row['id']}")
        assert response.status_code == 204, response.text
    await add_row(
        client, database, "ends inside", {start: _day("2026-11-01"), end: _day("2026-12-02")}
    )
    await add_row(
        client, database, "ends before", {start: _day("2026-11-01"), end: _day("2026-11-30")}
    )
    await add_row(
        client,
        database,
        "end's range",
        {start: _day("2026-11-01"), end: _day("2026-11-25", "2026-12-01")},
    )
    await add_row(client, database, "no end", {start: _day("2026-12-10")})
    await add_row(client, database, "end only", {end: _day("2026-12-10")})
    two = {"prop_id": start, "start": "2026-12-01", "end": "2026-12-14", "end_prop_id": end}
    answer = await query(client, database, range=two, limit=1000)
    assert sorted(r["title"] for r in answer["rows"]) == ["end's range", "ends inside", "no end"]
    undated = await query(client, database, range={**two, "undated": True}, limit=1000)
    assert sorted(r["title"] for r in undated["rows"]) == [
        "end only",
        "end's range",
        "ends inside",
        "no end",
    ]
    # Without the end: Start alone.
    answer = await query(client, database, range={**two, "end_prop_id": None}, limit=1000)
    assert [r["title"] for r in answer["rows"]] == ["no end"]
    # A wrong end: 400.
    for wrong in (start, prop_id(database, "Note"), "nope"):
        response = await client.post(
            f"{API}/wiki/databases/{database['page_id']}/query",
            json={"range": {**two, "end_prop_id": wrong}},
        )
        assert response.status_code == 400, response.text
        assert response.json()["error"]["code"] == "wiki_invalid_view"


async def test_lanes_and_what_an_older_phone_gets(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    _, database = await _plan(client, db, as_user)
    when, stage = prop_id(database, "When"), prop_id(database, "Stage")
    plan, run = option_id(database, "Stage", "plan"), option_id(database, "Stage", "run")
    await add_row(client, database, "a", {when: _day("2026-12-02"), stage: plan})
    await add_row(client, database, "b", {when: _day("2026-12-03"), stage: run})
    await add_row(client, database, "c", {when: _day("2027-03-01"), stage: run})
    await add_row(client, database, "d", {})
    await _put_view(
        client,
        database,
        "t",
        type="timeline",
        date_prop_id=when,
        group_by={"prop_id": stage},
        sort=[{"prop_id": when, "direction": "asc"}],
    )
    window = {"prop_id": when, "start": "2026-12-01", "end": "2026-12-31", "undated": True}
    answer = await query(client, database, view_id="t", grouped=True, range=window, tz="Asia/Tokyo")
    lanes = [(g["key"], g["count"]) for g in answer["groups"]]
    assert lanes == [(plan, 1), (run, 1), ("", 1)]
    assert list(zip(answer["row_groups"], [r["title"] for r in answer["rows"]], strict=True)) == [
        (plan, "a"),
        (run, "b"),
        ("", "d"),
    ]
    # A phone before M231 asks by the view's id only: every row, in the lanes' order (its cards).
    old = await query(client, database, view_id="t", limit=1000)
    assert [r["title"] for r in old["rows"]] == ["a", "b", "c", "d"]
    # A phone with M148's groups: the same rows in groups.
    grouped = await query(client, database, view_id="t", grouped=True, limit=1000)
    assert [g["count"] for g in grouped["groups"]] == [1, 2, 1]


# --- schema changes and who may save -------------------------------------------------------------


async def test_the_timeline_after_a_schema_change(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    _, database = await _plan(client, db, as_user)
    start, end = prop_id(database, "Start"), prop_id(database, "End")
    blocked = prop_id(database, "Blocked by")
    await _put_view(
        client,
        database,
        "t",
        type="timeline",
        date_prop_id=start,
        end_prop_id=end,
        arrows_by=blocked,
        zoom="week",
    )
    # The end becomes text: the bars end on the start's own end; the scale stays.
    out = await schema(client, database, {"op": "retype", "id": end, "type": "text"})
    view = _view(out, "t")
    assert (view["end_prop_id"], view["arrows_by"], view["zoom"]) == (None, blocked, "week")
    # The arrows' relation goes: no arrows.
    out = await schema(client, database, {"op": "delete", "id": blocked})
    assert _view(out, "t")["arrows_by"] is None
    # A relation retyped to text: no arrows either.
    await schema(
        client,
        database,
        {
            "op": "add",
            "name": "After",
            "type": "relation",
            "relation": {"database_id": database["page_id"]},
        },
    )
    after = prop_id(database, "After")
    await _put_view(client, database, "t", type="timeline", date_prop_id=start, arrows_by=after)
    out = await schema(client, database, {"op": "retype", "id": after, "type": "text"})
    assert _view(out, "t")["arrows_by"] is None
    # The start goes: the timeline asks for a date property (as a calendar).
    out = await schema(client, database, {"op": "delete", "id": start})
    assert _view(out, "t")["date_prop_id"] is None


async def test_an_older_client_saving_a_timeline_keeps_its_keys(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    """A desktop before M231 renames a timeline with the view's JSON as it knows it (without the
    end date, scale and arrows): the stored ones stay. Sent, they change (null clears)."""
    _, database = await _plan(client, db, as_user)
    start, end = prop_id(database, "Start"), prop_id(database, "End")
    blocked = prop_id(database, "Blocked by")
    full: dict[str, Any] = {"type": "timeline", "date_prop_id": start}
    await _put_view(
        client, database, "t", **full, end_prop_id=end, zoom="quarter", arrows_by=blocked
    )
    renamed = _view(await _put_view(client, database, "t", name="計画", **full), "t")
    assert (renamed["name"], renamed["end_prop_id"], renamed["zoom"], renamed["arrows_by"]) == (
        "計画",
        end,
        "quarter",
        blocked,
    )
    changed = _view(
        await _put_view(client, database, "t", **full, zoom="day", end_prop_id=None), "t"
    )
    assert (changed["end_prop_id"], changed["zoom"], changed["arrows_by"]) == (None, "day", blocked)
    # Another type of view never takes them.
    table = _view(await _put_view(client, database, "t2", type="table", zoom="day"), "t2")
    assert table["zoom"] is None


async def test_who_may_save_a_timeline(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice, database = await _plan(client, db, as_user)
    vic = await make_user(db, "vic")
    await set_access(
        client,
        database["page_id"],
        [("user", str(alice.id), "full"), ("user", str(vic.id), "view")],
        inherit=False,
    )
    when = prop_id(database, "When")
    await _put_view(client, database, "t", type="timeline", date_prop_id=when)
    await add_row(client, database, "a", {when: _day("2026-12-02")})
    as_user(vic)
    window = {"prop_id": when, "start": "2026-12-01", "end": "2026-12-31"}
    answer = await query(client, database, view_id="t", range=window)
    assert [r["title"] for r in answer["rows"]] == ["a"]
    denied = await _put_view(
        client, database, "t", expect=403, type="timeline", date_prop_id=when, zoom="day"
    )
    assert denied["error"]["code"] == "page_edit_restricted"
