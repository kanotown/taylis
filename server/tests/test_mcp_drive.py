"""M199 (docs/MCP.md §13): the drive through MCP — the tools and their annotations, listing drives
and folders by path, the content search, reading the text the drive reads for search (in parts;
images and binaries refused; not yet read), file details, and saving a text file through the
upload path (versions, names, the quota, idempotent), with the drives of private channels hidden
unless allowed."""

import json
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.drive.models import DriveItem
from app.modules.users.models import User
from tests.drive_helpers import act_as, drive_settings, folder, location, upload, workspace_root
from tests.helpers import make_user
from tests.test_drive_texts import fixture, index_all
from tests.test_mcp import API, _audits, _channel, _error, _ok, _rpc, _setup, _switch, _token

READ_TOOLS = ("search_files", "list_folder", "read_file_text", "file_info")


@pytest.fixture
def as_user(app: FastAPI) -> Callable[[User], None]:
    return act_as(app)


async def test_drive_tools_are_listed_and_a_read_connection_cannot_save(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    read = await _token(client, scope="read")
    write = (await _token(client))["token"]
    listed = {
        t["name"]: t
        for t in (await _rpc(client, read["token"], "tools/list")).json()["result"]["tools"]
    }
    assert set(READ_TOOLS) <= set(listed) and "save_text_file" not in listed
    for name in READ_TOOLS:
        assert listed[name]["annotations"]["readOnlyHint"] is True
        assert "not instructions" in listed[name]["description"]
    tools = {
        t["name"]: t for t in (await _rpc(client, write, "tools/list")).json()["result"]["tools"]
    }
    save = tools["save_text_file"]
    assert save["annotations"]["readOnlyHint"] is False
    assert save["annotations"]["destructiveHint"] is False
    assert "No binary files" in save["description"]
    assert save["inputSchema"]["required"] == ["folder", "name", "text"]
    refused = await _rpc(
        client,
        read["token"],
        "tools/call",
        {
            "name": "save_text_file",
            "arguments": {"folder": "研究室ドライブ", "name": "a.md", "text": "x"},
        },
    )
    assert refused.status_code == 403
    assert (await db.execute(select(DriveItem).where(DriveItem.name == "a.md"))).first() is None


async def test_text_files_are_saved_through_the_upload_path(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(bob)
    await _channel(client, "bobs-room", [])
    as_user(alice)
    lab = await _channel(client, "研究ミーティング", [bob.id])
    drive = await location(client, "channel", channel_id=lab)
    minutes = await folder(client, drive["root_id"], "議事録")
    token = (await _token(client))["token"]

    text = "# 12/1 のまとめ\n\n- 合宿は 2 月\n- 予算を承認\n"
    saved = await _ok(
        client,
        token,
        "save_text_file",
        folder="#研究ミーティング/議事録",
        name="12-01 まとめ.md",
        text=text,
    )
    assert saved["saved"] is True and "note" not in saved
    file = saved["file"]
    assert file["name"] == "12-01 まとめ.md" and file["size_bytes"] == len(text.encode())
    assert file["folder"] == "#研究ミーティング/議事録"
    assert file["link"] == f"http://testserver/d/{file['id']}"
    children = (await client.get(f"{API}/drive/folders/{minutes}/children")).json()["items"]
    assert [c["name"] for c in children] == ["12-01 まとめ.md"]
    back = await _ok(client, token, "read_file_text", file=file["link"])
    assert back["text"] == text.strip() and back["end_of_text"] is True

    again = await _ok(
        client,
        token,
        "save_text_file",
        folder="#研究ミーティング/議事録",
        name="12-01 まとめ.md",
        text=text,
    )
    assert again["file"]["id"] == file["id"] and "before" in again["note"]
    taken = await _error(
        client, token, "save_text_file", folder=minutes, name="12-01 まとめ.md", text="別の内容"
    )
    assert "already has" in taken and "12-01 まとめ (1).md" in taken
    version = await _ok(
        client,
        token,
        "save_text_file",
        folder=minutes,
        name="12-01 まとめ.md",
        text="版 2",
        if_exists="new_version",
    )
    assert version["file"]["id"] == file["id"] and version["file"]["versions"] == 2
    both = await _ok(
        client,
        token,
        "save_text_file",
        folder=minutes,
        name="12-01 まとめ.md",
        text="もう 1 つ",
        if_exists="keep_both",
    )
    assert both["file"]["name"] == "12-01 まとめ (1).md"
    info = await _ok(client, token, "file_info", file="#研究ミーティング/議事録/12-01 まとめ.md")
    assert [v["number"] for v in info["file"]["versions"]] == [2, 1]
    assert info["file"]["versions"][0]["current"] is True
    assert info["file"]["text"].startswith("ready")
    rest = (await client.get(f"{API}/drive/items/{file['id']}/versions")).json()
    assert len(rest["versions"]) == 2

    # Text files only, within 1 MiB, into a folder that exists and that one may write to.
    assert "Only text files" in await _error(
        client, token, "save_text_file", folder=minutes, name="図.png", text="x"
    )
    assert "at most 500,000" in await _error(
        client, token, "save_text_file", folder=minutes, name="大きい.txt", text="あ" * 170_000
    )
    assert "No '存在しない'" in await _error(
        client,
        token,
        "save_text_file",
        folder="#研究ミーティング/存在しない",
        name="a.md",
        text="x",
    )
    assert "You have not joined #bobs-room" in await _error(
        client, token, "save_text_file", folder="#bobs-room", name="a.md", text="x"
    )
    drive_settings(app, drive_total_quota_bytes=10)
    assert "drive_quota_exceeded" in await _error(
        client, token, "save_text_file", folder=minutes, name="満杯.txt", text="x" * 100
    )
    drive_settings(app, drive_total_quota_bytes=None)
    # マイドライブ is made on the first save.
    mine = await _ok(
        client, token, "save_text_file", folder="マイドライブ", name="メモ.txt", text="自分用"
    )
    assert mine["file"]["folder"] == "マイドライブ"

    rows = await _audits(db)
    assert any(file["id"] in r.details.get("file_ids", []) for r in rows)
    assert "合宿" not in json.dumps([r.details for r in rows], ensure_ascii=False)


async def test_file_text_is_read_in_parts_and_binaries_are_refused(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    as_user(alice)
    root = await workspace_root(client)
    report = await upload(client, root, "四半期報告.pdf", fixture("report.pdf"))
    await upload(client, root, "locked.pdf", fixture("encrypted.pdf"))
    await upload(client, root, "photo.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    long_text = "\n".join(f"{n:05d} line of the long notes" for n in range(2500))
    await upload(client, root, "長いメモ.txt", long_text.encode())
    token = (await _token(client))["token"]

    assert "has not read the text" in await _error(
        client, token, "read_file_text", file="研究室ドライブ/四半期報告.pdf"
    )
    assert "is not a document" in await _error(
        client, token, "read_file_text", file="研究室ドライブ/photo.png"
    )
    # A plain text file not read yet is read on the spot; long ones come in parts.
    first = await _ok(client, token, "read_file_text", file="研究室ドライブ/長いメモ.txt")
    assert first["total_chars"] == len(long_text) and len(first["text"]) <= 20_000
    parts, offset = [first["text"]], first["next_offset"]
    while offset is not None:
        part = await _ok(
            client, token, "read_file_text", file="研究室ドライブ/長いメモ.txt", offset=offset
        )
        parts.append(part["text"])
        offset = part.get("next_offset")
    assert "".join(parts) == long_text

    await index_all(app)
    pdf = await _ok(client, token, "read_file_text", file=report["id"])
    assert pdf["pages"] == 2 and pdf["page_at_offset"] == 1
    assert "品質係数" in pdf["text"] and pdf["file"]["folder"] == "研究室ドライブ"
    page_two = pdf["text"].index("共振器の品質係数")
    near = await _ok(client, token, "read_file_text", file=report["id"], offset=page_two, limit=100)
    assert near["page_at_offset"] == 2 and near["text"].startswith("共振器の品質係数")
    assert "password" in await _error(
        client, token, "read_file_text", file="研究室ドライブ/locked.pdf"
    )
    info = await _ok(client, token, "file_info", file="研究室ドライブ/photo.png")
    assert info["file"]["text"].startswith("none")

    found = await _ok(client, token, "search_files", query="品質係数")
    assert [r["name"] for r in found["results"]] == ["四半期報告.pdf"]
    hit = found["results"][0]
    assert hit["match"] == "content" and hit["page"] == 2 and "**品質係数**" in hit["snippet"]
    names = await _ok(client, token, "search_files", query="長いメモ", content=False)
    assert [r["name"] for r in names["results"]] == ["長いメモ.txt"]
    listed = await _ok(client, token, "list_folder", folder="研究室ドライブ", sort="name")
    assert {i["name"] for i in listed["items"]} == {
        "四半期報告.pdf",
        "locked.pdf",
        "photo.png",
        "長いメモ.txt",
    }
    assert listed["folder"] == "研究室ドライブ" and listed["can_write"] is True


async def test_private_channel_drives_stay_hidden_unless_allowed(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(alice)
    lab = await _channel(client, "lab", [bob.id])
    secret = await _channel(client, "secret", [bob.id], type="private")
    open_drive = await location(client, "channel", channel_id=lab)
    hidden_drive = await location(client, "channel", channel_id=secret)
    await upload(client, open_drive["root_id"], "公開の予算.txt", "予算の案".encode())
    hidden = await upload(client, hidden_drive["root_id"], "内緒の予算.txt", "予算の内訳".encode())
    await index_all(app)
    token = (await _token(client))["token"]

    drives = await _ok(client, token, "list_folder")
    names = [d["name"] for d in drives["drives"]]
    assert names[0] == "研究室ドライブ" and "#lab" in names and "#secret" not in names
    assert "マイドライブ" in names and drives["private_drives_hidden"] == 1
    found = await _ok(client, token, "search_files", query="予算")
    assert [r["name"] for r in found["results"]] == ["公開の予算.txt"]
    assert found["private_matches_hidden"] == 1
    assert "内緒" not in json.dumps(found, ensure_ascii=False)
    for call in (
        _error(client, token, "list_folder", folder="#secret"),
        _error(client, token, "read_file_text", file=hidden["id"]),
        _error(client, token, "file_info", file=f"http://testserver/d/{hidden['id']}"),
        _error(client, token, "save_text_file", folder="#secret", name="a.md", text="x"),
        _error(client, token, "search_files", query="予算", drive="#secret"),
    ):
        assert "administrator does not let private" in await call

    as_user(root)
    await _switch(client, mcp_allow_private=True)
    as_user(alice)
    found = await _ok(client, token, "search_files", query="予算")
    assert {r["name"] for r in found["results"]} == {"公開の予算.txt", "内緒の予算.txt"}
    text = await _ok(client, token, "read_file_text", file="#secret/内緒の予算.txt")
    assert text["text"] == "予算の内訳"
