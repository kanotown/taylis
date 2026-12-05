"""REVIEW-v0.1.105-main, sign-in (M214, docs/SIGN_IN.md):

- P2: 0144's downgrade and upgrade again keep what each link was (a personal Google account stayed
  `personal`, an Apple link its hidden address) instead of classifying every row as an
  organisation's Google account.
- P2: Apple's and Google's published keys are cached as a set for an hour, never one key for good
  (PyJWKClient's per-`kid` LRU had no expiry): a key the provider dropped is refused once the set
  is fetched again.
- P2: an unlinked Google account stays unlinked: an organisation's account is no longer linked again
  by its address at the next sign-in; an explicit link from 「ログイン方法」 undoes the unlink.
"""

import argparse
import os
import uuid
from typing import Any

import jwt
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.modules.sso.apple import AppleIdTokens
from app.modules.sso.models import SsoLinkExclusion, UserIdentity
from app.modules.sso.oidc import JWKS_LIFESPAN_SECONDS, GoogleOIDC, OIDCError
from tests.conftest import SERVER_DIR, _run_in_thread
from tests.helpers import make_user
from tests.sign_in_helpers import (
    AUDIENCE,
    PASSWORD,
    VERIFIER,
    apple_token,
    bearer,
    configure,
    google_ticket,
    password_login,
)
from tests.test_sso import exchange, set_email, sign_in
from tests.test_sso_oidc import CLIENT_ID, KEY, OTHER_KEY, id_token, jwks

METHODS = "/api/v1/users/me/sign-in-methods"
IDENTITIES = "/api/v1/users/me/identities"


# --- P2: 0144's downgrade keeps the links' kinds -------------------------------------------------


def _config(database_url: str) -> Config:
    cfg = Config(str(SERVER_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_DIR / "migrations"))
    cfg.cmd_opts = argparse.Namespace(x=[])
    os.environ["DATABASE_URL"] = database_url
    return cfg


async def _links(app: FastAPI) -> dict[str, tuple[Any, ...]]:
    async with app.state.db.engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT subject, provider, kind, hosted_domain, is_private_email, linked_via "
                "FROM user_identities ORDER BY subject"
            )
        )
        return {row[0]: tuple(row[1:]) for row in rows.all()}


async def test_0144_round_trip_keeps_personal_google_and_apple_links(
    app: FastAPI, db: AsyncSession, migrated_database: str
) -> None:
    taro = await make_user(db, "taro")
    hanako = await make_user(db, "hanako")
    now = utcnow()
    db.add_all(
        [
            UserIdentity(
                user_id=taro.id,
                provider="google",
                subject="gmail-sub",
                email="taro.yamada@gmail.com",
                kind="personal",
                hosted_domain=None,
                linked_via="invite",
                created_at=now,
            ),
            UserIdentity(
                user_id=taro.id,
                provider="apple",
                subject="001234.apple-sub",
                email="x7y@privaterelay.appleid.com",
                kind="personal",
                hosted_domain=None,
                is_private_email=True,
                linked_via="settings",
                created_at=now,
            ),
            UserIdentity(
                user_id=hanako.id,
                provider="google",
                subject="org-sub",
                email="hanako@example.ac.jp",
                kind="organization",
                hosted_domain="example.ac.jp",
                linked_via="recovery",
                created_at=now,
            ),
        ]
    )
    await db.commit()
    hanako_id = hanako.id
    before = await _links(app)
    await db.close()
    async with app.state.db.engine.connect() as conn:
        head = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
    await app.state.db.engine.dispose()
    try:
        _run_in_thread(lambda: command.downgrade(_config(migrated_database), "0137"))
        await app.state.db.engine.dispose()
        async with app.state.db.engine.begin() as conn:
            # The older server, meanwhile, links an organisation's account by its address.
            await conn.execute(
                text(
                    "INSERT INTO user_identities (id, user_id, provider, subject, email, "
                    "created_at) VALUES (:id, :user, 'google', 'org-sub-2', "
                    "'hanako2@example.ac.jp', now())"
                ),
                {"id": uuid.uuid4(), "user": hanako_id},
            )
            kept = (
                await conn.execute(text("SELECT count(*) FROM user_identities_0144_kept"))
            ).scalar()
        assert kept == 3
    finally:
        _run_in_thread(lambda: command.upgrade(_config(migrated_database), "head"))
        await app.state.db.engine.dispose()
    after = await _links(app)
    assert {k: v for k, v in after.items() if k != "org-sub-2"} == before
    assert before["gmail-sub"] == ("google", "personal", None, False, "invite")
    assert before["001234.apple-sub"] == ("apple", "personal", None, True, "settings")
    # The row the older server made is classified as the first upgrade did.
    assert after["org-sub-2"] == ("google", "organization", "example.ac.jp", False, "sso")
    async with app.state.db.engine.connect() as conn:
        assert (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar() == (
            head
        )
        gone = await conn.execute(text("SELECT to_regclass('user_identities_0144_kept')"))
        assert gone.scalar() is None


# --- P2: the published keys are not kept past the key set's hour ----------------------------------


class _Published:
    """What the provider publishes now (changed by the test), served to the real client."""

    def __init__(self, *pairs: Any) -> None:
        self.keys = jwks(*pairs)
        self.fetches = 0

    def __call__(self) -> Any:
        self.fetches += 1
        return self.keys


def _age(client: jwt.PyJWKClient, seconds: float) -> None:
    """The key set was fetched `seconds` earlier (no clock patched: asyncio reads the same one)."""
    cache = client.jwk_set_cache
    assert cache is not None and cache.jwk_set_with_timestamp is not None
    cache.jwk_set_with_timestamp.timestamp -= seconds


def _apple_token(kid: str, key: Any) -> str:
    return apple_token("n", _kid=kid, _key=key)


async def test_apple_refuses_a_key_it_no_longer_publishes_after_the_hour() -> None:
    verifier = AppleIdTokens()
    keys = verifier._keys
    assert isinstance(keys, jwt.PyJWKClient)
    published = _Published(("a1", KEY))
    keys.fetch_data = published  # type: ignore[method-assign]
    claims = await verifier.verify(_apple_token("a1", KEY), audiences=[AUDIENCE])
    assert claims.subject and published.fetches == 1

    # Apple stops publishing a1 (rotated to a2). Within the hour the set held still has it.
    published.keys = jwks(("a2", OTHER_KEY))
    await verifier.verify(_apple_token("a1", KEY), audiences=[AUDIENCE])
    assert published.fetches == 1
    # The hour is over: the set is fetched again and a1 is not in it any more.
    _age(keys, JWKS_LIFESPAN_SECONDS + 1)
    with pytest.raises(OIDCError):
        await verifier.verify(_apple_token("a1", KEY), audiences=[AUDIENCE])
    assert published.fetches >= 2
    assert (await verifier.verify(_apple_token("a2", OTHER_KEY), audiences=[AUDIENCE])).subject


async def test_google_refuses_a_key_it_no_longer_publishes_after_the_hour() -> None:
    provider = GoogleOIDC(CLIENT_ID, "not-a-secret")
    keys = provider._keys
    assert isinstance(keys, jwt.PyJWKClient)
    published = _Published(("k1", KEY))
    keys.fetch_data = published  # type: ignore[method-assign]
    assert (await provider.verify_id_token(id_token(KEY, "k1"))).subject == "1234567890"
    published.keys = jwks(("k2", OTHER_KEY))
    _age(keys, JWKS_LIFESPAN_SECONDS + 1)
    with pytest.raises(OIDCError):
        await provider.verify_id_token(id_token(KEY, "k1"))
    assert (await provider.verify_id_token(id_token(OTHER_KEY, "k2"))).subject == "1234567890"


# --- P2: an unlinked organisation account stays unlinked ------------------------------------------


async def _org_sign_in(client: AsyncClient, google: Any, **changes: Any) -> dict[str, str]:
    """Signing in with the organisation's Google account (the address taro@example.ac.jp)."""
    return await sign_in(client, google, **changes)


async def _exclusions(db: AsyncSession) -> list[tuple[str, str | None]]:
    rows = await db.execute(
        select(SsoLinkExclusion.subject, SsoLinkExclusion.email)
        .order_by(SsoLinkExclusion.subject)
        .execution_options(populate_existing=True)
    )
    return [(row[0], row[1]) for row in rows.all()]


async def test_an_unlinked_organisation_account_is_not_linked_again_by_its_address(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    taro = await make_user(db, "taro", password=PASSWORD)
    await set_email(db, taro, "taro@example.ac.jp")
    taro_id = taro.id

    # The first sign-in links the account by its address (M48).
    first = await _org_sign_in(client, google)
    assert (await exchange(client, first["sso_ticket"])).status_code == 200
    access = await password_login(client, "taro", platform="web")
    [identity] = (await client.get(METHODS, headers=bearer(access))).json()["identities"]
    assert identity["kind"] == "organization"

    # Taro unlinks it: the next sign-in with it is refused, not linked again.
    gone = await client.delete(f"{IDENTITIES}/{identity['id']}", headers=bearer(access))
    assert gone.status_code == 204, gone.text
    assert await _exclusions(db) == [("google-sub-1", "taro@example.ac.jp")]
    assert await _org_sign_in(client, google) == {"sso_error": "identity_not_linked"}
    # Nor by another account with the same address (made again in the Workspace).
    again = await _org_sign_in(client, google, subject="google-sub-2")
    assert again == {"sso_error": "identity_not_linked"}
    assert (await db.execute(select(UserIdentity))).scalars().all() == []

    # Linking it from 「ログイン方法」 undoes the unlink; sign-ins work again.
    claim = (await google_ticket(client, google, platform="web"))["sso_ticket"]
    linked = await client.post(
        IDENTITIES, json={"ticket": claim, "verifier": VERIFIER}, headers=bearer(access)
    )
    assert linked.status_code == 201, linked.text
    assert await _exclusions(db) == []
    back = await _org_sign_in(client, google)
    tokens = await exchange(client, back["sso_ticket"])
    assert tokens.status_code == 200 and tokens.json()["user"]["id"] == str(taro_id)

    # An administrator's removal sticks the same way.
    await make_user(db, "root", role="admin", password=PASSWORD)
    root_token = await password_login(client, "root", platform="desktop")
    [identity] = (await client.get(METHODS, headers=bearer(access))).json()["identities"]
    removed = await client.delete(
        f"/api/v1/admin/users/{taro_id}/identities/{identity['id']}", headers=bearer(root_token)
    )
    assert removed.status_code == 204
    assert await _exclusions(db) == [("google-sub-1", "taro@example.ac.jp")]
    assert await _org_sign_in(client, google) == {"sso_error": "identity_not_linked"}


async def test_other_people_are_still_linked_by_their_address(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    """One person's unlink is theirs: someone else's organisation account still links by its
    address at its first sign-in."""
    google = configure(app)
    taro = await make_user(db, "taro", password=PASSWORD)
    await set_email(db, taro, "taro@example.ac.jp")
    hanako = await make_user(db, "hanako")
    await set_email(db, hanako, "hanako@example.ac.jp")
    hanako_id = hanako.id
    first = await _org_sign_in(client, google)
    assert (await exchange(client, first["sso_ticket"])).status_code == 200
    access = await password_login(client, "taro", platform="web")
    [identity] = (await client.get(METHODS, headers=bearer(access))).json()["identities"]
    assert (
        await client.delete(f"{IDENTITIES}/{identity['id']}", headers=bearer(access))
    ).status_code == 204
    back = await _org_sign_in(client, google, subject="hanako-sub", email="hanako@example.ac.jp")
    tokens = await exchange(client, back["sso_ticket"])
    assert tokens.status_code == 200 and tokens.json()["user"]["id"] == str(hanako_id)
