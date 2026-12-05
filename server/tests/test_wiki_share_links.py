"""M236 (docs/WIKI.md §34.3-17, §34.25): Docs pages' public links 「リンクで公開」.

One test (or more) per way a link could show more than it should: the token (only its SHA-256
kept, never in a log), who may make one (full access, not a guest; a page, not a database, a row
or a template), the workspace's switches, expiry, revocation, the trash, the creator losing full
access or leaving, the password (the unlock cookie, wrong passwords, brute force), unknown tokens
slowed down without an oracle, the subtree (only pages the creator has full access to, a restricted
child stops what is under it, pages outside), the body (embedded databases dropped, links to pages
not shown become their label, never an id), comments never sent, the pictures and files (only the
page's own, only by a fresh signature of this link and page), the headers, the page bar's 🌐, the
list, the events and their retention, the administrators.
"""

import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import redact_path
from app.core.ratelimit import RateLimiter
from app.core.time import utcnow
from app.modules.audit.models import AuditLog
from app.modules.users.models import User
from app.modules.wiki import public, shares
from app.modules.wiki.models import WikiShareEvent, WikiShareLink
from tests.drive_helpers import act_as
from tests.helpers import make_user
from tests.test_wiki_look import _png, _upload
from tests.wiki_helpers import API, create_database, create_page, key, save, set_access

VISITOR_IP = "203.0.113.7"
Actor = Callable[[User], None]


@pytest.fixture
def as_user(app: FastAPI) -> Actor:
    """The user loaded in the request's own session (tests/drive_helpers.py act_as): the tests
    expire their own session's objects while checking the database."""
    return act_as(app)


def visitor_client(app: FastAPI, ip: str = VISITOR_IP) -> AsyncClient:
    """A browser that is not signed in (its own cookie jar)."""
    return AsyncClient(
        transport=ASGITransport(app=app, client=(ip, 40000)), base_url="http://testserver"
    )


async def make_link(
    client: AsyncClient, page_id: str, *, expect: int = 201, **body: Any
) -> dict[str, Any]:
    made = await client.post(f"{API}/wiki/pages/{page_id}/links", json=body)
    assert made.status_code == expect, made.text
    out: dict[str, Any] = made.json()
    return out


def token_of(created: dict[str, Any]) -> str:
    path: str = created["path"]
    assert path.startswith("/s/")
    return path.removeprefix("/s/")


def code(response: Response) -> str:
    return str(response.json()["error"]["code"])


async def read(c: AsyncClient, token: str, page_id: str | None = None) -> Response:
    if page_id is None:
        return await c.get(f"{API}/shares/{token}/wiki")
    return await c.get(f"{API}/shares/{token}/wiki/pages/{page_id}")


async def events_of(db: AsyncSession, link_id: str) -> list[str]:
    db.expire_all()
    rows = await db.execute(
        select(WikiShareEvent.kind)
        .where(WikiShareEvent.link_id == uuid.UUID(link_id))
        .order_by(WikiShareEvent.id)
    )
    return list(rows.scalars().all())


PUBLIC_HEADERS = {
    "x-robots-tag": "noindex, nofollow, noarchive",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
    "x-content-type-options": "nosniff",
    "cache-control": "no-store",
}


def assert_public_headers(response: Response) -> None:
    for name, value in PUBLIC_HEADERS.items():
        assert response.headers.get(name) == value, (name, response.headers.get(name))
    assert "sandbox" in response.headers.get("content-security-policy", "")


async def page_of(client: AsyncClient, page_id: str) -> dict[str, Any]:
    response = await client.get(f"{API}/wiki/pages/{page_id}")
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    return out


# --- the body, pure ------------------------------------------------------------------------------


def test_the_body_keeps_only_what_the_link_shows() -> None:
    shown = uuid.UUID("0199a1b2-c3d4-7e5f-8a9b-000000000001")
    hidden = "0199a1b2-c3d4-7e5f-8a9b-000000000002"
    db = "0199a1b2-c3d4-7e5f-8a9b-000000000003"
    body = "\n".join(
        [
            f"見る [子のページ](page:{shown}) と",
            f"内部の [研究計画](page:{hidden}) へ。大文字 [X](page:{hidden.upper()})",
            f"![論文一覧](page:{db}#view=v1)",
            f"  ![埋め込み](page:{db})  ",
            f"![子](page:{shown})",
            f"[固定リンク](https://chat.example.ac.jp/p/{hidden}) と [同じ](https://x/p/{shown})",
            f"文の中の ![画像のような](page:{hidden}#view=x) もの",
            "```",
            f"[コードの中](page:{hidden})",
            "```",
            "![図](attachment:0190a2b4-0000-7000-8000-000000000001)",
        ]
    )
    out = public.public_body(body, {shown})
    lines = out.split("\n")
    assert lines[0] == f"見る [子のページ](page:{shown}) と"
    assert lines[1] == "内部の 研究計画 へ。大文字 X"
    assert lines[2] == "" and lines[3] == ""
    assert lines[4] == f"![子](page:{shown})"
    assert lines[5] == f"固定リンク と [同じ](https://x/p/{shown})"
    assert lines[6] == "文の中の 画像のような もの"
    assert lines[8] == "コードの中"
    assert lines[10] == "![図](attachment:0190a2b4-0000-7000-8000-000000000001)"
    assert db not in out and hidden.lower() not in out.lower()
    # A malformed id (not a UUID) is never kept as a link either.
    assert public.public_body("[a](page:zzzzzzzz-zzzz-zzzz-zzzz-zzzzzzzzzzzz)", set()) == (
        "[a](page:zzzzzzzz-zzzz-zzzz-zzzz-zzzzzzzzzzzz)"
    )
    assert public.public_body("[a](page:aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa-)", set()) == "a"


def test_tokens_never_reach_the_logs() -> None:
    token = shares.new_token()
    assert token.startswith("p.") and len(token) == 45 and "." not in token[2:]
    assert redact_path(f"/s/{token}") == "/s/***"
    assert redact_path(f"/api/v1/shares/{token}/wiki/pages/x") == "/api/v1/shares/***/wiki/pages/x"
    assert redact_path(f"/api/v1/shares/{token}/wiki/files/y") == "/api/v1/shares/***/wiki/files/y"


# --- making links ---------------------------------------------------------------------------------


async def test_a_link_is_a_random_token_kept_as_its_hash(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="新入生の案内", body="ようこそ")
    made = await make_link(client, page["id"], note="新入生")
    token = token_of(made)
    assert token.startswith(shares.TOKEN_PREFIX) and len(token) == 45
    assert made["url"] == made["path"]  # no PUBLIC_BASE_URL in the tests
    link = made["link"]
    assert link["state"] == "active" and link["subtree"] is False and link["note"] == "新入生"
    assert link["has_password"] is False and link["can_revoke"] is True
    # U5: 30 days by default.
    left = datetime.fromisoformat(link["expires_at"].replace("Z", "+00:00")) - utcnow()
    assert timedelta(days=29, hours=23) < left <= timedelta(days=30)
    row = (await db.execute(select(WikiShareLink))).scalar_one()
    assert row.token_hash == hashlib.sha256(token.encode()).digest()
    assert token.encode() not in bytes(row.token_hash)
    audit = (
        await db.execute(select(AuditLog).where(AuditLog.action == "wiki.link_created"))
    ).scalar_one()
    assert audit.details is not None and audit.details["page_id"] == page["id"]
    assert token not in json.dumps(audit.details)
    # The address is never shown again.
    listed = (await client.get(f"{API}/wiki/pages/{page['id']}/links")).json()
    assert token not in json.dumps(listed)
    assert listed["policy"] == {
        "enabled": True,
        "can_share": True,
        "max_days": 90,
        "default_days": 30,
        "password_required": False,
    }
    async with visitor_client(app) as visitor:
        info = await read(visitor, token)
        assert info.status_code == 200, info.text
        assert_public_headers(info)
        assert info.json()["root_id"] == page["id"] and info.json()["unlocked"] is True
        shown = await read(visitor, token, page["id"])
        assert shown.status_code == 200 and shown.json()["body"] == "ようこそ"
        assert_public_headers(shown)
    assert await events_of(db, link["id"]) == ["open"]
    used = await db.get(WikiShareLink, uuid.UUID(link["id"]))
    assert used is not None and used.last_used_at is not None


async def test_who_may_make_links_and_the_workspace_policy(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    carol = await make_user(db, "carol")
    guest = await make_user(db, "gina", role="guest")
    admin = await make_user(db, "ada", role="admin")
    as_user(alice)
    page = await create_page(client, title="Shared")  # workspace: edit, alice: full
    private = await create_page(client, title="Mine", access_="private")
    await set_access(
        client,
        page["id"],
        [
            ("workspace", None, "edit"),
            ("user", str(alice.id), "full"),
            ("user", str(guest.id), "full"),
        ],
    )
    database = await create_database(client, title="Papers")
    template = await create_page(client, title="Tpl", is_template=True)

    as_user(bob)  # edit only
    denied = await client.post(f"{API}/wiki/pages/{page['id']}/links", json={})
    assert denied.status_code == 403 and code(denied) == "page_manage_restricted"
    assert (await client.get(f"{API}/wiki/pages/{page['id']}/links")).status_code == 403
    as_user(carol)  # cannot read the private page: it does not exist for her
    missing = await client.post(f"{API}/wiki/pages/{private['id']}/links", json={})
    assert missing.status_code == 404 and code(missing) == "page_not_found"
    as_user(guest)  # full access by name, but a guest
    refused = await client.post(f"{API}/wiki/pages/{page['id']}/links", json={})
    assert refused.status_code == 403 and code(refused) == "guest_restricted"

    as_user(alice)
    for target in (database["page_id"], template["id"]):
        wrong = await client.post(f"{API}/wiki/pages/{target}/links", json={})
        assert wrong.status_code == 409 and code(wrong) == "wiki_link_not_page", wrong.text
    too_long = await client.post(
        f"{API}/wiki/pages/{page['id']}/links",
        json={"expires_at": (utcnow() + timedelta(days=120)).isoformat()},
    )
    assert too_long.status_code == 422 and code(too_long) == "share_link_expiry_too_long"
    never = await client.post(f"{API}/wiki/pages/{page['id']}/links", json={"expires_at": None})
    assert never.status_code == 422 and code(never) == "share_link_expiry_too_long"
    short = await client.post(f"{API}/wiki/pages/{page['id']}/links", json={"password": "abc"})
    assert short.status_code == 422

    # The administrators' switches (docs.admin only).
    as_user(bob)
    assert (await client.get(f"{API}/admin/wiki/link-settings")).status_code == 403
    assert (
        await client.patch(f"{API}/admin/wiki/link-settings", json={"links_enabled": False})
    ).status_code == 403
    as_user(admin)
    changed = await client.patch(
        f"{API}/admin/wiki/link-settings",
        json={"link_max_days": None, "link_password_required": True},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json() == {
        "links_enabled": True,
        "link_max_days": None,
        "link_password_required": True,
        "default_days": 30,
    }
    as_user(alice)
    needs = await client.post(f"{API}/wiki/pages/{page['id']}/links", json={"expires_at": None})
    assert needs.status_code == 422 and code(needs) == "share_link_password_required"
    forever = await make_link(client, page["id"], expires_at=None, password="secret-1")
    assert forever["link"]["expires_at"] is None and forever["link"]["has_password"] is True
    as_user(admin)
    off = await client.patch(f"{API}/admin/wiki/link-settings", json={"links_enabled": False})
    assert off.status_code == 200 and off.json()["links_enabled"] is False
    as_user(alice)
    stopped = await client.post(f"{API}/wiki/pages/{page['id']}/links", json={"password": "pw12"})
    assert stopped.status_code == 403 and code(stopped) == "wiki_links_disabled"
    listed = (await client.get(f"{API}/wiki/pages/{page['id']}/links")).json()
    assert listed["policy"]["enabled"] is False and listed["policy"]["can_share"] is False
    assert [link["state"] for link in listed["links"]] == ["paused"]
    async with visitor_client(app) as visitor:
        gone = await read(visitor, token_of(forever))
        assert gone.status_code == 410 and code(gone) == "share_link_unavailable"
    actions = (
        (await db.execute(select(AuditLog.action).where(AuditLog.target_type == "workspace")))
        .scalars()
        .all()
    )
    assert list(actions).count("workspace.settings_updated") == 2


# --- what the public side shows ------------------------------------------------------------------


async def test_the_page_shows_nothing_beyond_itself(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    root = await create_page(client, title="公開する")
    child = await create_page(client, title="子", parent_id=root["id"])
    secret = await create_page(client, title="秘密の研究計画", access_="private")
    database = await create_database(client, title="非公開の論文一覧", parent_id=root["id"])
    other = await create_page(client, title="別のページ")
    mine = await _upload(client)
    theirs = await _upload(client)
    other_page = await page_of(client, other["id"])
    assert (await save(client, other_page, f"![x](attachment:{theirs})\n")).status_code == 200
    body = "\n".join(
        [
            f"見出し <@{bob.id}> さんへ",
            f"子：[子のページ](page:{child['id']})",
            f"秘密：[研究計画](page:{secret['id']})",
            f"![論文](page:{database['page_id']})",
            f"![図](attachment:{mine})",
            f"![別のページの図](attachment:{theirs})",
        ]
    )
    head = await page_of(client, root["id"])
    assert (await save(client, head, body)).status_code == 200
    comment = await client.post(
        f"{API}/wiki/pages/{root['id']}/comments",
        json={"body": "内部だけのコメント", "client_id": key()},
    )
    assert comment.status_code == 201, comment.text
    made = await make_link(client, root["id"])
    token = token_of(made)

    async with visitor_client(app) as visitor:
        shown = await read(visitor, token, root["id"])
        assert shown.status_code == 200, shown.text
        out = shown.json()
        text = shown.text
        # Links to pages the link does not show are their label, an embedded database is gone.
        assert out["body"].split("\n") == [
            f"見出し <@{bob.id}> さんへ",
            "子：子のページ",
            "秘密：研究計画",
            "",
            f"![図](attachment:{mine})",
            f"![別のページの図](attachment:{theirs})",
        ]
        for leak in (
            secret["id"],
            child["id"],  # not shown without the subpages
            database["page_id"],
            "秘密の研究計画",
            "非公開の論文一覧",
            "内部だけのコメント",
            str(alice.id),
            "Alice",
        ):
            assert leak not in text, leak
        assert out["users"] == {str(bob.id): "Bob"}
        assert out["children"] == [] and out["breadcrumbs"] == [] and out["pages"] == []
        # Only the page's own picture, by a signed address.
        assert [f["id"] for f in out["files"]] == [mine]
        picture = out["files"][0]
        assert f"/api/v1/shares/{token}/wiki/files/{mine}?" in picture["url"]
        got = await visitor.get(picture["url"])
        assert got.status_code == 200 and got.content == _png()
        assert got.headers["content-type"] == "image/png"
        assert got.headers["content-disposition"].startswith("inline")
        assert_public_headers(got)
        down = await visitor.get(picture["download_url"])
        assert down.status_code == 200 and down.headers["content-disposition"].startswith(
            "attachment"
        )
        # Another page's file with a signature made for this page is refused.
        query = public.file_query(
            app.state.settings,
            uuid.UUID(made["link"]["id"]),
            uuid.UUID(root["id"]),
            uuid.UUID(theirs),
        )
        stolen = await visitor.get(f"{API}/shares/{token}/wiki/files/{theirs}", params=query)
        assert stolen.status_code == 404 and code(stolen) == "attachment_not_found"
        # A signature for one file does not open another, a tampered or old one nothing.
        params = dict(p.split("=", 1) for p in picture["url"].split("?", 1)[1].split("&"))
        moved = await visitor.get(f"{API}/shares/{token}/wiki/files/{theirs}", params=params)
        assert moved.status_code == 403 and code(moved) == "share_file_expired"
        tampered = {**params, "sig": "0" * 64}
        bad = await visitor.get(f"{API}/shares/{token}/wiki/files/{mine}", params=tampered)
        assert bad.status_code == 403
        old = public.file_query(
            app.state.settings,
            uuid.UUID(made["link"]["id"]),
            uuid.UUID(root["id"]),
            uuid.UUID(mine),
            now=utcnow().timestamp() - 7200,
        )
        stale = await visitor.get(f"{API}/shares/{token}/wiki/files/{mine}", params=old)
        assert stale.status_code == 403 and code(stale) == "share_file_expired"
        # Other pages, the database and the comments are not reachable through the link.
        for page_id in (child["id"], secret["id"], database["page_id"], other["id"]):
            hidden = await read(visitor, token, page_id)
            assert hidden.status_code == 404 and code(hidden) == "page_not_found"
        for path in ("comments", "links", "revisions", "backlinks"):
            assert (
                await visitor.get(f"{API}/shares/{token}/wiki/pages/{root['id']}/{path}")
            ).status_code in (404, 405)


async def test_subpages_only_where_the_creator_has_full_access(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    root = await create_page(client, title="マニュアル")
    first = await create_page(client, title="1. 入室", parent_id=root["id"])
    second = await create_page(client, title="2. 機器", parent_id=root["id"])
    deep = await create_page(client, title="2-1. 顕微鏡", parent_id=second["id"])
    await create_database(client, title="備品", parent_id=root["id"])
    sibling = await create_page(client, title="隣のページ")
    # A child only bob has full access to: it and what is under it are not alice's to publish.
    bobs = await create_page(client, title="ボブの下書き", parent_id=root["id"])
    await set_access(
        client,
        bobs["id"],
        [("user", str(bob.id), "full"), ("user", str(alice.id), "view")],
        inherit=False,
    )
    as_user(bob)
    under_bobs = await create_page(client, title="その下", parent_id=bobs["id"])
    as_user(alice)
    head = await page_of(client, root["id"])
    body = f"[入室](page:{first['id']}) [ボブ](page:{bobs['id']}) [隣](page:{sibling['id']})"
    assert (await save(client, head, body)).status_code == 200
    made = await make_link(client, root["id"], subtree=True)
    token = token_of(made)
    async with visitor_client(app) as visitor:
        top = (await read(visitor, token, root["id"])).json()
        assert [c["title"] for c in top["children"]] == ["1. 入室", "2. 機器"]
        assert top["body"] == f"[入室](page:{first['id']}) ボブ 隣"
        assert [p["id"] for p in top["pages"]] == [first["id"]]
        below = await read(visitor, token, deep["id"])
        assert below.status_code == 200, below.text
        assert [c["title"] for c in below.json()["breadcrumbs"]] == ["マニュアル", "2. 機器"]
        assert below.json()["parent_id"] == second["id"]
        for page_id in (bobs["id"], under_bobs["id"], sibling["id"]):
            assert (await read(visitor, token, page_id)).status_code == 404
        # A page moved out of the subtree is no longer shown; moved back it is.
        moved = await client.post(
            f"{API}/wiki/pages/{deep['id']}/move", json={"parent_id": None, "keep_access": True}
        )
        assert moved.status_code == 200, moved.text
        assert (await read(visitor, token, deep["id"])).status_code == 404
        back = await client.post(
            f"{API}/wiki/pages/{deep['id']}/move", json={"parent_id": second["id"]}
        )
        assert back.status_code == 200, back.text
        assert (await read(visitor, token, deep["id"])).status_code == 200
        # Alice loses full access to 2. 機器: it and what is under it leave the link.
        await set_access(
            client,
            second["id"],
            [("workspace", None, "edit"), ("user", str(bob.id), "full")],
            inherit=False,
        )
        assert (await read(visitor, token, second["id"])).status_code == 404
        assert (await read(visitor, token, deep["id"])).status_code == 404
        top = (await read(visitor, token, root["id"])).json()
        assert [c["title"] for c in top["children"]] == ["1. 入室"]
    # Without subpages, only the page.
    plain = token_of(await make_link(client, root["id"]))
    async with visitor_client(app, "198.51.100.9") as visitor:
        assert (await read(visitor, plain, first["id"])).status_code == 404
        only = (await read(visitor, plain, root["id"])).json()
        assert only["children"] == [] and only["body"] == "入室 ボブ 隣"


async def test_a_link_stops_with_expiry_revocation_the_trash_and_access(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    page = await create_page(client, title="案内")
    expiring = await make_link(client, page["id"])
    revoked = await make_link(client, page["id"])
    living = await make_link(client, page["id"])
    async with visitor_client(app) as visitor:
        unknown = await read(visitor, shares.new_token())
        assert unknown.status_code == 404 and code(unknown) == "share_link_not_found"
        assert_public_headers(unknown)
        drive_shaped = await read(visitor, "A" * 43)
        assert drive_shaped.status_code == 404

        await db.execute(
            update(WikiShareLink)
            .where(WikiShareLink.id == uuid.UUID(expiring["link"]["id"]))
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await db.commit()
        gone = await read(visitor, token_of(expiring))
        assert gone.status_code == 410 and code(gone) == "share_link_unavailable"
        assert_public_headers(gone)

        assert (await client.delete(f"{API}/wiki/links/{revoked['link']['id']}")).status_code == 204
        assert (await read(visitor, token_of(revoked))).status_code == 410
        again = await client.delete(f"{API}/wiki/links/{revoked['link']['id']}")
        assert again.status_code == 404

        token = token_of(living)
        assert (await read(visitor, token, page["id"])).status_code == 200
        # The trash stops it; restored it works again.
        assert (await client.delete(f"{API}/wiki/pages/{page['id']}")).status_code == 204
        assert (await read(visitor, token, page["id"])).status_code == 410
        assert (await client.post(f"{API}/wiki/pages/{page['id']}/restore")).status_code == 200
        assert (await read(visitor, token, page["id"])).status_code == 200
        # The creator loses full access: paused; given back: works.
        await set_access(
            client, page["id"], [("workspace", None, "edit"), ("user", str(bob.id), "full")]
        )
        assert (await read(visitor, token, page["id"])).status_code == 410
        as_user(bob)
        listed = (await client.get(f"{API}/wiki/pages/{page['id']}/links")).json()
        assert {link["state"] for link in listed["links"]} == {"paused", "expired"}
        await set_access(
            client,
            page["id"],
            [
                ("workspace", None, "edit"),
                ("user", str(bob.id), "full"),
                ("user", str(alice.id), "full"),
            ],
        )
        assert (await read(visitor, token, page["id"])).status_code == 200
        # The creator deactivated: paused.
        await db.execute(update(User).where(User.id == alice.id).values(deactivated_at=utcnow()))
        await db.commit()
        assert (await read(visitor, token, page["id"])).status_code == 410
        await db.execute(update(User).where(User.id == alice.id).values(deactivated_at=None))
        await db.commit()
        assert (await read(visitor, token, page["id"])).status_code == 200
        # A locked page is still read (a link is read only anyway).
        as_user(alice)
        assert (
            await client.patch(f"{API}/wiki/pages/{page['id']}", json={"locked": True})
        ).status_code == 200
        assert (await read(visitor, token, page["id"])).status_code == 200


async def test_the_password_and_its_unlock_cookie(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="パスワードつき", body="本文")
    made = await make_link(client, page["id"], password="correct horse")
    token = token_of(made)
    other = token_of(await make_link(client, page["id"], password="another one"))
    async with visitor_client(app) as visitor:
        info = (await read(visitor, token)).json()
        assert info["password_required"] is True and info["unlocked"] is False
        assert info["root_id"] is None and info["subtree"] is None
        locked = await read(visitor, token, page["id"])
        assert locked.status_code == 401 and code(locked) == "share_password_required"
        assert "パスワードつき" not in locked.text
        wrong = await visitor.post(f"{API}/shares/{token}/wiki/unlock", json={"password": "nope"})
        assert wrong.status_code == 401 and code(wrong) == "share_password_invalid"
        # A forged cookie does nothing.
        visitor.cookies.set(public.COOKIE, f"{made['link']['id']}.9999999999.{'0' * 64}")
        assert (await read(visitor, token, page["id"])).status_code == 401
        visitor.cookies.clear()
        right = await visitor.post(
            f"{API}/shares/{token}/wiki/unlock", json={"password": "correct horse"}
        )
        assert right.status_code == 204
        cookie = right.headers["set-cookie"]
        assert public.COOKIE in cookie and "HttpOnly" in cookie
        assert f"Path=/api/v1/shares/{token}" in cookie and "samesite=lax" in cookie.lower()
        shown = await read(visitor, token, page["id"])
        assert shown.status_code == 200 and shown.json()["body"] == "本文"
        assert (await read(visitor, token)).json()["root_id"] == page["id"]
        # The cookie of one link opens no other (its path, and its link id).
        value = visitor.cookies.get(public.COOKIE)
        visitor.cookies.set(public.COOKIE, value or "", path=f"/api/v1/shares/{other}")
        assert (await read(visitor, other, page["id"])).status_code == 401
    assert await events_of(db, made["link"]["id"]) == ["password_failed", "open"]


async def test_passwords_and_unknown_tokens_cannot_be_guessed_quickly(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="P")
    made = await make_link(client, page["id"], password="the right one")
    token = token_of(made)
    async with visitor_client(app, "198.51.100.20") as visitor:
        statuses = [
            (
                await visitor.post(
                    f"{API}/shares/{token}/wiki/unlock", json={"password": f"guess {n}"}
                )
            ).status_code
            for n in range(11)
        ]
        assert statuses[:10] == [401] * 10 and statuses[10] == 429
        late = await visitor.post(
            f"{API}/shares/{token}/wiki/unlock", json={"password": "the right one"}
        )
        assert late.status_code == 429  # even the right one, for a while
    kinds = await events_of(db, made["link"]["id"])
    assert kinds.count("password_failed") == 10 and "refused" in kinds

    good = token_of(await make_link(client, page["id"]))
    async with visitor_client(app, "198.51.100.21") as guesser:
        answers = [(await read(guesser, shares.new_token())).status_code for _ in range(21)]
        assert answers[:20] == [404] * 20 and answers[20] == 429
        # Refused before any lookup: a 429 says nothing about a token.
        assert (await read(guesser, good)).status_code == 429
    async with visitor_client(app, "198.51.100.22") as someone_else:
        assert (await read(someone_else, good)).status_code == 200


async def test_every_public_request_is_rate_limited_per_address(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    app.state.limiters["share_ip"] = RateLimiter(5)
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="P")
    token = token_of(await make_link(client, page["id"]))
    async with visitor_client(app, "198.51.100.30") as visitor:
        answers = [(await read(visitor, token, page["id"])).status_code for _ in range(6)]
        assert answers == [200] * 5 + [429]
        assert_public_headers(await read(visitor, token))


# --- the page bar, the list, the events, the administrators ---------------------------------------


async def test_the_page_bar_knows_a_page_is_public(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    root = await create_page(client, title="Root")
    child = await create_page(client, title="Child", parent_id=root["id"])
    other = await create_page(client, title="Other")
    assert (await page_of(client, root["id"]))["public_link"] is False
    plain = await make_link(client, root["id"])
    as_user(bob)  # an editor sees it too: what they write here can be read outside
    seen = await client.get(f"{API}/wiki/pages/{root['id']}")
    assert seen.json()["public_link"] is True
    assert seen.headers["etag"].endswith('-p"')
    assert (await page_of(client, child["id"]))["public_link"] is False
    as_user(alice)
    await make_link(client, root["id"], subtree=True)
    assert (await page_of(client, child["id"]))["public_link"] is True
    assert (await page_of(client, other["id"]))["public_link"] is False
    for link in (await client.get(f"{API}/wiki/pages/{root['id']}/links")).json()["links"]:
        assert (await client.delete(f"{API}/wiki/links/{link['id']}")).status_code == 204
    assert (await page_of(client, root["id"]))["public_link"] is False
    assert (await page_of(client, child["id"]))["public_link"] is False
    assert plain["link"]["id"]


async def test_the_page_bar_follows_the_links_path_rule(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    """REVIEW-v0.1.105-main (P3): a page below a `subtree` link is 「公開」 only when the public
    side shows it — the creator has full access to every page down to it — not when the creator
    has full access to the page alone (parent full, child view, grandchild full: the link stops at
    the child, so the grandchild is not public). The page's own link still counts, paused too."""
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    parent = await create_page(client, title="Parent")
    child = await create_page(client, title="Child", parent_id=parent["id"])
    grandchild = await create_page(client, title="Grandchild", parent_id=child["id"])
    everyone = ("workspace", None, "view")
    await set_access(
        client, parent["id"], [everyone, ("user", str(alice.id), "full")], inherit=False
    )
    await set_access(
        client,
        grandchild["id"],
        [everyone, ("user", str(alice.id), "full"), ("user", str(bob.id), "full")],
        inherit=False,
    )
    await set_access(
        client,
        child["id"],
        [everyone, ("user", str(alice.id), "full"), ("user", str(bob.id), "full")],
        inherit=False,
    )
    as_user(bob)  # Bob leaves Alice only view access to the child
    await set_access(
        client,
        child["id"],
        [everyone, ("user", str(alice.id), "view"), ("user", str(bob.id), "full")],
        inherit=False,
    )
    as_user(alice)
    token = token_of(await make_link(client, parent["id"], subtree=True))

    async def badges() -> list[bool]:
        return [
            bool((await page_of(client, page["id"]))["public_link"])
            for page in (parent, child, grandchild)
        ]

    assert await badges() == [True, False, False]
    async with visitor_client(app) as visitor:
        assert (await read(visitor, token, grandchild["id"])).status_code == 404
    # Full access along the whole path again: the link reaches the grandchild, and the badge says
    # so.
    as_user(bob)
    await set_access(
        client,
        child["id"],
        [everyone, ("user", str(alice.id), "full"), ("user", str(bob.id), "full")],
        inherit=False,
    )
    as_user(alice)
    assert await badges() == [True, True, True]
    async with visitor_client(app) as visitor:
        assert (await read(visitor, token, grandchild["id"])).status_code == 200
    # Cut again; Bob's own link on the grandchild marks it, also while it is paused (Bob no longer
    # has full access to the grandchild: it works again when he does).
    as_user(bob)
    await set_access(
        client,
        child["id"],
        [everyone, ("user", str(alice.id), "view"), ("user", str(bob.id), "full")],
        inherit=False,
    )
    await make_link(client, grandchild["id"])
    as_user(alice)
    assert await badges() == [True, False, True]
    await set_access(
        client, grandchild["id"], [everyone, ("user", str(alice.id), "full")], inherit=False
    )
    assert await badges() == [True, False, True]


async def test_full_access_people_manage_the_links_and_admins_see_all(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    carol = await make_user(db, "carol")
    admin = await make_user(db, "ada", role="admin")
    as_user(alice)
    page = await create_page(client, title="共同研究")
    await set_access(
        client,
        page["id"],
        [
            ("workspace", None, "edit"),
            ("user", str(alice.id), "full"),
            ("user", str(bob.id), "full"),
        ],
    )
    made = await make_link(client, page["id"], note="〇〇大の先生")
    second = await make_link(client, page["id"])
    async with visitor_client(app, "198.51.100.40") as visitor:
        assert (await read(visitor, token_of(made), page["id"])).status_code == 200
    as_user(carol)  # edit: neither the list nor the events, nor revoking
    assert (await client.get(f"{API}/wiki/pages/{page['id']}/links")).status_code == 403
    assert (await client.get(f"{API}/wiki/links/{made['link']['id']}/events")).status_code == 404
    assert (await client.delete(f"{API}/wiki/links/{made['link']['id']}")).status_code == 404
    as_user(bob)  # full: sees and revokes alice's links, the addresses cut
    listed = (await client.get(f"{API}/wiki/pages/{page['id']}/links")).json()["links"]
    assert {link["created_by_name"] for link in listed} == {"Alice"}
    assert all(link["can_revoke"] for link in listed)
    events = (await client.get(f"{API}/wiki/links/{made['link']['id']}/events")).json()
    assert [e["kind"] for e in events["events"]] == ["open"]
    assert events["events"][0]["ip"] == "198.51.x.x"
    assert events["events"][0]["page_title"] == "共同研究"
    assert (await client.delete(f"{API}/wiki/links/{made['link']['id']}")).status_code == 204
    revoked = (
        await db.execute(select(AuditLog).where(AuditLog.action == "wiki.link_revoked"))
    ).scalar_one()
    assert revoked.details is not None and revoked.details["by_creator"] is False
    # Administrators: every link (titles only), their events whole, revoke.
    as_user(bob)
    assert (await client.get(f"{API}/admin/wiki/links")).status_code == 403
    as_user(admin)
    every = (await client.get(f"{API}/admin/wiki/links")).json()["links"]
    assert [link["id"] for link in every] == [second["link"]["id"]]
    assert every[0]["page_title"] == "共同研究" and "body" not in every[0]
    whole = (await client.get(f"{API}/wiki/links/{made['link']['id']}/events")).json()
    assert whole["events"][0]["ip"] == "198.51.100.40"
    gone = await client.delete(f"{API}/admin/wiki/links/{second['link']['id']}")
    assert gone.status_code == 204
    revocations = (
        (await db.execute(select(AuditLog).where(AuditLog.action == "wiki.link_revoked")))
        .scalars()
        .all()
    )
    by_admin = [r for r in revocations if str(r.target_id) == second["link"]["id"]]
    assert len(by_admin) == 1 and by_admin[0].details is not None
    assert by_admin[0].details["by_admin"] is True


async def test_an_anonymised_creator_s_links_end_and_events_are_pruned(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="P")
    made = await make_link(client, page["id"])
    async with visitor_client(app) as visitor:
        assert (await read(visitor, token_of(made), page["id"])).status_code == 200
    from app.modules.wiki import service as wiki

    await wiki.remove_user_grants_in_tx(db, alice.id)
    await db.commit()
    db.expire_all()
    row = await db.get(WikiShareLink, uuid.UUID(made["link"]["id"]))
    assert row is not None and row.revoked_at is not None
    # Events past their days go with the wiki's housekeeping.
    await db.execute(update(WikiShareEvent).values(created_at=utcnow() - timedelta(days=181)))
    await db.commit()
    await wiki.housekeeping(db, now=utcnow(), trash_days=30, share_events_days=180)
    assert await events_of(db, made["link"]["id"]) == []


@pytest.mark.parametrize("method", ["get", "head"])
async def test_files_are_served_in_ranges(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor, method: str
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="P")
    upload = await client.post(
        f"{API}/attachments", files={"file": ("a.txt", b"0123456789", "text/plain")}
    )
    assert upload.status_code == 201, upload.text
    file_id = upload.json()["id"]
    head = await page_of(client, page["id"])
    assert (await save(client, head, f"[資料](attachment:{file_id})")).status_code == 200
    token = token_of(await make_link(client, page["id"]))
    async with visitor_client(app) as visitor:
        out = (await read(visitor, token, page["id"])).json()
        url = out["files"][0]["url"]
        answer = await getattr(visitor, method)(url, headers={"Range": "bytes=2-5"})
        assert answer.status_code == 206
        assert answer.headers["content-range"] == "bytes 2-5/10"
        # Anything but a picture, a video or a sound is an attachment, never drawn in a page.
        assert answer.headers["content-disposition"].startswith("attachment")
        if method == "get":
            assert answer.content == b"2345"
