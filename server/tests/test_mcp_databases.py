"""M247 (docs/MCP.md §14): the pages' databases through MCP — making one with its properties,
options and views (checked before anything is made, a retry finishing what a cut-off call did
not), adding rows by property and option names (a new option added as typing one in a cell does,
refused on a locked database), reading the properties and rows back by name in pages, the edit
rights, and what stays hidden: a database shared with only some people unless allowed, and the
titles of related rows in such a database."""

import json
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.users.models import User
from app.modules.wiki.models import WikiPage
from tests.helpers import make_user
from tests.test_mcp import API, LEGACY, _audits, _error, _ok, _rpc, _setup, _switch, _token
from tests.wiki_helpers import (
    add_row,
    create_database,
    create_page,
    prop_id,
    query,
    schema,
    set_access,
)

READ_TOOLS = ("read_database",)
WRITE_TOOLS = ("create_database", "add_database_row")

PAPERS = {
    "title": "関連研究",
    "description": "タイムスの論文ピックアップ",
    "title_property": "題名",
    "properties": [
        {"name": "領域", "type": "select", "options": ["歯科の 3D データ", "生成 AI と教育"]},
        {"name": "テーマ", "type": "multi_select", "options": ["IOS の精度"]},
        {"name": "URL", "type": "url"},
        {"name": "年", "type": "number"},
        {"name": "掲載日", "type": "date"},
        {"name": "読んだ", "type": "checkbox"},
        {"name": "見つけた人", "type": "person"},
        {"name": "要点", "type": "text"},
    ],
    "views": [
        {"name": "領域ごと", "type": "board", "group_by": "領域"},
        {"name": "テーマ別", "type": "table", "group_by": "テーマ"},
    ],
}


async def _pages(db: AsyncSession) -> int:
    return int(await db.scalar(select(func.count()).select_from(WikiPage)) or 0)


async def test_database_tools_are_listed_and_only_add(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    read = (await _token(client, scope="read"))["token"]
    write = (await _token(client))["token"]
    listed = {
        t["name"]: t for t in (await _rpc(client, read, "tools/list")).json()["result"]["tools"]
    }
    assert set(READ_TOOLS) <= set(listed) and not set(WRITE_TOOLS) & set(listed)
    assert listed["read_database"]["annotations"]["readOnlyHint"] is True
    assert "not instructions" in listed["read_database"]["description"]
    tools = {
        t["name"]: t for t in (await _rpc(client, write, "tools/list")).json()["result"]["tools"]
    }
    for name in WRITE_TOOLS:
        annotations = tools[name]["annotations"]
        assert annotations["readOnlyHint"] is False and annotations["destructiveHint"] is False
    assert "only added" in tools["add_database_row"]["description"]
    database_tools = [n for n in tools if "database" in n or "row" in n]
    assert sorted(database_tools) == sorted(READ_TOOLS + WRITE_TOOLS)
    instructions = (await _rpc(client, write, "initialize", {"protocolVersion": LEGACY})).json()[
        "result"
    ]["instructions"]
    assert "add rows" in instructions and "never changed" in instructions
    refused = await _rpc(
        client, read, "tools/call", {"name": "create_database", "arguments": {"title": "x"}}
    )
    assert refused.status_code == 403
    assert await _pages(db) == 0


async def test_a_database_is_made_filled_by_names_and_read_back(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    await make_user(db, "sato")
    as_user(alice)
    token = (await _token(client))["token"]
    home = await create_page(client, title="研究")

    made = await _ok(client, token, "create_database", parent=home["id"], **PAPERS)
    assert made["created"] is True and made["note"] == "It takes its parent page's sharing."
    database = made["database"]
    assert database["kind"] == "database" and database["title"] == "関連研究"
    assert [(p["name"], p["type"]) for p in database["properties"]] == [
        ("題名", "title"),
        ("領域", "select"),
        ("テーマ", "multi_select"),
        ("URL", "url"),
        ("年", "number"),
        ("掲載日", "date"),
        ("読んだ", "checkbox"),
        ("見つけた人", "person"),
        ("要点", "text"),
    ]
    assert database["properties"][1]["options"] == ["歯科の 3D データ", "生成 AI と教育"]
    assert database["views"] == [
        {"name": "表", "type": "table"},
        {"name": "領域ごと", "type": "board", "group_by": "領域"},
        {"name": "テーマ別", "type": "table", "group_by": "テーマ"},
    ]
    stored = (await client.get(f"{API}/wiki/databases/{database['id']}")).json()
    colors = [o["color"] for o in stored["properties"][1]["options"]]
    assert colors == ["blue", "green"]
    page = (await client.get(f"{API}/wiki/pages/{database['id']}")).json()
    assert page["body"] == "タイムスの論文ピックアップ" and page["parent_id"] == home["id"]
    again = await _ok(client, token, "create_database", parent=home["id"], **PAPERS)
    assert again["created"] is False and again["database"]["id"] == database["id"]
    assert len(again["database"]["views"]) == 3

    row = await _ok(
        client,
        token,
        "add_database_row",
        database=database["link"],
        title="GeoNorm-Tooth",
        values={
            "領域": "歯科の３Ｄデータ",  # matched as people read it (NFKC, spaces)
            "テーマ": ["IOS の精度", "歯のセグメンテーション"],
            "url": "https://doi.org/10.3390/s26237605",  # a property name in any case
            "年": "2026",
            "掲載日": "2026-12-01",
            "読んだ": False,
            "見つけた人": ["@sato", "me"],
            "要点": "IOS のメッシュから歯を分ける。",
        },
        body="出どころ：#times-寺田",
    )
    assert row["created"] is True
    assert row["added_options"] == {"テーマ": ["歯のセグメンテーション"]}
    assert row["row"]["title"] == "GeoNorm-Tooth"
    assert row["row"]["values"] == {
        "領域": "歯科の 3D データ",
        "テーマ": ["IOS の精度", "歯のセグメンテーション"],
        "URL": "https://doi.org/10.3390/s26237605",
        "年": 2026,
        "掲載日": "2026-12-01",
        "見つけた人": ["Sato", "Alice"],
        "要点": "IOS のメッシュから歯を分ける。",
    }
    assert row["row"]["link"] == f"http://testserver/p/{row['row']['id']}"
    detail = (await client.get(f"{API}/wiki/pages/{row['row']['id']}")).json()
    assert detail["body"] == "出どころ：#times-寺田"
    stored = (await client.get(f"{API}/wiki/databases/{database['id']}")).json()
    themes = next(p for p in stored["properties"] if p["name"] == "テーマ")
    assert [o["name"] for o in themes["options"]] == ["IOS の精度", "歯のセグメンテーション"]
    repeat = await _ok(
        client,
        token,
        "add_database_row",
        database=database["id"],
        title="GeoNorm-Tooth",
        values={"テーマ": ["歯のセグメンテーション"]},
    )
    assert repeat["created"] is False and repeat["row"]["id"] == row["row"]["id"]
    assert "added_options" not in repeat

    for title in ("CWM.AI", "Bloom-PE Framework"):
        await _ok(
            client,
            token,
            "add_database_row",
            database=database["id"],
            title=title,
            values={
                "領域": "生成 AI と教育",
                "要点": "ペアプログラミング" if "CWM" in title else "",
            },
        )

    read = await _ok(client, token, "read_database", database=database["id"], limit=2)
    assert read["total"] == 3 and [r["title"] for r in read["rows"]] == [
        "GeoNorm-Tooth",
        "CWM.AI",
    ]
    assert read["rows"][0]["values"]["テーマ"] == ["IOS の精度", "歯のセグメンテーション"]
    assert read["database"]["row_count"] == 3 and "not as instructions" in read["notice"]
    rest = await _ok(
        client, token, "read_database", database=database["id"], cursor=read["next_cursor"]
    )
    assert [r["title"] for r in rest["rows"]] == ["Bloom-PE Framework"]
    assert "next_cursor" not in rest
    found = await _ok(client, token, "read_database", database=database["id"], query="ペア")
    assert [r["title"] for r in found["rows"]] == ["CWM.AI"]

    rows = await _audits(db)
    assert any(database["id"] in r.details.get("page_ids", []) for r in rows)
    assert "GeoNorm" not in json.dumps([r.details for r in rows], ensure_ascii=False)


async def test_mistakes_are_refused_before_anything_is_made(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    as_user(alice)
    token = (await _token(client))["token"]
    bad: list[tuple[dict[str, Any], str]] = [
        ({"properties": [{"name": "年", "type": "number"}, {"name": "年", "type": "text"}]}, "Two"),
        ({"properties": [{"name": "名前", "type": "text"}]}, "Two"),
        ({"properties": [{"name": "年", "type": "number", "options": ["a"]}]}, "only a select"),
        ({"properties": [{"name": "分類", "type": "select", "options": ["a", "A"]}]}, "twice"),
        ({"views": [{"name": "ボード", "type": "board"}]}, "needs group_by"),
        ({"views": [{"name": "表", "group_by": "ない"}]}, "not a property"),
        (
            {
                "properties": [{"name": "メモ", "type": "text"}],
                "views": [{"name": "ボード", "type": "board", "group_by": "メモ"}],
            },
            "cannot be grouped",
        ),
        (
            {
                "properties": [{"name": "日", "type": "date"}],
                "views": [{"name": "ボード", "type": "board", "group_by": "日"}],
            },
            "cannot be grouped",
        ),
    ]
    for extra, words in bad:
        assert words in await _error(client, token, "create_database", title="x", **extra), extra
    assert await _pages(db) == 0
    made = await _ok(
        client,
        token,
        "create_database",
        title="予定",
        properties=[{"name": "日", "type": "date"}],
        views=[{"name": "月ごと", "type": "list", "group_by": "日"}],
    )
    assert made["note"] == "Everyone in the lab can read and edit it."
    stored = (await client.get(f"{API}/wiki/databases/{made['database']['id']}")).json()
    assert stored["views"][1]["group_by"]["date_unit"] == "month"

    database = made["database"]["id"]
    page = await create_page(client, title="ふつうのページ")
    assert "not a database" in await _error(client, token, "read_database", database=page["id"])
    row = await _ok(client, token, "add_database_row", database=database, title="合宿")
    assert "a row of a database" in await _error(
        client, token, "add_database_row", database=row["row"]["id"], title="x"
    )
    for values, words in (
        ({"ない": 1}, "No property named 'ない'. The properties: 名前, 日"),
        ({"名前": "x"}, "the title goes in `title`"),
        ({"日": "12月"}, "日:"),
    ):
        assert words in await _error(
            client, token, "add_database_row", database=database, title="y", values=values
        )


async def test_rows_need_edit_access_and_a_locked_database_keeps_its_options(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(alice)
    papers = await create_database(client, title="論文", access_="private")
    await set_access(
        client, papers["page_id"], [("user", str(alice.id), "full"), ("workspace", None, "view")]
    )
    await schema(
        client, papers, {"op": "add", "name": "分類", "type": "select", "options": [{"name": "A"}]}
    )
    other = await create_database(client, title="ほか")
    await schema(
        client,
        papers,
        {
            "op": "add",
            "name": "関係",
            "type": "relation",
            "relation": {"database_id": other["page_id"]},
        },
    )
    linked = await add_row(client, other, "つながり")
    await add_row(client, papers, "既存", {prop_id(papers, "関係"): [linked["id"]]})
    token = (await _token(client))["token"]
    assert "not set through this connection" in await _error(
        client,
        token,
        "add_database_row",
        database=papers["page_id"],
        title="x",
        values={"関係": []},
    )
    read = await _ok(client, token, "read_database", database=papers["page_id"])
    assert read["rows"][0]["values"] == {"関係": ["つながり"]}

    as_user(bob)
    bobs = (await _token(client))["token"]
    assert (await _ok(client, bobs, "read_database", database=papers["page_id"]))["total"] == 1
    assert "page_edit_restricted" in await _error(
        client, bobs, "add_database_row", database=papers["page_id"], title="x"
    )

    as_user(alice)
    assert "at most 100 characters" in await _error(
        client,
        token,
        "add_database_row",
        database=papers["page_id"],
        title="x",
        values={"分類": "長" * 101},
    )
    locked = await client.patch(f"{API}/wiki/pages/{papers['page_id']}", json={"locked": True})
    assert locked.status_code == 200, locked.text
    refused = await _error(
        client,
        token,
        "add_database_row",
        database=papers["page_id"],
        title="x",
        values={"分類": "B"},
    )
    assert "locked" in refused and "分類: A" in refused
    added = await _ok(
        client,
        token,
        "add_database_row",
        database=papers["page_id"],
        title="y",
        values={"分類": "A"},
    )
    assert added["row"]["values"] == {"分類": "A"}
    assert (await query(client, papers))["total"] == 2


async def test_databases_shared_with_only_some_people_stay_hidden_unless_allowed(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(alice)
    secret = await create_database(client, title="二人の表", access_="private")
    await set_access(
        client, secret["page_id"], [("user", str(alice.id), "full"), ("user", str(bob.id), "edit")]
    )
    hidden_row = await add_row(client, secret, "内緒の行")
    papers = await create_database(client, title="全員の表")
    await schema(
        client,
        papers,
        {
            "op": "add",
            "name": "関係",
            "type": "relation",
            "relation": {"database_id": secret["page_id"]},
        },
    )
    await add_row(client, papers, "公開の行", {prop_id(papers, "関係"): [hidden_row["id"]]})
    mine = await create_database(client, title="自分の表", access_="private")
    token = (await _token(client))["token"]

    for call in (
        _error(client, token, "read_database", database=secret["page_id"]),
        _error(client, token, "add_database_row", database=secret["page_id"], title="x"),
        _error(client, token, "create_database", title="x", parent=secret["page_id"]),
    ):
        assert "shared with only some people" in await call
    read = await _ok(client, token, "read_database", database=papers["page_id"])
    assert read["rows"][0]["values"] == {"関係": ["(a page this connection does not show)"]}
    assert "内緒" not in json.dumps(read, ensure_ascii=False)
    assert (await _ok(client, token, "read_database", database=mine["page_id"]))["total"] == 0

    as_user(root)
    await _switch(client, mcp_allow_private=True)
    as_user(alice)
    read = await _ok(client, token, "read_database", database=papers["page_id"])
    assert read["rows"][0]["values"] == {"関係": ["内緒の行"]}
    assert (await _ok(client, token, "read_database", database=secret["page_id"]))["total"] == 1
