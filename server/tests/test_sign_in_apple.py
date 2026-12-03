"""M214 (docs/SIGN_IN.md §5.3): Sign in with Apple against a local key set — the nonce bound to
the server URL, the ID token's checks, claim and login tickets, joining and linking."""

import time
from datetime import timedelta

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.modules.auth.models import UserSession
from app.modules.sso.apple import AppleIdTokens, nonce_for_apple
from app.modules.sso.models import SsoRequest, UserIdentity
from app.modules.sso.oidc import OIDCError
from tests.helpers import make_user
from tests.sign_in_helpers import (
    APPLE_SUB,
    AUDIENCE,
    BASE,
    OTHER_VERIFIER,
    PASSWORD,
    VERIFIER,
    apple_nonce,
    apple_ticket,
    apple_token,
    apple_verify,
    bearer,
    configure,
    dm_texts,
    invite_token,
    password_login,
)
from tests.test_sso_oidc import KEY, OTHER_KEY, LocalJWKS, jwks

EXCHANGE = "/api/v1/auth/sso/exchange"


def sso(ticket: str, verifier: str = VERIFIER) -> dict[str, str]:
    return {"ticket": ticket, "verifier": verifier}


async def joined_with_apple(client: AsyncClient, db: AsyncSession) -> dict[str, object]:
    await make_user(db, "root", role="admin", password=PASSWORD)
    root_token = await password_login(client, "root", platform="desktop")
    token = await invite_token(client, root_token)
    ticket = await apple_ticket(client, full_name="  山田   太郎  ")
    info = await client.post("/api/v1/auth/sso/ticket-info", json=sso(ticket))
    assert info.json() == {
        "provider": "apple",
        "kind": "personal",
        "email": "x7y@privaterelay.appleid.com",
        "is_private_email": True,
        "name": "山田 太郎",
    }
    joined = await client.post(
        f"/api/v1/invites/{token}/accept",
        json={
            "username": "taro",
            "display_name": info.json()["name"],
            "sso": sso(ticket),
            "device": {"platform": "ios"},
        },
    )
    assert joined.status_code == 201, joined.text
    return dict(joined.json())


# --- the token's checks --------------------------------------------------------------------


async def test_the_verifier_checks_signature_issuer_audience_and_expiry() -> None:
    tokens = AppleIdTokens(keys=LocalJWKS(jwks(("a1", KEY))))
    good = await tokens.verify(apple_token("n"), audiences=[AUDIENCE])
    assert good.subject == APPLE_SUB and good.is_private_email is True and good.nonce == "n"
    now = int(time.time())
    for bad in (
        apple_token("n", aud="com.example.other"),
        apple_token("n", iss="https://accounts.google.com"),
        apple_token("n", exp=now - 3600, iat=now - 7200),
        apple_token("n", _key=OTHER_KEY),
        apple_token("n", sub=None),
        "not-a-token",
    ):
        try:
            await tokens.verify(bad, audiences=[AUDIENCE])
        except OIDCError:
            continue
        raise AssertionError("accepted a bad token")
    # A second bundle ID (a self-built app) is accepted when listed.
    other = await tokens.verify(
        apple_token("n", aud="org.lab.taylis"), audiences=[AUDIENCE, "org.lab.taylis"]
    )
    assert other.subject == APPLE_SUB


def test_the_nonce_is_bound_to_the_issuer() -> None:
    assert nonce_for_apple(BASE, "abc") != nonce_for_apple("https://evil.example", "abc")
    assert len(nonce_for_apple(BASE, "abc")) == 64


# --- the endpoints -------------------------------------------------------------------------


async def test_apple_is_404_when_off(app: FastAPI, client: AsyncClient) -> None:
    configure(app, sso_apple="off")
    response = await client.post(
        "/api/v1/auth/sso/apple/nonce",
        json={"platform": "ios", "challenge": "c" * 43, "purpose": "login"},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "apple_sign_in_disabled"


async def test_nonce_names_this_server(app: FastAPI, client: AsyncClient, db: AsyncSession) -> None:
    configure(app)
    started = await apple_nonce(client)
    assert started["iss"] == BASE and started["expires_in"] == 600
    row = await db.get(SsoRequest, started["request_id"])
    assert row is not None and row.provider == "apple" and row.code_verifier is None


async def test_wrong_nonce_audience_issuer_or_expiry_is_refused(
    app: FastAPI, client: AsyncClient
) -> None:
    configure(app)
    now = int(time.time())
    for changes, use_other_issuer in (
        ({}, True),  # a hostile server relayed our nonce: the app bound it to that server
        ({"aud": "com.example.other"}, False),
        ({"iss": "https://appleid.example"}, False),
        ({"exp": now - 3600, "iat": now - 7200}, False),
        ({"_key": OTHER_KEY}, False),
    ):
        started = await apple_nonce(client)
        issuer = "https://evil.example" if use_other_issuer else started["iss"]
        token = apple_token(nonce_for_apple(issuer, started["nonce"]), **changes)
        refused = await apple_verify(client, started["request_id"], token)
        assert refused.status_code == 401, changes
        assert refused.json()["error"]["code"] == "apple_token_invalid"
    # A token without the nonce at all.
    started = await apple_nonce(client)
    refused = await apple_verify(client, started["request_id"], apple_token(None))
    assert refused.json()["error"]["code"] == "apple_token_invalid"


async def test_a_request_is_used_once_and_expires(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    configure(app)
    started = await apple_nonce(client)
    token = apple_token(nonce_for_apple(started["iss"], started["nonce"]))
    first = await apple_verify(client, started["request_id"], token)
    assert first.status_code == 200
    replay = await apple_verify(client, started["request_id"], token)
    assert replay.status_code == 401 and replay.json()["error"]["code"] == "invalid_ticket"
    late = await apple_nonce(client)
    await db.execute(
        update(SsoRequest)
        .where(SsoRequest.state == late["request_id"])
        .values(expires_at=utcnow() - timedelta(seconds=1))
    )
    await db.commit()
    token = apple_token(nonce_for_apple(late["iss"], late["nonce"]))
    expired = await apple_verify(client, late["request_id"], token)
    assert expired.status_code == 401 and expired.json()["error"]["code"] == "invalid_ticket"
    unknown = await apple_verify(client, "u" * 43, token)
    assert unknown.status_code == 401
    # A Google sign-in's state is no Apple request (and the other way round).
    google_state = await client.get(
        "/api/v1/auth/sso/google/start", params={"platform": "ios", "challenge": "c" * 43}
    )
    state = google_state.headers["location"].split("state=")[1].split("&")[0]
    assert (await apple_verify(client, state, token)).status_code == 401


async def test_apple_login_needs_a_linked_account(app: FastAPI, client: AsyncClient) -> None:
    configure(app)
    started = await apple_nonce(client, purpose="login")
    token = apple_token(nonce_for_apple(started["iss"], started["nonce"]))
    refused = await apple_verify(client, started["request_id"], token)
    assert refused.status_code == 401
    assert refused.json()["error"]["code"] == "identity_not_linked"


async def test_join_with_apple_then_sign_in(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    configure(app)
    joined = await joined_with_apple(client, db)
    user = joined["user"]
    assert isinstance(user, dict) and user["display_name"] == "山田 太郎" and user["email"] is None
    identity = (await db.execute(select(UserIdentity))).scalar_one()
    assert (identity.provider, identity.kind, identity.subject) == ("apple", "personal", APPLE_SUB)
    assert identity.is_private_email is True and identity.linked_via == "invite"

    ticket = await apple_ticket(client, purpose="login", email=None, is_private_email=None)
    tokens = await client.post(EXCHANGE, json={**sso(ticket), "device": {"platform": "ios"}})
    assert tokens.status_code == 200, tokens.text
    assert tokens.json()["user"]["id"] == user["id"]
    # The login ticket is bound to the verifier and the platform like a Google one.
    ticket = await apple_ticket(client, purpose="login")
    wrong = await client.post(
        EXCHANGE, json={**sso(ticket, OTHER_VERIFIER), "device": {"platform": "ios"}}
    )
    assert wrong.status_code == 401

    # The person's list carries Apple's user ID (the iOS app compares it before revoking).
    access = str(tokens.json()["access_token"])
    listed = (await client.get("/api/v1/users/me/sign-in-methods", headers=bearer(access))).json()
    [apple] = listed["identities"]
    assert apple["subject"] == APPLE_SUB and apple["is_private_email"] is True and apple["usable"]

    # Apple off: the account stays, Apple no longer signs in to it.
    configure(app, sso_google_personal_accounts="off")
    off = await client.post(
        "/api/v1/auth/sso/apple/nonce",
        json={"platform": "ios", "challenge": "c" * 43, "purpose": "login"},
    )
    assert off.status_code == 404
    listed = (await client.get("/api/v1/users/me/sign-in-methods", headers=bearer(access))).json()
    assert listed["identities"][0]["usable"] is False


async def test_a_disabled_person_cannot_sign_in_with_apple(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    configure(app)
    joined = await joined_with_apple(client, db)
    user = joined["user"]
    assert isinstance(user, dict)
    root_token = await password_login(client, "root", platform="desktop")
    await client.patch(
        f"/api/v1/admin/users/{user['id']}", json={"deactivated": True}, headers=bearer(root_token)
    )
    started = await apple_nonce(client, purpose="login")
    token = apple_token(nonce_for_apple(started["iss"], started["nonce"]))
    refused = await apple_verify(client, started["request_id"], token)
    assert refused.status_code == 401 and refused.json()["error"]["code"] == "account_disabled"


async def test_link_apple_in_the_settings_and_reauth_with_it(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    configure(app)
    taro = await make_user(db, "taro", password=PASSWORD)
    access = await password_login(client, "taro")
    ticket = await apple_ticket(client)
    linked = await client.post(
        "/api/v1/users/me/identities", json=sso(ticket), headers=bearer(access)
    )
    assert linked.status_code == 201, linked.text
    texts = await dm_texts(db, taro.id)
    assert len(texts) == 1 and "非公開のアドレス" in texts[0] and "iPhone・iPad" in texts[0]
    # Ten minutes later, Apple proves who this is again.
    await db.execute(update(UserSession).values(reauth_at=utcnow() - timedelta(minutes=30)))
    await db.commit()
    reauth_ticket = await apple_ticket(client)
    ok = await client.post(
        "/api/v1/auth/reauth", json={"sso": sso(reauth_ticket)}, headers=bearer(access)
    )
    assert ok.status_code == 200, ok.text
    # A claim made for another kind of app is refused (the session is the iOS app's).
    android = await apple_ticket(client, platform="android")
    moved = await client.post(
        "/api/v1/auth/reauth", json={"sso": sso(android)}, headers=bearer(access)
    )
    assert moved.status_code == 422 and moved.json()["error"]["code"] == "invalid_ticket"
