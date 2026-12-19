"""外部サイトの門番 (site gate, M255, docs/SITE_GATE.md): the settings and the key (never stored,
shown once), the sites and who may open them, the tickets, the share links (M256), the gate's
configuration, and the feed fetcher's header."""

import time
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.modules.audit.models import AuditLog
from app.modules.link_previews.fetcher import build_feed_fetcher
from app.modules.sites import gate
from app.modules.sites.models import SiteGateSettings, SiteLink
from app.modules.users.models import User
from tests.helpers import make_user

BASE = "https://sites.example.org"


async def _setup(client: AsyncClient, **extra: Any) -> str:
    """Address, key, on; the key."""
    response = await client.patch("/api/v1/admin/site-gate", json={"base_url": BASE + "/"})
    assert response.status_code == 200, response.text
    key = await client.post("/api/v1/admin/site-gate/key")
    assert key.status_code == 200, key.text
    response = await client.patch("/api/v1/admin/site-gate", json={"enabled": True, **extra})
    assert response.status_code == 200, response.text
    secret: str = key.json()["secret"]
    return secret


async def test_the_administrator_sets_up_the_gate_and_sees_the_key_once(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    as_user(alice)
    assert (await client.get("/api/v1/admin/site-gate")).status_code == 403
    assert (await client.post("/api/v1/admin/site-gate/key")).status_code == 403
    assert (await client.get("/api/v1/admin/sites")).status_code == 403

    as_user(root)
    first = (await client.get("/api/v1/admin/site-gate")).json()
    assert first == {
        "enabled": False,
        "base_url": None,
        "has_key": False,
        "key_created_at": None,
        "allow_guests": True,
        "session_hours": 24,
    }
    off = await client.patch("/api/v1/admin/site-gate", json={"enabled": True})
    assert off.status_code == 409 and off.json()["error"]["code"] == "site_gate_not_ready"
    for bad in ("http://sites.example.org", "https://u:p@sites.example.org", f"{BASE}/?q=1", "x"):
        response = await client.patch("/api/v1/admin/site-gate", json={"base_url": bad})
        assert response.status_code == 422, bad
    response = await client.patch(
        "/api/v1/admin/site-gate", json={"base_url": " https://Sites.Example.org/ "}
    )
    assert response.json()["base_url"] == BASE
    no_key = await client.patch("/api/v1/admin/site-gate", json={"enabled": True})
    assert no_key.status_code == 409

    key = (await client.post("/api/v1/admin/site-gate/key")).json()
    assert len(key["secret"]) == 43
    row = (await db.execute(select(SiteGateSettings))).scalar_one()
    assert row.key_id and key["secret"] not in row.key_id
    assert gate.secret_for(app.state.settings.secret_key, row.key_id) == key["secret"]
    on = (
        await client.patch("/api/v1/admin/site-gate", json={"enabled": True, "session_hours": 48})
    ).json()
    assert on["enabled"] and on["has_key"] and on["session_hours"] == 48
    assert "secret" not in on
    assert (
        await client.patch("/api/v1/admin/site-gate", json={"session_hours": 0})
    ).status_code == 422
    # Up to 14 days, no longer.
    longest = (await client.patch("/api/v1/admin/site-gate", json={"session_hours": 336})).json()
    assert longest["session_hours"] == 336
    assert (
        await client.patch("/api/v1/admin/site-gate", json={"session_hours": 337})
    ).status_code == 422

    # A new key replaces the old one; clearing the address turns the gate off.
    again = (await client.post("/api/v1/admin/site-gate/key")).json()
    assert again["secret"] != key["secret"]
    cleared = (await client.patch("/api/v1/admin/site-gate", json={"base_url": ""})).json()
    assert cleared["base_url"] is None and cleared["enabled"] is False

    logs = (await db.execute(select(AuditLog).where(AuditLog.target_type == "site_gate"))).scalars()
    text = repr([(log.action, log.details) for log in logs])
    assert "site_gate.key_created" in text and "site_gate.settings_updated" in text
    assert key["secret"] not in text and again["secret"] not in text


async def test_the_owner_opens_and_closes_their_site_and_nobody_else_can(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    bot = await make_user(db, "helper", role="bot")
    as_user(root)
    await _setup(client)
    created = await client.post(
        "/api/v1/admin/sites", json={"folder": "alice", "owner_id": str(alice.id)}
    )
    assert created.status_code == 201, created.text
    site = created.json()
    assert site["public"] is False and site["url"] == f"{BASE}/alice/"
    taken = await client.post(
        "/api/v1/admin/sites", json={"folder": "ALICE", "owner_id": str(bob.id)}
    )
    assert taken.status_code == 409 and taken.json()["error"]["code"] == "site_folder_taken"
    to_bot = await client.post(
        "/api/v1/admin/sites", json={"folder": "helper", "owner_id": str(bot.id)}
    )
    assert to_bot.status_code == 404
    for bad in ("__taylis", ".hidden", "a/b", "", "a" * 65, "日本語"):
        response = await client.post(
            "/api/v1/admin/sites", json={"folder": bad, "owner_id": str(bob.id)}
        )
        assert response.status_code == 422, bad
    # "_" is a letter here, not a pattern: "b_b" and "bxb" are two folders.
    assert (
        await client.post("/api/v1/admin/sites", json={"folder": "b_b", "owner_id": str(bob.id)})
    ).status_code == 201
    assert (
        await client.post("/api/v1/admin/sites", json={"folder": "bxb", "owner_id": str(bob.id)})
    ).status_code == 201

    as_user(alice)
    mine = (await client.get("/api/v1/sites/mine")).json()
    assert mine["enabled"] is True and [s["folder"] for s in mine["sites"]] == ["alice"]
    opened = await client.patch(f"/api/v1/sites/{site['id']}", json={"public": True})
    assert opened.status_code == 200 and opened.json()["public"] is True
    moved = await client.patch(f"/api/v1/sites/{site['id']}", json={"folder": "alice2"})
    assert (
        moved.status_code == 403 and moved.json()["error"]["code"] == "site_owner_only_visibility"
    )

    as_user(bob)
    assert (await client.get("/api/v1/sites/mine")).json()["sites"][0]["folder"] == "b_b"
    other = await client.patch(f"/api/v1/sites/{site['id']}", json={"public": False})
    assert other.status_code == 404 and other.json()["error"]["code"] == "site_not_found"

    as_user(root)
    changed = await client.patch(
        f"/api/v1/sites/{site['id']}",
        json={"folder": "alice-2026", "owner_id": str(bob.id), "public": False},
    )
    assert changed.json()["folder"] == "alice-2026" and changed.json()["owner_id"] == str(bob.id)
    clash = await client.patch(f"/api/v1/sites/{site['id']}", json={"folder": "BXB"})
    assert clash.status_code == 409
    listed = [s["folder"] for s in (await client.get("/api/v1/admin/sites")).json()]
    assert listed == ["alice-2026", "b_b", "bxb"]
    assert (await client.delete(f"/api/v1/admin/sites/{site['id']}")).status_code == 204
    assert (await client.delete(f"/api/v1/admin/sites/{site['id']}")).status_code == 404
    actions = {log.action for log in (await db.execute(select(AuditLog))).scalars()}
    assert {"site.created", "site.updated", "site.deleted"} <= actions


async def test_a_signed_in_person_gets_a_ticket_back_to_the_gate(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    guest = await make_user(db, "visitor", role="guest")
    nonce = "n0nce-0123456789abcdef"
    page = f"{BASE}/alice/posts/week-1/?x=1"
    as_user(alice)
    off = await client.post("/api/v1/site-gate/tickets", json={"return_url": page, "nonce": nonce})
    assert off.status_code == 409 and off.json()["error"]["code"] == "site_gate_off"

    as_user(root)
    secret = await _setup(client)
    as_user(alice)
    before = time.time()
    response = await client.post(
        "/api/v1/site-gate/tickets", json={"return_url": page, "nonce": nonce}
    )
    assert response.status_code == 200, response.text
    redirect = response.json()["redirect_url"]
    prefix = f"{BASE}/__taylis/callback?ticket="
    assert redirect.startswith(prefix)
    token = redirect.removeprefix(prefix)
    payload = gate.verify(secret, "ticket", token)
    assert payload is not None
    assert payload["v"] == 1 and payload["u"] == str(alice.id)
    assert payload["n"] == nonce and payload["r"] == page and payload["s"] == 24 * 3600
    assert before + 59 <= payload["exp"] <= time.time() + 61
    # Signed for the ticket only: neither a cookie nor another key takes it.
    assert gate.verify(secret, "cookie", token) is None
    assert gate.verify(secret[::-1], "ticket", token) is None
    assert gate.verify(secret, "ticket", token[:-2] + "AA") is None

    for bad in (
        "https://sites.example.org.evil.com/alice/",
        "https://evil.com/?https://sites.example.org/",
        "http://sites.example.org/alice/",
        "https://u@sites.example.org/alice/",
        "https://sites.example.org:8443/alice/",
        "https://sites.example.org\\@evil.com/",
        "https://sites.example.org/al ice/",
        "javascript:alert(1)",
    ):
        response = await client.post(
            "/api/v1/site-gate/tickets", json={"return_url": bad, "nonce": nonce}
        )
        assert response.status_code == 400, bad
        assert response.json()["error"]["code"] == "site_gate_return_invalid"
    short = await client.post(
        "/api/v1/site-gate/tickets", json={"return_url": page, "nonce": "short"}
    )
    assert short.status_code == 422

    as_user(guest)
    assert (
        await client.post("/api/v1/site-gate/tickets", json={"return_url": page, "nonce": nonce})
    ).status_code == 200
    as_user(root)
    await client.patch("/api/v1/admin/site-gate", json={"allow_guests": False})
    as_user(guest)
    refused = await client.post(
        "/api/v1/site-gate/tickets", json={"return_url": page, "nonce": nonce}
    )
    assert (
        refused.status_code == 403
        and refused.json()["error"]["code"] == "site_gate_guests_not_allowed"
    )


async def test_a_gate_below_a_path_takes_only_addresses_below_it() -> None:
    base = gate.normalize_base_url("https://example.org/people/")
    assert base == "https://example.org/people"
    assert gate.is_under(base, "https://example.org/people")
    assert gate.is_under(base, "https://example.org/people/alice/")
    assert not gate.is_under(base, "https://example.org/peoplex/alice/")
    assert not gate.is_under(base, "https://example.org/")
    assert gate.is_under("https://example.org", "https://EXAMPLE.org/alice/")
    assert gate.is_under("http://localhost:8080", "http://localhost:8080/a/")
    assert not gate.is_under("http://localhost:8080", "http://localhost:8081/a/")
    with pytest.raises(ValueError):
        gate.normalize_base_url("http://example.org")


async def test_the_gate_fetches_its_configuration_with_its_key(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    assert (await client.get("/api/v1/site-gate/config")).status_code == 401
    assert (
        await client.get("/api/v1/site-gate/config", headers={"Authorization": "Bearer nothing"})
    ).status_code == 401

    as_user(root)
    secret = await _setup(client)
    for folder, owner, public in (
        ("bob", bob, True),
        ("alice", alice, True),
        ("carol", bob, False),
    ):
        await client.post(
            "/api/v1/admin/sites",
            json={"folder": folder, "owner_id": str(owner.id), "public": public},
        )
    headers = {"Authorization": f"Bearer {secret}"}
    config = await client.get("/api/v1/site-gate/config", headers=headers)
    assert config.status_code == 200
    assert config.json() == {
        "enabled": True,
        "public_folders": ["alice", "bob"],
        "session_hours": 24,
        "links": {},
    }
    wrong = await client.get(
        "/api/v1/site-gate/config", headers={"Authorization": f"Bearer {secret[:-1]}x"}
    )
    assert wrong.status_code == 401

    # Off: the gate still learns which sites are open (they stay open).
    await client.patch("/api/v1/admin/site-gate", json={"enabled": False})
    assert (await client.get("/api/v1/site-gate/config", headers=headers)).json()[
        "enabled"
    ] is False
    # A new key: the old one no longer works.
    await client.post("/api/v1/admin/site-gate/key")
    assert (await client.get("/api/v1/site-gate/config", headers=headers)).status_code == 401


async def test_the_owner_makes_share_links_and_stops_them(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(root)
    site = (
        await client.post(
            "/api/v1/admin/sites", json={"folder": "alice", "owner_id": str(alice.id)}
        )
    ).json()
    links = f"/api/v1/sites/{site['id']}/links"

    # Before the gate has an address and a key the link cannot be written out yet.
    as_user(alice)
    early = await client.post(links, json={"label": "early"})
    assert early.status_code == 201 and early.json()["url"] is None
    as_user(root)
    secret = await _setup(client)

    as_user(alice)
    before = utcnow()
    made = await client.post(links, json={"label": "  山田   先生 ", "expires_in_days": 30})
    assert made.status_code == 201, made.text
    link = made.json()
    assert link["label"] == "山田 先生" and link["site_id"] == site["id"]
    expires = link["expires_at"]
    assert expires is not None
    link_id = uuid.UUID(link["id"])
    assert link["url"] == f"{BASE}/alice/?taylis_link={gate.link_token(secret, 'alice', link_id)}"
    token = link["url"].split("taylis_link=", 1)[1]
    assert token.startswith(f"{link_id.hex}.") and len(token) == 32 + 1 + 43
    forever = (await client.post(links, json={"label": "共同研究"})).json()
    assert forever["expires_at"] is None
    listed = (await client.get(links)).json()
    assert [row["label"] for row in listed] == ["共同研究", "山田 先生", "early"]
    assert listed[2]["url"] is not None  # written out now that there is a key
    row = await db.get(SiteLink, link_id)
    assert row is not None and row.expires_at is not None
    assert timedelta(days=30) - timedelta(seconds=5) <= row.expires_at - before
    assert row.expires_at - before <= timedelta(days=30, seconds=5)

    for bad in ({"label": ""}, {"label": "   "}, {"label": "x" * 61}, {}):
        assert (await client.post(links, json=bad)).status_code == 422, bad
    for days in (0, 367, -1):
        response = await client.post(links, json={"label": "a", "expires_in_days": days})
        assert response.status_code == 422, days

    # Someone else's site: as if it were not there.
    as_user(bob)
    for response in (
        await client.get(links),
        await client.post(links, json={"label": "mine now"}),
        await client.delete(f"{links}/{link_id}"),
    ):
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "site_not_found"

    # An administrator sees and stops them too; a new folder or a new key makes new links.
    as_user(root)
    assert len((await client.get(links)).json()) == 3
    await client.patch(f"/api/v1/sites/{site['id']}", json={"folder": "alice-lab"})
    moved = next(r for r in (await client.get(links)).json() if r["id"] == link["id"])
    assert moved["url"].startswith(f"{BASE}/alice-lab/?taylis_link={link_id.hex}.")
    assert moved["url"] != link["url"].replace("/alice/", "/alice-lab/")
    new_secret = (await client.post("/api/v1/admin/site-gate/key")).json()["secret"]
    rekeyed = next(r for r in (await client.get(links)).json() if r["id"] == link["id"])
    assert rekeyed["url"].endswith(gate.link_token(new_secret, "alice-lab", link_id))

    as_user(alice)
    assert (await client.delete(f"{links}/{link_id}")).status_code == 204
    gone = await client.delete(f"{links}/{link_id}")
    assert gone.status_code == 404 and gone.json()["error"]["code"] == "site_link_not_found"
    assert [row["label"] for row in (await client.get(links)).json()] == ["共同研究", "early"]
    logs = (await db.execute(select(AuditLog).where(AuditLog.action.like("site.link_%")))).scalars()
    actions = sorted(log.action for log in logs)
    assert actions == ["site.link_created"] * 3 + ["site.link_deleted"]
    assert secret not in repr([log.details for log in logs])


async def test_a_site_has_at_most_fifty_share_links(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    as_user(root)
    site = (
        await client.post(
            "/api/v1/admin/sites", json={"folder": "alice", "owner_id": str(alice.id)}
        )
    ).json()
    for n in range(49):
        db.add(SiteLink(site_id=uuid.UUID(site["id"]), label=f"link {n}"))
    await db.commit()
    as_user(alice)
    links = f"/api/v1/sites/{site['id']}/links"
    assert (await client.post(links, json={"label": "fiftieth"})).status_code == 201
    full = await client.post(links, json={"label": "one more"})
    assert full.status_code == 409 and full.json()["error"]["code"] == "site_link_limit"


async def test_the_gate_learns_each_folders_working_links(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(root)
    secret = await _setup(client)
    headers = {"Authorization": f"Bearer {secret}"}
    sites = {}
    for folder, owner in (("alice", alice), ("bob", bob)):
        created = await client.post(
            "/api/v1/admin/sites", json={"folder": folder, "owner_id": str(owner.id)}
        )
        sites[folder] = created.json()["id"]
    as_user(alice)
    week = (
        await client.post(
            f"/api/v1/sites/{sites['alice']}/links", json={"label": "a", "expires_in_days": 7}
        )
    ).json()
    always = (
        await client.post(f"/api/v1/sites/{sites['alice']}/links", json={"label": "b"})
    ).json()
    old = SiteLink(
        site_id=uuid.UUID(sites["bob"]), label="old", expires_at=utcnow() - timedelta(minutes=1)
    )
    db.add(old)
    await db.commit()

    config = (await client.get("/api/v1/site-gate/config", headers=headers)).json()
    alice_links = config["links"]["alice"]
    assert set(alice_links) == {uuid.UUID(week["id"]).hex, uuid.UUID(always["id"]).hex}
    assert alice_links[uuid.UUID(always["id"]).hex] is None
    expiry = alice_links[uuid.UUID(week["id"]).hex]
    assert isinstance(expiry, int) and abs(expiry - (time.time() + 7 * 86400)) < 10
    assert "bob" not in config["links"]  # its only link has expired

    # Off: nobody new gets in, links included.
    as_user(root)
    await client.patch("/api/v1/admin/site-gate", json={"enabled": False})
    assert (await client.get("/api/v1/site-gate/config", headers=headers)).json()["links"] == {}


async def test_feeds_on_the_gate_are_fetched_with_its_header_and_nowhere_else(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    clock = [0.0]
    signer = gate.FeedSigner(
        app.state.db.session_factory, app.state.settings.secret_key, clock=lambda: clock[0]
    )
    assert await signer(f"{BASE}/alice/index.xml") == {}  # no gate yet

    as_user(root)
    secret = await _setup(client)
    assert await signer(f"{BASE}/alice/index.xml") == {}  # read a minute ago
    clock[0] = 61.0
    headers = await signer(f"{BASE}/alice/index.xml")
    stamp, _, sig = headers[gate.FEED_HEADER].partition(".")
    assert abs(int(stamp) - time.time()) < 5
    assert headers[gate.FEED_HEADER] == gate.feed_header(secret, "sites.example.org", int(stamp))
    assert sig
    assert await signer("https://elsewhere.example.org/index.xml") == {}
    assert await signer("http://sites.example.org/alice/index.xml") == {}

    await client.patch("/api/v1/admin/site-gate", json={"enabled": False})
    signer.forget()
    assert await signer(f"{BASE}/alice/index.xml") == {}


async def test_the_feed_fetcher_asks_for_headers_per_hop() -> None:
    """A redirect away from the gate's host does not carry its header."""
    seen: list[tuple[str, str | None]] = []
    gate_host = "93.184.216.34"  # public literals: no DNS in tests

    async def hop_headers(url: str) -> dict[str, str]:
        return {gate.FEED_HEADER: "1.sig"} if httpx.URL(url).host == gate_host else {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.headers.get(gate.FEED_HEADER)))
        if request.url.path == "/alice/index.xml":
            return httpx.Response(302, headers={"location": "http://93.184.216.35/feed"})
        if request.url.path == "/feed":
            return httpx.Response(302, headers={"location": f"http://{gate_host}/bob/index.xml"})
        return httpx.Response(200, content=b"<rss/>")

    fetch = build_feed_fetcher(
        timeout_seconds=5,
        max_bytes=1000,
        user_agent="test-agent",
        transport=httpx.MockTransport(handler),
        hop_headers=hop_headers,
    )
    response = await fetch(f"http://{gate_host}/alice/index.xml", None, None)
    assert response.status == 200
    assert seen == [(gate_host, "1.sig"), ("93.184.216.35", None), (gate_host, "1.sig")]
