"""M221 (docs/WIKI.md §34.3-2): the database query widened — relative dates (counted from today in
the query's zone, Asia/Tokyo without one), nested filter groups (one level, as Notion's; the
flat filter of older views and clients works as before), the search in a view (`q`) and the
columns' calculations (`calcs` → `aggregates`, per group when grouped), with who may read what."""

import uuid
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.users.models import User
from app.modules.wiki import databases
from app.modules.wiki import dbschema as ds
from app.modules.wiki.models import WikiDatabase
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
    titles,
)

# Friday, 2026-12-04 10:00 in Tokyo.
NOW = datetime(2026, 12, 4, 1, 0, tzinfo=UTC)


def _clock(monkeypatch: pytest.MonkeyPatch, now: datetime = NOW) -> None:
    monkeypatch.setattr(databases, "utcnow", lambda: now)


def where(*conditions: dict[str, Any], combinator: str = "and", **extra: Any) -> dict[str, Any]:
    return {"combinator": combinator, "conditions": list(conditions), **extra}


def rel(kind: str, n: int | None = None) -> dict[str, Any]:
    return {"relative": kind} if n is None else {"relative": kind, "n": n}


async def _put_view(
    client: AsyncClient, database: dict[str, Any], view_id: str, *, expect: int = 200, **body: Any
) -> dict[str, Any]:
    response = await client.put(
        f"{API}/wiki/databases/{database['page_id']}/views/{view_id}", json=body
    )
    assert response.status_code == expect, response.text
    out: dict[str, Any] = response.json()
    return out


async def _query_status(client: AsyncClient, database: dict[str, Any], **body: Any) -> Any:
    return await client.post(f"{API}/wiki/databases/{database['page_id']}/query", json=body)


async def _dated(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> tuple[User, dict[str, Any], str]:
    alice = await make_user(db, "alice")
    as_user(alice)
    database = await create_database(client)
    await schema(client, database, {"op": "add", "name": "Due", "type": "date"})
    return alice, database, prop_id(database, "Due")


# --- relative dates: the pure function -----------------------------------------------------------


def test_relative_spans() -> None:
    friday = date(2026, 12, 4)
    cases = {
        "today": ("2026-12-04", "2026-12-04"),
        "tomorrow": ("2026-12-05", "2026-12-05"),
        "yesterday": ("2026-12-03", "2026-12-03"),
        "this_week": ("2026-11-30", "2026-12-06"),  # Monday to Sunday (§5.8)
        "last_week": ("2026-11-23", "2026-11-29"),
        "next_week": ("2026-12-07", "2026-12-13"),
        "this_month": ("2026-12-01", "2026-12-31"),
        "last_month": ("2026-11-01", "2026-11-30"),
        "next_month": ("2027-01-01", "2027-01-31"),
        "this_year": ("2026-01-01", "2026-12-31"),
        "last_year": ("2025-01-01", "2025-12-31"),
        "next_year": ("2027-01-01", "2027-12-31"),
    }
    for kind, (first, last) in cases.items():
        span = ds.relative_span(rel(kind), friday)
        assert (span[0].isoformat(), span[1].isoformat()) == (first, last), kind
    assert ds.relative_span(rel("past_days", 7), friday) == (date(2026, 11, 27), friday)
    assert ds.relative_span(rel("next_days", 3), friday) == (friday, date(2026, 12, 7))
    # Month and year edges; a Monday and a Sunday are in their own week.
    assert ds.relative_span(rel("last_month"), date(2026, 1, 15)) == (
        date(2025, 12, 1),
        date(2025, 12, 31),
    )
    assert ds.relative_span(rel("next_month"), date(2028, 1, 31)) == (
        date(2028, 2, 1),
        date(2028, 2, 29),
    )
    assert ds.relative_span(rel("this_week"), date(2026, 11, 30))[0] == date(2026, 11, 30)
    assert ds.relative_span(rel("this_week"), date(2026, 12, 6))[0] == date(2026, 11, 30)
    for bad in (
        rel("past_days"),
        rel("past_days", 0),
        {"relative": "next_days", "n": 366},
        {"relative": "today", "n": 1},
        {"relative": "fortnight"},
        {"relative": "today", "extra": 1},
        {"relative": "past_days", "n": True},
    ):
        with pytest.raises(ds.InvalidView):
            ds.relative_span(bad, friday)


def test_a_time_is_on_its_day_in_the_zone() -> None:
    late = {"start": "2026-12-03T23:30:00+00:00", "end": None, "time": True}
    assert ds.date_span(late) == (date(2026, 12, 3), date(2026, 12, 3))  # its own offset
    assert ds.date_span(late, ZoneInfo("Asia/Tokyo")) == (date(2026, 12, 4), date(2026, 12, 4))
    assert ds.date_span(late, ZoneInfo("America/Los_Angeles")) == (date(2026, 12, 3),) * 2
    day = {"start": "2026-12-03", "end": None, "time": False}
    assert ds.date_span(day, ZoneInfo("Asia/Tokyo")) == (date(2026, 12, 3),) * 2  # a date stays


# --- relative dates: the query -------------------------------------------------------------------


async def test_relative_dates_with_every_operator(
    client: AsyncClient, db: AsyncSession, as_user: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clock(monkeypatch)
    _, database, due = await _dated(client, db, as_user)
    days = {
        "last week": "2026-11-25",
        "monday": "2026-11-30",
        "yesterday": "2026-12-03",
        "today": "2026-12-04",
        "tomorrow": "2026-12-05",
        "sunday": "2026-12-06",
        "next week": "2026-12-09",
        "january": "2027-01-10",
    }
    for title, day in days.items():
        await add_row(client, database, title, {due: day})
    await add_row(client, database, "span", {due: {"start": "2026-12-06", "end": "2026-12-08"}})
    await add_row(client, database, "none")

    async def found(op: str, value: Any) -> set[str]:
        group = where({"prop_id": due, "op": op, "value": value})
        return set(await titles(client, database, filter=group, tz="Asia/Tokyo"))

    assert await found("equals", rel("today")) == {"today"}
    assert await found("equals", rel("tomorrow")) == {"tomorrow"}
    assert await found("equals", rel("yesterday")) == {"yesterday"}
    # A span: what touches it (a range from Sunday into next week too).
    assert await found("equals", rel("this_week")) == {
        "monday",
        "yesterday",
        "today",
        "tomorrow",
        "sunday",
        "span",
    }
    assert await found("equals", rel("next_week")) == {"next week", "span"}
    assert await found("equals", rel("last_week")) == {"last week"}
    assert await found("equals", rel("next_month")) == {"january"}
    assert await found("equals", rel("this_year")) == set(days) - {"january"} | {"span"}
    assert await found("equals", rel("past_days", 7)) == {
        "monday",
        "yesterday",
        "today",
    }
    assert await found("equals", rel("next_days", 2)) == {"today", "tomorrow", "sunday", "span"}
    # Before / after a relative date: its first day / its last day.
    assert await found("before", rel("today")) == {"last week", "monday", "yesterday"}
    assert await found("before", rel("this_week")) == {"last week"}
    assert await found("after", rel("this_week")) == {"next week", "january", "span"}
    assert await found("on_or_before", rel("today")) == {
        "last week",
        "monday",
        "yesterday",
        "today",
    }
    assert await found("on_or_after", rel("tomorrow")) == {
        "tomorrow",
        "sunday",
        "next week",
        "january",
        "span",
    }
    assert await found("between", {"start": rel("yesterday"), "end": "2026-12-05"}) == {
        "yesterday",
        "today",
        "tomorrow",
    }
    # The fixed days work as before.
    assert await found("equals", "2026-12-07") == {"span"}
    assert await found("after", "2026-12-08") == {"next week", "january"}
    for bad in (rel("past_days"), rel("soon"), {"relative": "today", "n": 2}):
        response = await _query_status(
            client, database, filter=where({"prop_id": due, "op": "equals", "value": bad})
        )
        assert response.status_code == 400, bad
        assert response.json()["error"]["code"] == "wiki_invalid_view"
    response = await _query_status(
        client, database, filter=where({"prop_id": due, "op": "between", "value": rel("today")})
    )
    assert response.status_code == 400


async def test_relative_dates_follow_the_zone(
    client: AsyncClient, db: AsyncSession, as_user: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 2026-12-03 23:30 UTC: already Friday 12-04 in Tokyo, still Thursday in Los Angeles.
    _clock(monkeypatch, datetime(2026, 12, 3, 23, 30, tzinfo=UTC))
    _, database, due = await _dated(client, db, as_user)
    await add_row(client, database, "thursday", {due: "2026-12-03"})
    await add_row(client, database, "friday", {due: "2026-12-04"})
    # A time: 8:30 on Friday in Tokyo, 15:30 on Thursday in Los Angeles.
    await add_row(
        client,
        database,
        "timed",
        {due: {"start": "2026-12-03T23:30:00+00:00", "time": True}},
    )
    today = where({"prop_id": due, "op": "equals", "value": rel("today")})
    assert set(await titles(client, database, filter=today, tz="Asia/Tokyo")) == {
        "friday",
        "timed",
    }
    assert set(await titles(client, database, filter=today, tz="America/Los_Angeles")) == {
        "thursday",
        "timed",
    }
    # Without a zone: Asia/Tokyo (the lab's), for today and for the time's day.
    assert set(await titles(client, database, filter=today)) == {"friday", "timed"}
    # A fixed day without a zone: the time on its own offset's day, as before M221.
    fixed = where({"prop_id": due, "op": "equals", "value": "2026-12-03"})
    assert set(await titles(client, database, filter=fixed)) == {"thursday", "timed"}
    assert set(await titles(client, database, filter=fixed, tz="Asia/Tokyo")) == {"thursday"}


async def test_relative_dates_across_a_dst_change(
    client: AsyncClient, db: AsyncSession, as_user: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """New York moves to summer time on 2026-03-08 at 2:00; Tokyo has none. Days and weeks are
    counted in dates, so the hour that is skipped changes nothing."""
    _, database, due = await _dated(client, db, as_user)
    await add_row(client, database, "sunday", {due: "2026-03-08"})
    await add_row(client, database, "monday", {due: "2026-03-09"})
    await add_row(
        client,
        database,
        "night",  # 23:30 on Sunday in New York (EDT, -04:00) = Monday 12:30 in Tokyo
        {due: {"start": "2026-03-08T23:30:00-04:00", "time": True}},
    )
    today = where({"prop_id": due, "op": "equals", "value": rel("today")})
    # 2026-03-09 04:30 UTC: 00:30 on Monday in New York (EDT), 13:30 on Monday in Tokyo.
    _clock(monkeypatch, datetime(2026, 3, 9, 4, 30, tzinfo=UTC))
    assert set(await titles(client, database, filter=today, tz="America/New_York")) == {"monday"}
    assert set(await titles(client, database, filter=today, tz="Asia/Tokyo")) == {
        "monday",
        "night",
    }
    # 2026-03-08 06:30 UTC: 01:30 on Sunday in New York (still EST).
    _clock(monkeypatch, datetime(2026, 3, 8, 6, 30, tzinfo=UTC))
    assert set(await titles(client, database, filter=today, tz="America/New_York")) == {
        "sunday",
        "night",
    }
    last_week = where({"prop_id": due, "op": "equals", "value": rel("last_week")})
    # Sunday 03-08 is in the week of Monday 03-02 everywhere.
    assert await titles(client, database, filter=last_week, tz="America/New_York") == []


async def test_a_saved_relative_date_is_worked_out_at_every_query(
    client: AsyncClient, db: AsyncSession, as_user: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clock(monkeypatch)
    _, database, due = await _dated(client, db, as_user)
    await add_row(client, database, "friday", {due: "2026-12-04"})
    await add_row(client, database, "saturday", {due: "2026-12-05"})
    view_id = database["views"][0]["id"]
    saved = await _put_view(
        client,
        database,
        view_id,
        filter=where({"prop_id": due, "op": "equals", "value": rel("today")}),
    )
    assert saved["views"][0]["filter"]["conditions"][0]["value"] == {"relative": "today"}
    # A phone queries by the view only (no filter, no zone): today in Tokyo.
    assert await titles(client, database, view_id=view_id) == ["friday"]
    _clock(monkeypatch, datetime(2026, 12, 5, 1, 0, tzinfo=UTC))
    assert await titles(client, database, view_id=view_id) == ["saturday"]


# --- nested groups -------------------------------------------------------------------------------


async def _papers(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> tuple[User, dict[str, Any]]:
    alice = await make_user(db, "alice")
    as_user(alice)
    database = await create_database(client)
    await schema(
        client,
        database,
        {"op": "add", "name": "Year", "type": "number"},
        {
            "op": "add",
            "name": "Stage",
            "type": "select",
            "options": [{"name": "読む"}, {"name": "読んだ"}],
        },
        {"op": "add", "name": "Done", "type": "checkbox"},
    )
    year, stage, done = (prop_id(database, n) for n in ("Year", "Stage", "Done"))
    read, finished = option_id(database, "Stage", "読む"), option_id(database, "Stage", "読んだ")
    await add_row(client, database, "A", {year: 2020, stage: read})
    await add_row(client, database, "B", {year: 2024, stage: finished, done: True})
    await add_row(client, database, "C", {year: 2024, stage: read, done: True})
    await add_row(client, database, "D", {year: 2018})
    return alice, database


async def test_nested_groups(client: AsyncClient, db: AsyncSession, as_user: Actor) -> None:
    _, database = await _papers(client, db, as_user)
    year, stage, done = (prop_id(database, n) for n in ("Year", "Stage", "Done"))
    read = option_id(database, "Stage", "読む")
    recent = {"prop_id": year, "op": "gte", "value": 2024}
    reading = {"prop_id": stage, "op": "equals", "value": read}
    checked = {"prop_id": done, "op": "equals", "value": True}
    old = {"prop_id": year, "op": "lt", "value": 2019}

    async def found(group: dict[str, Any]) -> set[str]:
        return set(await titles(client, database, filter=group))

    # recent AND (reading OR old)
    assert await found(where(recent, groups=[where(reading, old, combinator="or")])) == {"C"}
    # old OR (reading AND checked)
    assert await found(where(old, combinator="or", groups=[where(reading, checked)])) == {"D", "C"}
    # Two groups: (reading OR old) AND (checked OR old)
    assert await found(
        where(groups=[where(reading, old, combinator="or"), where(checked, old, combinator="or")])
    ) == {"C", "D"}
    # A group alone; an empty group matches everything (as no condition).
    assert await found(where(groups=[where(reading)])) == {"A", "C"}
    assert await found(where(recent, groups=[where()])) == {"B", "C"}
    # The flat filter of an older client, with and without `groups`.
    assert await found({"conditions": [recent]}) == {"B", "C"}
    assert await found(where(recent, reading, combinator="or")) == {"A", "B", "C"}
    # Groups are one level deep, and 20 conditions in all.
    deep = where(groups=[{"combinator": "and", "conditions": [], "groups": []}])
    assert (await _query_status(client, database, filter=deep)).status_code == 422
    many = where(*[recent] * 10, groups=[where(*[old] * 6), where(*[old] * 5)])
    assert (await _query_status(client, database, filter=many)).status_code == 422
    assert await found(where(*[recent] * 10, groups=[where(*[old] * 10)])) == set()
    # A bad condition in a group is refused like one outside.
    bad = where(groups=[where({"prop_id": year, "op": "contains", "value": "x"})])
    response = await _query_status(client, database, filter=bad)
    assert response.status_code == 400 and response.json()["error"]["code"] == "wiki_invalid_view"


async def test_a_saved_view_with_groups_and_older_phones(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    """A phone before M221 decodes each of `filter.conditions` as {prop_id, op, value} (Android
    strictly) and never reads `groups`; it asks by `view_id` and the server applies all."""
    _, database = await _papers(client, db, as_user)
    year, stage, done = (prop_id(database, n) for n in ("Year", "Stage", "Done"))
    read = option_id(database, "Stage", "読む")
    view_id = database["views"][0]["id"]
    filter_ = where(
        {"prop_id": year, "op": "gte", "value": 2020},
        groups=[
            where(
                {"prop_id": stage, "op": "equals", "value": read},
                {"prop_id": done, "op": "equals", "value": True},
                combinator="or",
            )
        ],
    )
    saved = await _put_view(client, database, view_id, filter=filter_, calcs={year: "sum"})
    view = saved["views"][0]
    for condition in view["filter"]["conditions"]:
        assert set(condition) == {"prop_id", "op", "value"}
    assert view["filter"]["groups"][0]["combinator"] == "or"
    assert view["calcs"] == {year: "sum"}
    # The old query: view_id only, no `grouped`, no zone.
    answer = await query(client, database, view_id=view_id)
    assert {r["title"] for r in answer["rows"]} == {"A", "B", "C"}
    assert answer["aggregates"] == {year: {"fn": "sum", "value": 6068}}
    # A view saved before M221 reads with no groups and no calculations.
    record = await db.get(WikiDatabase, uuid.UUID(database["page_id"]))
    assert record is not None
    record.views = [
        {**record.views[0], "filter": where({"prop_id": year, "op": "lt", "value": 2019})}
    ]
    record.views[0].pop("calcs", None)
    await db.commit()
    out = (await client.get(f"{API}/wiki/databases/{database['page_id']}")).json()
    assert out["views"][0]["filter"]["groups"] == [] and out["views"][0]["calcs"] == {}
    assert await titles(client, database, view_id=view_id) == ["D"]
    assert (await query(client, database, view_id=view_id))["aggregates"] is None


async def test_schema_changes_clean_groups_and_calculations(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    _, database = await _papers(client, db, as_user)
    year, stage, done = (prop_id(database, n) for n in ("Year", "Stage", "Done"))
    read = option_id(database, "Stage", "読む")
    view_id = database["views"][0]["id"]
    await _put_view(
        client,
        database,
        view_id,
        filter=where(
            {"prop_id": done, "op": "equals", "value": True},
            groups=[
                where({"prop_id": stage, "op": "equals", "value": read}),
                where(
                    {"prop_id": year, "op": "gt", "value": 2000},
                    {"prop_id": done, "op": "equals", "value": False},
                    combinator="or",
                ),
            ],
        ),
        calcs={year: "average", stage: "count_unique", done: "percent_checked"},
    )
    # Removing an option drops its conditions; a group left empty goes.
    await schema(
        client,
        database,
        {
            "op": "update",
            "id": stage,
            "options": [{"name": "読んだ", "id": option_id(database, "Stage", "読んだ")}],
        },
    )
    view = database["views"][0]
    assert len(view["filter"]["groups"]) == 1
    # A number turned to text: its conditions go (in groups too); it keeps the counts, not its
    # sum or average.
    await schema(client, database, {"op": "retype", "id": year, "type": "text"})
    view = database["views"][0]
    assert [c["prop_id"] for c in view["filter"]["groups"][0]["conditions"]] == [done]
    assert year not in view["calcs"] and view["calcs"][stage] == "count_unique"
    await _put_view(
        client,
        database,
        view["id"],
        filter=view["filter"],
        calcs={**view["calcs"], year: "count_all"},
    )
    # A deleted property leaves the filter, its groups and the calculations.
    await schema(client, database, {"op": "delete", "id": done})
    view = database["views"][0]
    assert view["filter"]["conditions"] == [] and view["filter"]["groups"] == []
    assert view["calcs"] == {stage: "count_unique", year: "count_all"}


async def test_restricted_markers_are_numbered_depth_first(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    """WIKI.md §5.7 with groups: a relation condition on a row Bob cannot read shows as
    "restricted:<n>" (n counted through the groups), and his re-save keeps it."""
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    secret = await create_database(client, title="SECRET-DB", access_="private")
    hidden = await add_row(client, secret, "SECRET-ROW")
    open_db = await create_database(client, title="Open")
    await set_access(
        client,
        open_db["page_id"],
        [
            ("workspace", None, "view"),
            ("user", str(bob.id), "full"),
            ("user", str(alice.id), "full"),
        ],
    )
    await schema(
        client,
        open_db,
        {
            "op": "add",
            "name": "Secret refs",
            "type": "relation",
            "relation": {"database_id": secret["page_id"]},
        },
        {"op": "add", "name": "Year", "type": "number"},
    )
    refs, year = prop_id(open_db, "Secret refs"), prop_id(open_db, "Year")
    await add_row(client, open_db, "Linked", {refs: [hidden["id"]], year: 2024})
    await add_row(client, open_db, "Other", {year: 2024})
    view_id = open_db["views"][0]["id"]
    filter_ = where(
        {"prop_id": year, "op": "gt", "value": 2000},
        groups=[
            where(
                {"prop_id": year, "op": "lt", "value": 1990},
                {"prop_id": refs, "op": "contains", "value": hidden["id"]},
                combinator="or",
            )
        ],
    )
    await _put_view(client, open_db, view_id, filter=filter_)
    assert await titles(client, open_db, view_id=view_id) == ["Linked"]

    as_user(bob)
    seen = (await client.get(f"{API}/wiki/databases/{open_db['page_id']}")).json()["views"][0]
    marker = seen["filter"]["groups"][0]["conditions"][1]["value"]
    assert marker == "restricted:2"
    assert hidden["id"] not in str(seen)
    # Bob reads the view: the unreadable row matches nothing for him.
    assert await titles(client, open_db, view_id=view_id) == []
    # His re-save (renamed, the marker sent back) keeps Alice's condition.
    seen["name"] = "Bob's"
    body = {k: v for k, v in seen.items() if k != "id"}
    await _put_view(client, open_db, view_id, **body)
    as_user(alice)
    again = (await client.get(f"{API}/wiki/databases/{open_db['page_id']}")).json()["views"][0]
    assert again["filter"]["groups"][0]["conditions"][1]["value"] == hidden["id"]
    # A marker that names another condition (a number) is refused.
    as_user(bob)
    body["filter"]["groups"][0]["conditions"][1]["value"] = "restricted:0"
    await _put_view(client, open_db, view_id, expect=400, **body)


# --- the search in a view ------------------------------------------------------------------------


async def test_search_in_the_view(client: AsyncClient, db: AsyncSession, as_user: Actor) -> None:
    alice = await make_user(db, "kano")
    as_user(alice)
    database = await create_database(client)
    target = await create_database(client, title="Targets")
    await schema(
        client,
        database,
        {"op": "add", "name": "Notes", "type": "text"},
        {"op": "add", "name": "Stage", "type": "select", "options": [{"name": "執筆中"}]},
        {"op": "add", "name": "Readers", "type": "person"},
        {"op": "add", "name": "Year", "type": "number"},
        {
            "op": "add",
            "name": "Refs",
            "type": "relation",
            "relation": {"database_id": target["page_id"]},
        },
    )
    notes, stage, readers, year, refs = (
        prop_id(database, n) for n in ("Notes", "Stage", "Readers", "Year", "Refs")
    )
    linked = await add_row(client, target, "Zebra paper")
    await add_row(client, database, "BERT の再現", {notes: "Attention is all you need", year: 2018})
    await add_row(client, database, "修論", {stage: option_id(database, "Stage", "執筆中")})
    await add_row(client, database, "院ゼミ", {readers: [str(alice.id)]})
    await add_row(client, database, "Links", {refs: [linked["id"]]})

    async def found(q: str, **extra: Any) -> set[str]:
        return set(await titles(client, database, q=q, **extra))

    assert await found("bert") == {"BERT の再現"}
    wide = "".join(chr(ord(c) + 0xFEE0) for c in "BERT")
    assert await found(wide) == {"BERT の再現"}  # full-width (NFKC)
    assert await found("attention") == {"BERT の再現"}  # a text value
    assert await found("執筆") == {"修論"}  # a select by its name
    assert await found("KANO") == {"院ゼミ"}  # a person by name
    assert await found("2018") == {"BERT の再現"}
    assert await found("bert  再現") == {"BERT の再現"}  # every word
    assert await found("bert 修論") == set()
    assert await found("zebra") == set()  # a linked row's title is not searched (§5.7)
    assert await found("  ") == {"BERT の再現", "修論", "院ゼミ", "Links"}
    # With a filter and in groups; the CSV has the same rows.
    assert await found("論", filter=where({"prop_id": year, "op": "is_empty"})) == {"修論"}
    csv = await client.post(
        f"{API}/wiki/databases/{database['page_id']}/export.csv", json={"q": "院"}
    )
    assert csv.status_code == 200
    lines = csv.content.decode("utf-8-sig").strip().splitlines()
    assert len(lines) == 2 and lines[1].startswith("院ゼミ")
    assert (await _query_status(client, database, q="x" * 201)).status_code == 422


# --- calculations --------------------------------------------------------------------------------


async def _calc_setup(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> tuple[User, User, dict[str, Any]]:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    database = await create_database(client)
    await schema(
        client,
        database,
        {"op": "add", "name": "Score", "type": "number"},
        {
            "op": "add",
            "name": "Stage",
            "type": "select",
            "options": [{"name": "A"}, {"name": "B"}],
        },
        {
            "op": "add",
            "name": "Tags",
            "type": "multi_select",
            "options": [{"name": "x"}, {"name": "y"}],
        },
        {"op": "add", "name": "Due", "type": "date"},
        {"op": "add", "name": "Done", "type": "checkbox"},
        {"op": "add", "name": "Readers", "type": "person"},
        {"op": "add", "name": "Notes", "type": "text"},
    )
    p = {
        n: prop_id(database, n)
        for n in ("Score", "Stage", "Tags", "Due", "Done", "Readers", "Notes")
    }
    a, b = option_id(database, "Stage", "A"), option_id(database, "Stage", "B")
    x, y = option_id(database, "Tags", "x"), option_id(database, "Tags", "y")
    await add_row(
        client,
        database,
        "r1",
        {
            p["Score"]: 1.5,
            p["Stage"]: a,
            p["Tags"]: [x, y],
            p["Due"]: "2026-12-01",
            p["Done"]: True,
            p["Readers"]: [str(alice.id), str(bob.id)],
            p["Notes"]: "n",
        },
    )
    await add_row(
        client,
        database,
        "r2",
        {
            p["Score"]: 4,
            p["Stage"]: a,
            p["Tags"]: [x],
            p["Due"]: {"start": "2026-12-10", "end": "2026-12-20"},
            p["Readers"]: [str(alice.id)],
        },
    )
    await add_row(client, database, "r3", {p["Score"]: 10, p["Stage"]: b, p["Due"]: "2026-11-30"})
    await add_row(client, database, "r4", {p["Done"]: True, p["Notes"]: "n"})
    return alice, bob, database


async def test_every_calculation(client: AsyncClient, db: AsyncSession, as_user: Actor) -> None:
    _, _, database = await _calc_setup(client, db, as_user)
    p = {
        n: prop_id(database, n)
        for n in ("Score", "Stage", "Tags", "Due", "Done", "Readers", "Notes")
    }

    async def calc(prop: str, fn: str, **extra: Any) -> Any:
        answer = await query(client, database, calcs={p[prop] if prop in p else prop: fn}, **extra)
        return answer["aggregates"][p[prop] if prop in p else prop]["value"]

    expected = [
        ("title", "count_all", 4),
        ("title", "count_values", 4),
        ("title", "count_empty", 0),
        ("Score", "count_not_empty", 3),
        ("Score", "count_empty", 1),
        ("Score", "percent_empty", 0.25),
        ("Score", "percent_not_empty", 0.75),
        ("Score", "count_unique", 3),
        ("Score", "sum", 15.5),
        ("Score", "average", pytest.approx(31 / 6)),
        ("Score", "median", 4.0),
        ("Score", "min", 1.5),
        ("Score", "max", 10.0),
        ("Score", "range", 8.5),
        ("Stage", "count_unique", 2),
        ("Stage", "count_values", 3),
        ("Tags", "count_values", 3),
        ("Tags", "count_unique", 2),
        ("Tags", "count_empty", 2),
        ("Readers", "count_values", 3),
        ("Readers", "count_unique", 2),
        ("Notes", "count_unique", 1),
        ("Notes", "count_values", 2),
        ("Due", "earliest", "2026-11-30"),
        ("Due", "latest", "2026-12-20"),  # a range's end
        ("Due", "date_range", 20),
        ("Due", "count_not_empty", 3),
        ("Done", "checked", 2),
        ("Done", "unchecked", 2),
        ("Done", "percent_checked", 0.5),
        ("Done", "count_all", 4),
    ]
    for prop, fn, value in expected:
        assert await calc(prop, fn) == value, (prop, fn)
    # Nothing to compute: null.
    empty = where({"prop_id": "title", "op": "equals", "value": "r4"})
    assert await calc("Score", "sum", filter=empty) is None
    assert await calc("Due", "earliest", filter=empty) is None
    nothing = where({"prop_id": "title", "op": "equals", "value": "none"})
    assert await calc("Score", "percent_empty", filter=nothing) is None
    assert await calc("title", "count_all", filter=nothing) == 0
    # Over every row that matches, whatever the page; null without calculations.
    answer = await query(client, database, limit=1, calcs={p["Score"]: "sum"})
    assert len(answer["rows"]) == 1 and answer["aggregates"][p["Score"]]["value"] == 15.5
    assert (await query(client, database))["aggregates"] is None
    # A calculation that does not fit the type is refused (query and view).
    response = await _query_status(client, database, calcs={p["Stage"]: "sum"})
    assert response.status_code == 400 and response.json()["error"]["code"] == "wiki_invalid_view"
    view_id = database["views"][0]["id"]
    await _put_view(client, database, view_id, expect=400, calcs={p["Done"]: "count_empty"})
    await _put_view(client, database, view_id, expect=400, calcs={"nope": "count_all"})
    await _put_view(client, database, view_id, expect=422, calcs={p["Score"]: "mode"})
    # Saved: the view's; the query's own replaces them.
    await _put_view(client, database, view_id, calcs={p["Score"]: "max", "title": "count_all"})
    answer = await query(client, database, view_id=view_id)
    assert answer["aggregates"] == {
        p["Score"]: {"fn": "max", "value": 10.0},
        "title": {"fn": "count_all", "value": 4},
    }
    answer = await query(client, database, view_id=view_id, calcs={p["Score"]: "min"})
    assert answer["aggregates"] == {p["Score"]: {"fn": "min", "value": 1.5}}
    assert (await query(client, database, view_id=view_id, calcs={}))["aggregates"] is None
    # A sum with no float noise.
    await add_row(client, database, "r5", {p["Score"]: 0.1})
    await add_row(client, database, "r6", {p["Score"]: 0.2})
    small = where({"prop_id": p["Score"], "op": "lt", "value": 1})
    assert await calc("Score", "sum", filter=small) == 0.3


async def test_calculations_per_group(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice, bob, database = await _calc_setup(client, db, as_user)
    p = {n: prop_id(database, n) for n in ("Score", "Stage", "Tags", "Readers")}
    a, b = option_id(database, "Stage", "A"), option_id(database, "Stage", "B")
    x, y = option_id(database, "Tags", "x"), option_id(database, "Tags", "y")
    calcs = {p["Score"]: "sum", "title": "count_all"}
    answer = await query(
        client, database, grouped=True, group_by={"prop_id": p["Stage"]}, calcs=calcs
    )
    by_key = {g["key"]: g["aggregates"] for g in answer["groups"]}
    assert by_key[a] == {
        p["Score"]: {"fn": "sum", "value": 5.5},
        "title": {"fn": "count_all", "value": 2},
    }
    assert by_key[b][p["Score"]]["value"] == 10.0
    assert by_key[""][p["Score"]]["value"] is None and by_key[""]["title"]["value"] == 1
    assert answer["aggregates"][p["Score"]]["value"] == 15.5
    # A row of several groups counts in each, once overall; a hidden group has none.
    answer = await query(
        client,
        database,
        grouped=True,
        group_by={"prop_id": p["Tags"], "hidden": [y]},
        calcs=calcs,
    )
    by_key = {g["key"]: g["aggregates"] for g in answer["groups"]}
    assert by_key[x][p["Score"]]["value"] == 5.5 and by_key[y] is None
    assert by_key[""]["title"]["value"] == 2
    assert answer["aggregates"]["title"]["value"] == 4  # r1 (in x and hidden y) once
    answer = await query(
        client,
        database,
        grouped=True,
        group_by={"prop_id": p["Readers"], "hide_empty": True},
        calcs={"title": "count_all"},
    )
    by_key = {g["key"]: g["aggregates"]["title"]["value"] for g in answer["groups"]}
    assert by_key == {str(alice.id): 2, str(bob.id): 1, "": 2}
    # An older client (no `grouped`) gets the overall calculations only.
    view_id = database["views"][0]["id"]
    await _put_view(
        client, database, view_id, group_by={"prop_id": p["Stage"], "hidden": [b]}, calcs=calcs
    )
    answer = await query(client, database, view_id=view_id)
    assert answer["groups"] is None
    assert answer["aggregates"][p["Score"]]["value"] == 5.5  # hidden group's rows left out


async def test_calculations_count_only_what_the_reader_may_see(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    """A relation counts the linked rows the reader can read; rows in the trash and row
    templates are never counted (WIKI.md §5.7, §34.2)."""
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    secret = await create_database(client, title="Secret", access_="private")
    shared = await create_database(client, title="Shared")
    hidden_row = await add_row(client, secret, "SECRET")
    open_row = await add_row(client, shared, "Open")
    database = await create_database(client)
    await schema(
        client,
        database,
        {
            "op": "add",
            "name": "Refs",
            "type": "relation",
            "relation": {"database_id": secret["page_id"]},
        },
        {
            "op": "add",
            "name": "Mixed",
            "type": "relation",
            "relation": {"database_id": shared["page_id"]},
        },
        {"op": "add", "name": "Score", "type": "number"},
    )
    refs, mixed, score = (prop_id(database, n) for n in ("Refs", "Mixed", "Score"))
    await add_row(
        client, database, "one", {refs: [hidden_row["id"]], mixed: [open_row["id"]], score: 1}
    )
    await add_row(client, database, "two", {score: 2})
    trashed = await add_row(client, database, "trashed", {score: 100})
    assert (await client.delete(f"{API}/wiki/pages/{trashed['id']}")).status_code in (200, 204)
    template = await client.post(
        f"{API}/wiki/databases/{database['page_id']}/rows",
        json={
            "title": "tpl",
            "props": {score: 1000},
            "is_template": True,
            "client_save_id": str(uuid.uuid4()),
        },
    )
    assert template.status_code == 201, template.text
    calcs = {refs: "count_values", mixed: "count_unique", score: "sum", "title": "count_all"}
    mine = (await query(client, database, calcs=calcs))["aggregates"]
    assert mine[refs]["value"] == 1 and mine[mixed]["value"] == 1
    assert mine[score]["value"] == 3 and mine["title"]["value"] == 2

    as_user(bob)
    theirs = (await query(client, database, calcs={**calcs, refs: "count_empty"}))["aggregates"]
    # The row linked to Alice's private row is not empty for Bob (its 「アクセスできない
    # ページ」 shows) but the row is never counted as a value.
    assert theirs[refs]["value"] == 1
    theirs = (await query(client, database, calcs={refs: "count_values"}))["aggregates"]
    assert theirs[refs]["value"] == 0
    theirs = (await query(client, database, calcs={refs: "count_unique"}))["aggregates"]
    assert theirs[refs]["value"] == 0
    # Someone who cannot read the database gets nothing at all.
    carol = await make_user(db, "carol")
    as_user(alice)
    await set_access(client, database["page_id"], [("user", str(alice.id), "full")], inherit=False)
    as_user(carol)
    response = await _query_status(client, database, calcs=calcs)
    assert response.status_code in (403, 404)
