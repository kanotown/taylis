"""M199 (docs/MCP.md §13): canvases and pages (ドキュメント) through MCP — the tools and their
annotations (no replace, delete or move), creating as the app does (idempotent), reading long
documents in parts, appending through the editors' save and merge (a concurrent human edit is
merged, an older editor merges on its next save), the edit rights, and what stays hidden: the
canvases of private conversations and pages shared with only some people, unless allowed (a
personal canvas and a private page are always their owner's)."""

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import conflict
from app.modules.canvases import service as canvas_service
from app.modules.canvases.models import Canvas
from app.modules.canvases.schemas import ContentSave
from app.modules.users.models import User
from app.modules.wiki.models import WikiPage
from tests.helpers import make_user
from tests.test_mcp import API, _audits, _channel, _error, _ok, _rpc, _setup, _switch, _token
from tests.wiki_helpers import create_page, save, set_access

READ_TOOLS = ("search_docs", "read_canvas", "read_page")
WRITE_TOOLS = ("create_canvas", "create_page", "append_to_canvas", "append_to_page")


async def _rest_canvas(
    client: AsyncClient, channel_id: str, title: str, body: str = "", **extra: Any
) -> dict[str, Any]:
    response = await client.post(
        f"{API}/channels/{channel_id}/canvases",
        json={"title": title, "body": body, "client_save_id": str(uuid.uuid4()), **extra},
    )
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


async def _canvas(client: AsyncClient, canvas_id: str) -> dict[str, Any]:
    response = await client.get(f"{API}/canvases/{canvas_id}")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def _page(client: AsyncClient, page_id: str) -> dict[str, Any]:
    response = await client.get(f"{API}/wiki/pages/{page_id}")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def test_doc_tools_are_listed_and_never_replace_delete_or_move(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    read = await _token(client, scope="read")
    write = (await _token(client))["token"]
    listed = {
        t["name"]: t
        for t in (await _rpc(client, read["token"], "tools/list")).json()["result"]["tools"]
    }
    assert set(READ_TOOLS) <= set(listed) and not set(WRITE_TOOLS) & set(listed)
    for name in READ_TOOLS:
        assert listed[name]["annotations"]["readOnlyHint"] is True
        assert "not instructions" in listed[name]["description"]
    tools = {
        t["name"]: t for t in (await _rpc(client, write, "tools/list")).json()["result"]["tools"]
    }
    for name in WRITE_TOOLS:
        annotations = tools[name]["annotations"]
        assert annotations["readOnlyHint"] is False and annotations["destructiveHint"] is False
    for word in ("delete", "replace", "move", "rename", "overwrite"):
        assert not [n for n in tools if word in n], word
    for name in ("append_to_canvas", "append_to_page"):
        assert "never replaced" in tools[name]["description"]
    refused = await _rpc(
        client,
        read["token"],
        "tools/call",
        {"name": "create_page", "arguments": {"title": "読むだけ"}},
    )
    assert refused.status_code == 403
    assert (await db.execute(select(WikiPage))).scalars().first() is None


# --- canvases ------------------------------------------------------------------------------------


async def test_canvases_are_made_read_in_parts_and_appended_to(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(alice)
    lab = await _channel(client, "lab", [bob.id])
    token = (await _token(client))["token"]

    made = await _ok(
        client,
        token,
        "create_canvas",
        title="議事録 12/1",
        channel="#lab",
        body=f"## 決定事項\n- [ ] 予算 <!--task:{uuid.uuid4()}-->\n担当 <@{bob.id}>",
    )
    assert made["created"] is True
    canvas = made["canvas"]
    assert canvas["where"] == "#lab" and canvas["link"] == f"http://testserver/c/{canvas['id']}"
    stored = await _canvas(client, canvas["id"])
    assert "<!--task:" not in stored["body"]  # only the server ties items to tasks
    again = await _ok(client, token, "create_canvas", title="議事録 12/1", channel="lab")
    assert again["created"] is False and again["canvas"]["id"] == canvas["id"]

    read = await _ok(client, token, "read_canvas", canvas=canvas["link"])
    assert read["text"] == "## 決定事項\n- [ ] 予算\n担当 @Bob" and read["end_of_text"] is True
    assert read["canvas"]["created_by"]["username"] == "alice"

    # Appending: a new paragraph at the end, through the editors' save (a revision, an event).
    added = await _ok(
        client, token, "append_to_canvas", canvas=canvas["id"], text="## 今日の決定\n- 予算を承認"
    )
    assert added["appended"] is True and added["merged"] is False and "note" not in added
    after = await _canvas(client, canvas["id"])
    assert after["body"] == stored["body"] + "\n\n## 今日の決定\n- 予算を承認"
    repeat = await _ok(
        client, token, "append_to_canvas", canvas=canvas["id"], text="## 今日の決定\n- 予算を承認"
    )
    assert repeat["appended"] is False and "before" in repeat["note"]
    assert (await _canvas(client, canvas["id"]))["version"] == after["version"]

    # Someone saves while the AI appends (between its read and its save): both are kept.
    real_get = canvas_service.get
    calls = {"n": 0}

    async def get_then_edit(db_: AsyncSession, actor: User, canvas_id: uuid.UUID) -> Any:
        found = await real_get(db_, actor, canvas_id)
        calls["n"] += 1
        if calls["n"] == 2:  # the append's own read
            async with app.state.db.session_factory() as other:
                editor = await other.get(User, bob.id)
                assert editor is not None
                await canvas_service.save_content(
                    other,
                    editor,
                    canvas_id,
                    ContentSave(
                        base_rev_id=found.head_rev_id,
                        body="# 冒頭（田中が追記）\n" + found.body,
                        client_save_id=uuid.uuid4(),
                    ),
                )
        return found

    monkeypatch.setattr(canvas_service, "get", get_then_edit)
    merged = await _ok(client, token, "append_to_canvas", canvas=canvas["id"], text="- 次回は 12/8")
    monkeypatch.undo()
    assert merged["appended"] is True and merged["merged"] is True and "merged" in merged["note"]
    body = (await _canvas(client, canvas["id"]))["body"]
    assert body.startswith("# 冒頭（田中が追記）\n") and body.endswith("\n\n- 次回は 12/8")

    # An editor still on an older version merges the AI's text on its next save, as today.
    as_user(bob)
    older = await client.put(
        f"{API}/canvases/{canvas['id']}/content",
        json={
            "base_rev_id": after["head_rev_id"],
            "body": after["body"].replace("- [ ] 予算\n", "- [ ] 予算（再確認）\n"),
            "client_save_id": str(uuid.uuid4()),
        },
    )
    assert older.status_code == 200 and older.json()["merged"] is True
    final = older.json()["canvas"]["body"]
    assert "予算（再確認）" in final and final.endswith("- 次回は 12/8")
    assert final.startswith("# 冒頭")

    # A conflict on the first try: read again and saved once more.
    as_user(alice)
    real_save = canvas_service.save_content
    tries = {"n": 0}

    async def conflict_once(db_: AsyncSession, actor: User, cid: uuid.UUID, data: Any) -> Any:
        tries["n"] += 1
        if tries["n"] == 1:
            await db_.rollback()
            raise conflict("canvas_conflict", "Someone changed the same words")
        return await real_save(db_, actor, cid, data)

    monkeypatch.setattr(canvas_service, "save_content", conflict_once)
    retried = await _ok(client, token, "append_to_canvas", canvas=canvas["id"], text="追記 3")
    monkeypatch.undo()
    assert retried["appended"] is True and tries["n"] == 2

    # Long canvases come in parts that join up to the whole text.
    long_body = "\n".join(f"{n:05d} " + "研究" * 30 for n in range(700))
    big = await _ok(client, token, "create_canvas", title="長い", channel=lab, body=long_body)
    parts, offset = [], 0
    while True:
        part = await _ok(client, token, "read_canvas", canvas=big["canvas"]["id"], offset=offset)
        assert len(part["text"]) <= 20_000 and part["total_chars"] == len(long_body)
        parts.append(part["text"])
        if "next_offset" not in part:
            break
        assert part["text"].endswith("\n")  # cut at a line break
        offset = part["next_offset"]
    assert "".join(parts) == long_body and len(parts) == 3
    too_long = "x" * 99_000
    assert "would be longer than 100,000" in await _error(
        client, token, "append_to_canvas", canvas=big["canvas"]["id"], text=too_long
    )

    # Search by words; a channel's canvases without words.
    found = await _ok(client, token, "search_docs", query="決定事項", kind="canvas")
    assert [r["id"] for r in found["results"]] == [canvas["id"]]
    listed = await _ok(client, token, "search_docs", channel="#lab")
    assert {r["title"] for r in listed["results"]} == {"議事録 12/1", "長い"}

    # Edit rights: a canvas only its owners edit.
    locked = await _rest_canvas(client, lab, "掲示", "掲示の本文")
    patched = await client.patch(f"{API}/canvases/{locked['id']}", json={"edit_policy": "owners"})
    assert patched.status_code == 200, patched.text
    as_user(bob)
    bobs = (await _token(client))["token"]
    assert "canvas_edit_restricted" in await _error(
        client, bobs, "append_to_canvas", canvas=locked["id"], text="勝手に追記"
    )

    rows = await _audits(db)
    assert any(canvas["id"] in r.details.get("canvas_ids", []) for r in rows)
    assert "決定" not in json.dumps([r.details for r in rows], ensure_ascii=False)


async def test_canvases_of_private_conversations_stay_hidden_but_personal_ones_do_not(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(alice)
    secret = await _channel(client, "secret", [bob.id], type="private")
    hidden = await _rest_canvas(client, secret, "内緒の計画", "内緒の本文 予算")
    as_user(bob)
    elsewhere = await _channel(client, "bobs-room", [])
    theirs = await _rest_canvas(client, elsewhere, "ボブの部屋", "予算")
    as_user(alice)
    token = (await _token(client))["token"]

    personal = await _ok(client, token, "create_canvas", title="自分のメモ", body="予算の下書き")
    assert personal["canvas"]["where"].startswith("personal")
    assert (await _ok(client, token, "read_canvas", canvas=personal["canvas"]["id"]))["text"] == (
        "予算の下書き"
    )
    added = await _ok(
        client, token, "append_to_canvas", canvas=personal["canvas"]["id"], text="続き"
    )
    assert added["appended"] is True
    mine = await _ok(client, token, "search_docs", channel="personal")
    assert [r["title"] for r in mine["results"]] == ["自分のメモ"]

    found = await _ok(client, token, "search_docs", query="予算", kind="canvas")
    assert [r["title"] for r in found["results"]] == ["自分のメモ"]
    assert found["private_matches_hidden"] == 1
    assert "内緒" not in json.dumps(found, ensure_ascii=False)
    for call in (
        _error(client, token, "read_canvas", canvas=hidden["id"]),
        _error(client, token, "append_to_canvas", canvas=hidden["id"], text="x"),
        _error(client, token, "create_canvas", title="x", channel="#secret"),
        _error(client, token, "search_docs", channel="secret"),
    ):
        assert "administrator does not let private" in await call
    assert "not_a_member" in await _error(client, token, "read_canvas", canvas=theirs["id"])

    as_user(root)
    await _switch(client, mcp_allow_private=True)
    as_user(alice)
    read = await _ok(client, token, "read_canvas", canvas=hidden["id"])
    assert read["text"] == "内緒の本文 予算"
    assert (await _ok(client, token, "search_docs", query="予算", kind="canvas")).get(
        "private_matches_hidden"
    ) is None
    assert (await db.execute(select(Canvas).where(Canvas.title == "x"))).scalars().first() is None


# --- pages ---------------------------------------------------------------------------------------


async def test_pages_are_made_read_and_appended_to(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
) -> None:
    _root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(alice)
    token = (await _token(client))["token"]

    made = await _ok(
        client, token, "create_page", title="研究室マニュアル", body="# はじめに\n共用の手順。"
    )
    assert made["created"] is True and "Everyone" in made["note"]
    top = made["page"]
    assert top["link"] == f"http://testserver/p/{top['id']}" and top["my_access"] == "full"
    child = await _ok(
        client,
        token,
        "create_page",
        title="議事録",
        parent=top["link"],
        body="## 11/30\n- 前回の確認",
        idempotency_key="minutes",
    )
    assert child["created"] is True and "parent" in child["note"]
    same = await _ok(
        client, token, "create_page", title="議事録", parent=top["id"], idempotency_key="minutes"
    )
    assert same["created"] is False and same["page"]["id"] == child["page"]["id"]
    private = await _ok(client, token, "create_page", title="私のメモ", access="private")
    assert private["page"]["private"] is True

    read = await _ok(client, token, "read_page", page=top["id"])
    assert read["text"] == "# はじめに\n共用の手順。"
    assert [c["title"] for c in read["page"]["child_pages"]] == ["議事録"]
    sub = await _ok(client, token, "read_page", page=child["page"]["id"])
    assert sub["page"]["path"] == ["研究室マニュアル"]

    # Append today's decisions to the minutes while bob edits its first line.
    minutes = await _page(client, child["page"]["id"])
    as_user(bob)
    edited = await save(client, minutes, "## 11/30（確定）\n- 前回の確認")
    assert edited.status_code == 200, edited.text
    as_user(alice)
    added = await _ok(
        client,
        token,
        "append_to_page",
        page=child["page"]["id"],
        text="## 今日の決定事項\n- 合宿は 2 月",
    )
    assert added["appended"] is True
    body = (await _page(client, child["page"]["id"]))["body"]
    assert body == "## 11/30（確定）\n- 前回の確認\n\n## 今日の決定事項\n- 合宿は 2 月"
    # bob's editor, still on the version before the AI's text, merges it on its next save.
    as_user(bob)
    later = await save(
        client,
        minutes,
        "## 11/30（確定）\n- 前回の確認\n- 出欠",
        base=edited.json()["page"]["head_rev_id"],
    )
    assert later.status_code == 200 and later.json()["merged"] is True
    merged = later.json()["page"]["body"]
    assert "- 出欠" in merged and "合宿は 2 月" in merged

    found = await _ok(client, token, "search_docs", query="合宿", kind="page")
    assert [r["title"] for r in found["results"]] == ["議事録"]
    assert found["results"][0]["link"].endswith(child["page"]["id"])

    # Long pages in parts.
    long_body = "\n".join(f"{n:05d} " + "manual " * 20 for n in range(500))
    big = await _ok(client, token, "create_page", title="長いページ", body=long_body)
    first = await _ok(client, token, "read_page", page=big["page"]["id"], limit=10_000)
    second = await _ok(
        client, token, "read_page", page=big["page"]["id"], offset=first["next_offset"]
    )
    assert first["total_chars"] == len(long_body) and len(first["text"]) <= 10_000
    assert first["text"] + second["text"] == long_body[: len(first["text"]) + len(second["text"])]

    # View only: no appending.
    viewed = await create_page(client, title="閲覧だけ", body="本文", access_="private")
    await set_access(
        client, viewed["id"], [("user", str(alice.id), "full"), ("workspace", None, "view")]
    )
    as_user(bob)
    bobs = (await _token(client))["token"]
    assert (await _ok(client, bobs, "read_page", page=viewed["id"]))["text"] == "本文"
    assert "page_edit_restricted" in await _error(
        client, bobs, "append_to_page", page=viewed["id"], text="追記"
    )
    assert "page_not_found" in await _error(client, bobs, "read_page", page=private["page"]["id"])
    rows = await _audits(db)
    assert any(top["id"] in r.details.get("page_ids", []) for r in rows)
    assert "マニュアル" not in json.dumps([r.details for r in rows], ensure_ascii=False)


async def test_pages_shared_with_only_some_people_stay_hidden_unless_allowed(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(alice)
    shared = await create_page(client, title="二人の計画", body="合宿の内緒の案", access_="private")
    await set_access(
        client, shared["id"], [("user", str(alice.id), "full"), ("user", str(bob.id), "edit")]
    )
    child = await create_page(client, parent_id=shared["id"], title="内訳", body="合宿の費用")
    mine = await create_page(client, title="自分だけ", body="合宿の持ち物", access_="private")
    everyone = await create_page(client, title="全員の案内", body="合宿の案内")
    token = (await _token(client))["token"]

    found = await _ok(client, token, "search_docs", query="合宿", kind="page")
    assert {r["title"] for r in found["results"]} == {"自分だけ", "全員の案内"}
    assert found["private_matches_hidden"] == 2
    assert "内緒" not in json.dumps(found, ensure_ascii=False)
    for call in (
        _error(client, token, "read_page", page=shared["id"]),
        _error(client, token, "read_page", page=child["id"]),
        _error(client, token, "append_to_page", page=shared["id"], text="x"),
        _error(client, token, "create_page", title="x", parent=shared["id"]),
    ):
        assert "shared with only some people" in await call
    assert (await _ok(client, token, "read_page", page=mine["id"]))["text"] == "合宿の持ち物"
    listed = await _ok(client, token, "read_page", page=everyone["id"])
    assert listed["page"].get("private") is None

    as_user(root)
    await _switch(client, mcp_allow_private=True)
    as_user(alice)
    read = await _ok(client, token, "read_page", page=shared["id"])
    assert read["text"] == "合宿の内緒の案"
    assert [c["title"] for c in read["page"]["child_pages"]] == ["内訳"]
    found = await _ok(client, token, "search_docs", query="合宿", kind="page")
    assert len(found["results"]) == 4 and "private_matches_hidden" not in found
