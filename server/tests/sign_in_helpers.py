"""Shared by the M214 tests (docs/SIGN_IN.md): a server taking personal Google accounts and Sign
in with Apple, a fake Google, Apple ID tokens signed with a local key, and the flows."""

import time
import uuid
from typing import Any
from urllib.parse import parse_qs, urlparse

import jwt
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.channels.models import ChannelMember
from app.modules.messages.models import Message
from app.modules.moderation import service as moderation
from app.modules.sso.apple import AppleIdTokens, nonce_for_apple
from tests.test_sso import BASE, START, VERIFIER, FakeOIDC, callback, claims, returned, s256
from tests.test_sso_oidc import KEY, LocalJWKS, jwks

AUDIENCE = "jp.chikuwachat.ios"
APPLE_SUB = "001234.abcdef0123456789.0123"
PASSWORD = "correct-horse-battery"
OTHER_VERIFIER = "w" * 20 + "-verifier_9876543210zyxwvutsrq"


def configure(app: FastAPI, **overrides: Any) -> FakeOIDC:
    """Google (organisation example.ac.jp) with personal accounts, and Apple (auto)."""
    app.state.settings = app.state.settings.model_copy(
        update={
            "sso_google_client_id": "test-client.apps.googleusercontent.com",
            "sso_google_client_secret": "not-a-secret",
            "sso_google_allowed_domains": "example.ac.jp",
            "sso_google_personal_accounts": "invite",
            "public_base_url": BASE,
            **overrides,
        }
    )
    google = FakeOIDC()
    app.state.sso_google = google
    app.state.sso_apple = AppleIdTokens(keys=LocalJWKS(jwks(("a1", KEY))))
    return google


async def google_ticket(
    client: AsyncClient,
    google: FakeOIDC,
    *,
    purpose: str = "claim",
    platform: str = "ios",
    verifier: str = VERIFIER,
    apple_shown: bool = True,
    **claim_changes: Any,
) -> dict[str, str]:
    """A Google sign-in through the fake: the ticket (or sso_error) it returns with."""
    params = {"platform": platform, "challenge": s256(verifier), "purpose": purpose}
    if apple_shown:
        params["apple_shown"] = "1"
    started = await client.get(START, params=params)
    assert started.status_code == 302, started.text
    query = parse_qs(urlparse(started.headers["location"]).query)
    state, nonce = query["state"][0], query["nonce"][0]
    google.results["code-1"] = claims(**{"nonce": nonce, **claim_changes})
    return returned(await callback(client, state))


def personal(**changes: Any) -> dict[str, Any]:
    """The claims of a personal Gmail account."""
    return {
        "subject": "gmail-sub-1",
        "email": "taro.yamada@gmail.com",
        "hosted_domain": None,
        "name": "Taro Yamada",
        **changes,
    }


def apple_token(nonce: str | None, **changes: Any) -> str:
    now = int(time.time())
    payload = {
        "iss": "https://appleid.apple.com",
        "aud": AUDIENCE,
        "sub": APPLE_SUB,
        "email": "x7y@privaterelay.appleid.com",
        "email_verified": "true",
        "is_private_email": "true",
        "nonce": nonce,
        "iat": now,
        "exp": now + 600,
        **changes,
    }
    payload = {k: v for k, v in payload.items() if v is not None}
    key = payload.pop("_key", KEY)
    kid = payload.pop("_kid", "a1")
    return jwt.encode(payload, key, algorithm="RS256", headers={"kid": kid})


async def apple_nonce(
    client: AsyncClient, *, purpose: str = "claim", platform: str = "ios", verifier: str = VERIFIER
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/auth/sso/apple/nonce",
        json={"platform": platform, "challenge": s256(verifier), "purpose": purpose},
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


async def apple_verify(
    client: AsyncClient, request_id: str, token: str, full_name: str | None = None
) -> Response:
    body: dict[str, Any] = {"request_id": request_id, "identity_token": token}
    if full_name is not None:
        body["full_name"] = full_name
    return await client.post("/api/v1/auth/sso/apple/verify", json=body)


async def apple_ticket(
    client: AsyncClient,
    *,
    purpose: str = "claim",
    platform: str = "ios",
    verifier: str = VERIFIER,
    full_name: str | None = None,
    **token_changes: Any,
) -> str:
    started = await apple_nonce(client, purpose=purpose, platform=platform, verifier=verifier)
    token = apple_token(nonce_for_apple(started["iss"], started["nonce"]), **token_changes)
    verified = await apple_verify(client, started["request_id"], token, full_name)
    assert verified.status_code == 200, verified.text
    return str(verified.json()["ticket"])


async def password_login(client: AsyncClient, username: str, platform: str = "ios") -> str:
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": PASSWORD, "device": {"platform": platform}},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["access_token"])


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def invite_token(client: AsyncClient, admin_token: str, **body: Any) -> str:
    issued = await client.post("/api/v1/admin/invites", json=body, headers=bearer(admin_token))
    assert issued.status_code == 201, issued.text
    return str(issued.json()["token"])


async def dm_texts(db: AsyncSession, user_id: uuid.UUID) -> list[str]:
    """The moderation bot's DMs to one person, oldest first."""
    bot_id = await moderation.bot_user_id(db)
    if bot_id is None:
        return []
    stmt = (
        select(Message.body)
        .join(ChannelMember, ChannelMember.channel_id == Message.channel_id)
        .where(Message.sender_id == bot_id, ChannelMember.user_id == user_id)
        .order_by(Message.seq)
    )
    return list((await db.execute(stmt)).scalars().all())


__all__ = ["BASE", "VERIFIER", "FakeOIDC", "s256"]
