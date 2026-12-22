"""The open push relay (docs/PUSH_RELAY.md §4): handles, limits, sign-outs; the asking server."""

import asyncio
import json
import secrets
import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.auth.models import Device, UserSession
from app.modules.notifications.models import PushDelivery, PushRelayRevocation
from app.modules.notifications.providers import (
    APNsPushProvider,
    FakePushProvider,
    FCMPushProvider,
    PushResult,
    build_providers,
)
from app.modules.notifications.relay_handles import (
    RelayKeys,
    b64,
    public_key,
    sign,
    signing_key,
    verify,
)
from app.modules.notifications.relay_public import Breaker, PublicRelay, purge_revocations
from app.modules.notifications.relay_public_client import PublicRelayPushProvider, server_key
from app.modules.notifications.sender import PushSender
from tests.helpers import make_user
from tests.test_auth_api import PASSWORD, bearer, login

API = "/api/v1"
BASE = f"{API}/push-relay/public"
APNS_TOKEN = "ab" * 32
FCM_TOKEN = "fcm-token_1:" + "A" * 60
REF = "r" * 22
MERGE = 10.0


@pytest.fixture
def relay(app: FastAPI, test_settings: Settings, tmp_path: Path) -> dict[str, FakePushProvider]:
    """`app` serves the open relay with fake providers."""
    (tmp_path / "public_handle_keys").write_text(b64(b"1" * 32) + "\n")
    (tmp_path / "public_tag_key").write_text(b64(b"t" * 32))
    return serve(app, test_settings, tmp_path)


def serve(
    app: FastAPI, settings: Settings, folder: Path, **extra: Any
) -> dict[str, FakePushProvider]:
    app.state.settings = settings.model_copy(
        update={
            "push_relay_public_serve": "on",
            "push_relay_secrets_dir": str(folder),
            **extra,
        }
    )
    app.state.push_relay_public = PublicRelay(app.state.settings)
    fakes = {"apns": FakePushProvider("apns"), "fcm": FakePushProvider("fcm")}
    app.state.push_providers = fakes
    return fakes


def asker(
    app: FastAPI, settings: Settings, provider: str = "apns", secret: str = "lab-b" * 8
) -> PublicRelayPushProvider:
    asking = settings.model_copy(
        update={
            "secret_key": secret,
            "push_relay_public": True,
            "push_relay_public_url": "http://relay.test",
        }
    )
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app))
    return PublicRelayPushProvider(provider, settings=asking, client=client)


def key_of(provider: PublicRelayPushProvider) -> str:
    return public_key(provider.key)


async def handle_for(
    client: AsyncClient, key: str, provider: str = "apns", token: str | None = None, **extra: Any
) -> dict[str, Any]:
    body = {
        "server_key": key,
        "provider": provider,
        "token": token or (APNS_TOKEN if provider == "apns" else FCM_TOKEN),
        "environment": "production" if provider == "apns" else None,
        "ref": REF,
        "lang": "ja",
        **extra,
    }
    response = await client.post(f"{BASE}/handles", json=body)
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


def holding(handle: str, provider: str = "apns") -> Device:
    return Device(id=uuid.uuid4(), platform="ios", push_provider=provider, push_token=handle)


PAYLOAD = {
    "kind": "message",
    "title": "#研究ミーティング",
    "body": "こんにちは",
    "badge": 3,
    "channel_id": "0199",
    "sender_name": "山田",
    "workspace_id": "w",
}


async def test_a_push_goes_out_with_the_relays_text_and_nothing_of_the_servers(
    app: FastAPI,
    client: AsyncClient,
    test_settings: Settings,
    relay: dict[str, FakePushProvider],
    caplog: Any,
) -> None:
    lab = asker(app, test_settings)
    made = await handle_for(client, key_of(lab))
    assert APNS_TOKEN not in made["handle"] and made["handle"].startswith("trh1.")
    with caplog.at_level("DEBUG"):
        assert await lab.send(holding(made["handle"]), PAYLOAD) == PushResult("sent")
        assert await lab.send(holding(made["handle"]), {"kind": "task", "badge": 0}) == PushResult(
            "sent"
        )
    device, payload = relay["apns"].sent[0]
    assert (device.push_token, device.push_environment) == (APNS_TOKEN, "production")
    assert payload["body"] == "新しいメッセージがあります" and payload["title"] == "Taylis"
    assert (payload["badge"], payload["ref"], payload["collapse_key"]) == (3, REF, REF)
    assert relay["apns"].sent[1][1]["body"] == "新しいお知らせがあります"
    assert set(payload) == {
        "kind",
        "relay_kind",
        "ref",
        "title",
        "body",
        "badge",
        "collapse_key",
        "sent_at",
        "expires_at",
    }
    # What the asking server sends: the handle, the kind, the badge.
    assert set(json.loads(lab.body(holding(made["handle"]), PAYLOAD))) == {
        "handle",
        "kind",
        "badge",
    }
    logged = " ".join(str(vars(r)) for r in caplog.records if r.name.startswith("app."))
    for secret in (APNS_TOKEN, made["handle"], made["tag"], key_of(lab), "研究ミーティング"):
        assert secret not in logged


async def test_the_phone_language_and_android(
    app: FastAPI, client: AsyncClient, test_settings: Settings, relay: dict[str, FakePushProvider]
) -> None:
    lab = asker(app, test_settings, "fcm")
    made = await handle_for(client, key_of(lab), "fcm", lang="en")
    assert (await lab.send(holding(made["handle"], "fcm"), PAYLOAD)).outcome == "sent"
    device, payload = relay["fcm"].sent[0]
    assert device.push_token == FCM_TOKEN and payload["body"] == "You have new messages"
    data = FCMPushProvider(project_id="p", client_email="e", private_key="k").build_message(
        device, payload
    )["message"]["data"]
    assert data["ref"] == REF and data["relay_kind"] == "message" and data["kind"] == "relay"
    apns = APNsPushProvider(key="", key_id="", team_id="", bundle_id="b")
    apns._token, apns._token_issued_at = "jwt", time.time()
    _, headers, body = apns.build_request(device, payload)
    assert headers["apns-collapse-id"] == REF and body["ref"] == REF
    assert body["aps"]["mutable-content"] == 1 and body["workspace_id"] is None


async def test_another_server_cannot_use_a_handle(
    app: FastAPI, client: AsyncClient, test_settings: Settings, relay: dict[str, FakePushProvider]
) -> None:
    lab = asker(app, test_settings)
    made = await handle_for(client, key_of(lab))
    thief = asker(app, test_settings, secret="someone-else" * 4)
    assert (await thief.send(holding(made["handle"]), PAYLOAD)) == PushResult("retry", "relay 401")
    # An old signature, a changed body, none at all.
    body = lab.body(holding(made["handle"]), PAYLOAD)
    old = int(time.time()) - 400
    now = int(time.time())
    for headers in (
        {"X-Taylis-Timestamp": str(old), "X-Taylis-Signature": sign(lab.key, old, body)},
        {"X-Taylis-Timestamp": str(now), "X-Taylis-Signature": sign(lab.key, now, body + b" ")},
        {},
    ):
        response = await client.post(f"{BASE}/send", content=body, headers=headers)
        assert response.status_code == 401
    assert relay["apns"].sent == []


async def test_a_handle_that_is_unknown_or_expired_is_dropped(
    app: FastAPI,
    client: AsyncClient,
    test_settings: Settings,
    relay: dict[str, FakePushProvider],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lab = asker(app, test_settings)
    unknown = await lab.send(holding("trh1.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"), PAYLOAD)
    assert unknown == PushResult("invalid_token", "relay_handle_unknown")
    made = await handle_for(client, key_of(lab))
    # A new key seals; the old one still opens.
    (tmp_path / "public_handle_keys").write_text(b64(b"2" * 32) + "\n" + b64(b"1" * 32))
    assert (await lab.send(holding(made["handle"]), PAYLOAD)).outcome == "sent"
    later = utcnow() + timedelta(days=91)
    monkeypatch.setattr("app.modules.notifications.relay_public.utcnow", lambda: later)
    expired = await lab.send(holding(made["handle"]), PAYLOAD)
    assert expired == PushResult("invalid_token", "relay_handle_expired")
    # A relay without its keys is our mistake: no server drops a device over it.
    (tmp_path / "public_tag_key").unlink()
    assert (await lab.send(holding(made["handle"]), PAYLOAD)).detail == "relay 503"


async def test_signing_out_ends_the_handles_until_the_next_sign_in(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    test_settings: Settings,
    relay: dict[str, FakePushProvider],
) -> None:
    lab = asker(app, test_settings)
    other = asker(app, test_settings, secret="another-lab" * 4)
    first = await handle_for(client, key_of(lab))
    second = await handle_for(client, key_of(lab))
    elsewhere = await handle_for(client, key_of(other))
    await asyncio.sleep(0.002)  # handles are told apart by the millisecond
    assert first["handle"] != second["handle"] and first["tag"] == second["tag"]
    assert elsewhere["tag"] != first["tag"]
    newer = await handle_for(client, key_of(lab))
    # The relay takes it even while it is paused or over.
    for mode in ("paused", "ended", "on"):
        app.state.settings = app.state.settings.model_copy(update={"push_relay_public_serve": mode})
        response = await client.post(f"{BASE}/revoke", json={"handle": second["handle"]})
        assert response.status_code == 200
    for made in (first, second):
        assert await lab.send(holding(made["handle"]), PAYLOAD) == PushResult(
            "invalid_token", "relay_handle_revoked"
        )
    assert (await other.send(holding(elsewhere["handle"]), PAYLOAD)).outcome == "sent"
    # Signed in again before the sign-out arrived: the newer handle stays.
    assert (await lab.send(holding(newer["handle"]), PAYLOAD)).outcome == "sent"
    row = (await db.execute(select(PushRelayRevocation))).scalar_one()
    assert first["tag"].encode() not in row.tag_hash and len(row.tag_hash) == 32
    assert await purge_revocations(db, utcnow() + timedelta(days=90)) == 0
    assert await purge_revocations(db, utcnow() + timedelta(days=92)) == 1


async def test_bad_requests_are_refused(
    app: FastAPI, client: AsyncClient, test_settings: Settings, relay: dict[str, FakePushProvider]
) -> None:
    key = key_of(asker(app, test_settings))
    good = {
        "server_key": key,
        "provider": "apns",
        "token": APNS_TOKEN,
        "environment": "production",
        "ref": REF,
        "lang": "ja",
    }
    for change in (
        {"server_key": "short"},
        {"token": "../../3/device/" + "a" * 20},
        {"token": "xyz" * 20},
        {"environment": None},
        {"ref": "a b"},
        {"lang": "fr"},
        {"title": "hello"},
    ):
        response = await client.post(f"{BASE}/handles", json=good | change)
        assert response.status_code == 422, change
    handle = (await handle_for(client, key))["handle"]
    for body in (
        {"handle": handle, "kind": "message", "badge": 1, "title": "buy now"},
        {"handle": handle, "kind": "promo", "badge": 1},
        {"handle": handle, "kind": "message", "badge": -1},
    ):
        assert (await client.post(f"{BASE}/send", json=body)).status_code == 422
    huge = await client.post(f"{BASE}/send", content=b"x" * 9000)
    assert huge.status_code == 413


async def test_off_paused_ended_and_blocked(
    app: FastAPI,
    client: AsyncClient,
    test_settings: Settings,
    relay: dict[str, FakePushProvider],
    tmp_path: Path,
) -> None:
    lab = asker(app, test_settings)
    device = holding((await handle_for(client, key_of(lab)))["handle"])
    (tmp_path / "public_blocked").write_text(f"# spam\n{key_of(lab)}\n")
    assert (await lab.send(device, PAYLOAD)).detail == "relay 403"
    (tmp_path / "public_blocked").write_text("127.0.0.0/8 # a range\n")
    assert (await lab.send(device, PAYLOAD)).detail == "relay 403"
    (tmp_path / "public_blocked").write_text("not an entry\n10.0.0.0/8\n")
    assert (await lab.send(device, PAYLOAD)).outcome == "sent"
    serve(app, test_settings, tmp_path, push_relay_public_serve="off")
    for path in ("handles", "send", "revoke"):
        assert (await client.post(f"{BASE}/{path}", json={})).status_code == 404
    serve(app, test_settings, tmp_path, push_relay_public_serve="paused")
    paused = await lab.send(device, PAYLOAD)
    assert paused.outcome == "retry" and paused.retry_after
    fakes = serve(app, test_settings, tmp_path, push_relay_public_serve="ended")
    assert await lab.send(device, PAYLOAD) == PushResult("failed", "relay_ended")
    # It does not ask again for a day.
    app.state.settings = app.state.settings.model_copy(update={"push_relay_public_serve": "on"})
    assert await lab.send(device, PAYLOAD) == PushResult("failed", "relay_ended")
    assert fakes["apns"].sent == []


async def test_every_limit_and_the_labs_own_pushes(
    app: FastAPI, client: AsyncClient, test_settings: Settings, relay: Any, tmp_path: Path
) -> None:
    lab = asker(app, test_settings)
    key = key_of(lab)
    tokens = [f"{n:064x}" for n in range(3)]

    async def outcomes(limit: str, *order: int) -> list[str]:
        serve(app, test_settings, tmp_path, **{f"push_relay_public_{limit}": 1})
        made = [(await handle_for(client, key, token=t))["handle"] for t in tokens]
        return [(await lab.send(holding(made[i]), PAYLOAD)).detail or "sent" for i in order]

    assert await outcomes("device_per_minute", 0, 0, 1) == ["sent", "relay 429", "sent"]
    assert await outcomes("device_per_day", 0, 0, 1) == ["sent", "relay 429", "sent"]
    for limit in (
        "server_per_minute",
        "server_per_day",
        "total_per_minute",
        "total_per_day",
        "ip_per_minute",
    ):
        assert await outcomes(limit, 0, 1) == ["sent", "relay 429"], limit
    fakes = serve(app, test_settings, tmp_path, push_relay_public_handles_per_ip_per_hour=1)
    await handle_for(client, key)
    refused = await client.post(f"{BASE}/handles", json={})
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) > 60
    # The server's own pushes never pass these limits.
    app.state.push_relay_public.take = lambda *_: 60
    assert (await fakes["apns"].send(holding("own"), PAYLOAD)).outcome == "sent"


async def test_a_push_one_limit_refuses_costs_nothing(
    test_settings: Settings,
) -> None:
    limits = PublicRelay(
        test_settings.model_copy(
            update={"push_relay_public_device_per_minute": 1, "push_relay_public_total_per_day": 2}
        )
    )
    assert limits.take("a", "s") is None
    for _ in range(5):
        assert limits.take("a", "s")
    assert limits.take("b", "s") is None
    assert limits.take("c", "s")


async def test_the_relay_pauses_itself_when_apple_or_google_keeps_failing(
    app: FastAPI, client: AsyncClient, test_settings: Settings, relay: dict[str, FakePushProvider]
) -> None:
    app.state.push_relay_public.breaker = Breaker(failures=2)
    lab = asker(app, test_settings)
    device = holding((await handle_for(client, key_of(lab)))["handle"])
    # One phone's own limit says nothing about us.
    relay["apns"].outcomes = [PushResult("retry", "TooManyRequests")] * 3
    for _ in range(3):
        assert (await lab.send(device, PAYLOAD)).detail == "TooManyRequests"
    relay["apns"].outcomes = [PushResult("retry", "500"), RuntimeError("x")]
    assert (await lab.send(device, PAYLOAD)).detail == "500"
    assert (await lab.send(device, PAYLOAD)).detail == "relay: provider error"
    assert (await lab.send(device, PAYLOAD)).detail == "relay 503"
    breaker = Breaker(failures=1, pause_seconds=10)
    breaker.record(False, now=0.0)
    assert breaker.wait(now=4.0) == 6.0 and breaker.wait(now=10.0) is None


def test_keys_and_signatures(tmp_path: Path) -> None:
    key = signing_key("s" * 40)
    assert public_key(key) == public_key(signing_key("s" * 40)) != public_key(signing_key("x" * 40))
    signature = sign(key, 5, b"body")
    assert verify(public_key(key), 5, b"body", signature)
    assert not verify(public_key(key), 6, b"body", signature)
    assert not verify("bad", 5, b"body", signature)
    assert not verify(public_key(key), 5, b"body", "ed25519=??")
    assert RelayKeys.load(str(tmp_path)) is None
    (tmp_path / "public_handle_keys").write_text(b64(b"1" * 32) + "\nbroken")
    (tmp_path / "public_tag_key").write_text(b64(b"t" * 32))
    assert RelayKeys.load(str(tmp_path)) is None


def test_the_open_relay_is_not_combined_with_other_ways(test_settings: Settings) -> None:
    on = test_settings.model_copy(update={"push_relay_public": True})
    assert all(isinstance(p, PublicRelayPushProvider) for p in build_providers(on).values())
    for extra in ({"push_relay_url": "https://x"}, {"push_apns_enabled": True}):
        with pytest.raises(RuntimeError, match="PUSH_RELAY_PUBLIC"):
            build_providers(on.model_copy(update=extra))


# --- the asking server: registration and merging ---------------------------------------------


def handle_body(handle: str, tag: str) -> dict[str, str]:
    return {"push_provider": "apns", "push_relay_handle": handle, "push_relay_tag": tag}


async def test_a_server_names_its_relay_and_takes_only_handles(
    app: FastAPI, client: AsyncClient, db: AsyncSession, test_settings: Settings
) -> None:
    assert (await client.get(f"{API}/server")).json()["push_relay"] is None
    await make_user(db, "alice", password=PASSWORD)
    await make_user(db, "bob", password=PASSWORD)
    alice = bearer(await login(client, "alice"))
    tag = "T" * 43

    async def put(headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        response = await client.put(f"{API}/devices/current", json=body, headers=headers)
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()
        return result

    async def rows() -> list[tuple[str | None, str | None, str]]:
        stmt = select(Device).order_by(Device.created_at).execution_options(populate_existing=True)
        found = (await db.execute(stmt)).scalars().all()
        return [(d.push_token, d.push_relay_tag, d.push_provider) for d in found]

    # A server that pushes directly ignores handles.
    await put(alice, handle_body("trh1.one", tag))
    assert (await rows())[0][:2] == (None, None)
    await put(alice, {"push_provider": "apns", "push_token": APNS_TOKEN})
    assert (await rows())[0] == (APNS_TOKEN, None, "apns")

    app.state.settings = test_settings.model_copy(update={"push_relay_public": True})
    info = (await client.get(f"{API}/server")).json()["push_relay"]
    assert info == {
        "url": test_settings.push_relay_public_url,
        "server_key": server_key(test_settings),
    }
    # An app that knows no handles: its token is not kept.
    await put(alice, {"push_provider": "apns", "push_token": APNS_TOKEN})
    assert (await rows())[0] == (None, None, "none")
    await put(alice, handle_body("trh1.one", tag))
    assert (await rows())[0] == ("trh1.one", tag, "apns")
    await put(alice, {"app_version": "2"})  # nothing about pushes: kept
    assert (await rows())[0] == ("trh1.one", tag, "apns")
    # Someone else signs in on the same phone: the old row lets go.
    bob = bearer(await login(client, "bob"))
    await put(bob, handle_body("trh1.two", tag))
    assert await rows() == [(None, None, "apns"), ("trh1.two", tag, "apns")]
    for wrong in (
        {"push_provider": "apns", "push_relay_handle": "trh1.x"},
        {"push_relay_handle": "trh1.x", "push_relay_tag": tag},
        handle_body("raw", tag),
    ):
        refused = await client.put(f"{API}/devices/current", json=wrong, headers=bob)
        assert refused.status_code == 422


class HandleTaker(FakePushProvider):
    takes_handles = True


async def _phone(db: AsyncSession, *, tag: str | None) -> Device:
    user = await make_user(db, "alice")
    device = Device(
        user_id=user.id,
        platform="ios",
        push_provider="apns",
        push_token="trh1.x" if tag else "raw",
        push_relay_tag=tag,
    )
    db.add(device)
    await db.flush()
    db.add(
        UserSession(
            user_id=user.id,
            device_id=device.id,
            refresh_token_hash=secrets.token_bytes(32),
            expires_at=utcnow() + timedelta(hours=1),
        )
    )
    await db.commit()
    return device


async def _plan(db: AsyncSession, device: Device, event_id: int, badge: int) -> PushDelivery:
    delivery = PushDelivery(
        event_id=event_id,
        device_id=device.id,
        user_id=device.user_id,
        kind="alert",
        payload={"kind": "message", "badge": badge},
        expires_at=utcnow() + timedelta(minutes=10),
    )
    db.add(delivery)
    await db.commit()
    return delivery


async def _statuses(db: AsyncSession) -> list[tuple[str, str | None, int]]:
    stmt = select(PushDelivery).order_by(PushDelivery.id).execution_options(populate_existing=True)
    return [(d.status, d.last_error, d.attempts) for d in (await db.execute(stmt)).scalars()]


async def test_a_burst_becomes_one_push_with_the_last_badge(app: FastAPI, db: AsyncSession) -> None:
    device = await _phone(db, tag="T" * 43)
    provider = HandleTaker()
    sender = PushSender(app.state.db, {"apns": provider}, merge_seconds=MERGE)
    for n in (1, 2, 3):
        await _plan(db, device, n, badge=n)
    assert await sender.process_batch() == 3
    assert [p["badge"] for _, p in provider.sent] == [3]
    assert sorted(s for s, _, _ in await _statuses(db)) == ["sent", "skipped", "skipped"]
    # More within the ten seconds wait, without using up a try, and go as one.
    await _plan(db, device, 4, badge=4)
    await _plan(db, device, 5, badge=5)
    await sender.process_batch()
    assert len(provider.sent) == 1
    assert (await _statuses(db))[3:] == [("pending", "merging", 0)] * 2
    assert await sender.process_batch() == 0
    sender._merged_at[device.id] -= timedelta(seconds=MERGE)
    await sender.process_batch(utcnow() + timedelta(seconds=MERGE + 1))
    assert [p["badge"] for _, p in provider.sent] == [3, 5]
    assert not [s for s, _, _ in await _statuses(db) if s == "pending"]


async def test_a_failed_push_covers_nothing_and_routes_are_not_mixed(
    app: FastAPI, db: AsyncSession
) -> None:
    device = await _phone(db, tag="T" * 43)
    provider = HandleTaker()
    provider.outcomes = [PushResult("retry", "relay 503")]
    sender = PushSender(app.state.db, {"apns": provider}, merge_seconds=MERGE)
    await _plan(db, device, 1, badge=1)
    await sender.process_batch()
    assert (await _statuses(db))[0][:2] == ("pending", "relay 503")
    await _plan(db, device, 2, badge=2)
    await sender.process_batch()
    assert (await _statuses(db))[1][0] == "sent"
    # A handle never goes to APNs itself, nor a token to the open relay.
    direct = FakePushProvider()
    await _plan(db, device, 3, badge=3)
    await PushSender(app.state.db, {"apns": direct}).process_batch()
    assert direct.sent == [] and (await _statuses(db))[2][:2] == ("skipped", "push_route_changed")


async def test_the_administrators_see_how_phones_are_reached(
    app: FastAPI, client: AsyncClient, db: AsyncSession, test_settings: Settings
) -> None:
    await make_user(db, "root", password=PASSWORD, role="admin")
    await make_user(db, "alice", password=PASSWORD)
    root = bearer(await login(client, "root"))
    alice = bearer(await login(client, "alice"))
    path = f"{API}/admin/push-status"
    assert (await client.get(path, headers=alice)).status_code == 403

    async def status() -> dict[str, Any]:
        response = await client.get(path, headers=root)
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()
        return result

    def use(**extra: Any) -> None:
        app.state.settings = test_settings.model_copy(update=extra)

    use(push_apns_enabled=False, push_fcm_enabled=False)
    off = await status()
    assert (off["route"], off["ios"], off["android"], off["phones_waiting"]) == (
        "off",
        False,
        False,
        0,
    )
    use(push_apns_enabled=True, push_fcm_enabled=False)
    own = await status()
    assert (own["route"], own["ios"], own["android"], own["relay_url"]) == (
        "own",
        True,
        False,
        None,
    )

    # Through the open relay: a phone is ready once it holds a handle, not a token.
    phones = list((await db.execute(select(Device).order_by(Device.created_at))).scalars())
    for phone, tag in zip(phones, (None, "T" * 43), strict=True):
        phone.platform, phone.push_provider = "ios", "apns"
        phone.push_token, phone.push_relay_tag = f"trh1.{phone.id}", tag
    await db.commit()
    use(push_relay_public=True)
    answers: list[httpx.Response | None] = []

    def relay(request: httpx.Request) -> httpx.Response:
        answer = answers.pop(0)
        if answer is None:
            raise httpx.ConnectError("down")
        return answer

    mock = httpx.AsyncClient(transport=httpx.MockTransport(relay))
    providers = {
        name: PublicRelayPushProvider(name, settings=app.state.settings, client=mock)
        for name in ("apns", "fcm")
    }
    app.state.push_providers = providers

    async def send(answer: httpx.Response | None, provider: str = "apns") -> dict[str, Any]:
        answers.append(answer)
        await providers[provider].send(phones[1], {"kind": "message"})
        return await status()

    fresh = await status()
    assert (fresh["route"], fresh["relay_url"]) == ("open_relay", "https://push.kano-lab.com")
    assert (fresh["phones_ready"], fresh["phones_waiting"]) == (1, 1)
    assert (fresh["problem"], fresh["last_sent_at"]) == (None, None)

    sent = httpx.Response(200, json={"outcome": "sent", "detail": None, "retry_after": None})
    assert (await send(sent))["last_sent_at"] is not None
    down = await send(None)
    assert down["problem"] == "unreachable" and down["problem_since"]
    assert (await send(None))["problem_since"] == down["problem_since"]
    assert (await send(httpx.Response(401)))["problem"] == "refused"
    assert (await send(httpx.Response(429)))["problem"] == "busy"
    # The relay is one: an answer for Android ends the trouble an iPhone's push met.
    assert (await send(sent, "fcm"))["problem"] is None
    assert (await send(httpx.Response(410)))["problem"] == "ended"
