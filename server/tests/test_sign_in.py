"""M214 (docs/SIGN_IN.md): personal Google accounts, claim tickets, joining with an account,
「ログイン方法」 with its re-authentication window, the administrator's view, recovery links and
the rollover's reminder. Google is the fake of test_sso.py; Apple has its own file."""

import uuid
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import build_settings
from app.core.time import utcnow
from app.modules.audit.models import AuditLog
from app.modules.auth.models import UserSession
from app.modules.channels.models import ChannelMember
from app.modules.invites.models import Invite
from app.modules.sso import config as sign_in
from app.modules.sso.models import SsoTicket, UserIdentity
from app.modules.sso.oidc import build_google
from app.modules.users.models import User
from tests.helpers import make_user
from tests.sign_in_helpers import (
    BASE,
    OTHER_VERIFIER,
    PASSWORD,
    VERIFIER,
    bearer,
    configure,
    dm_texts,
    google_ticket,
    invite_token,
    password_login,
    personal,
)

EXCHANGE = "/api/v1/auth/sso/exchange"
INFO = "/api/v1/auth/sso/ticket-info"
METHODS = "/api/v1/users/me/sign-in-methods"
IDENTITIES = "/api/v1/users/me/identities"


def sso(ticket: str, verifier: str = VERIFIER) -> dict[str, str]:
    return {"ticket": ticket, "verifier": verifier}


async def join(
    client: AsyncClient,
    token: str,
    ticket: str,
    *,
    username: str = "taro",
    platform: str = "ios",
    verifier: str = VERIFIER,
) -> Any:
    return await client.post(
        f"/api/v1/invites/{token}/accept",
        json={
            "username": username,
            "display_name": "山田 太郎",
            "sso": sso(ticket, verifier),
            "device": {"platform": platform},
        },
    )


async def admin(db: AsyncSession, client: AsyncClient) -> tuple[User, str]:
    root = await make_user(db, "root", role="admin", password=PASSWORD)
    return root, await password_login(client, "root", platform="desktop")


async def audit_rows(db: AsyncSession, action: str) -> list[AuditLog]:
    rows = await db.execute(select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.id))
    return list(rows.scalars().all())


async def age_sessions(db: AsyncSession, minutes: int = 11) -> None:
    """Every session proved who it is longer ago than the re-authentication window."""
    await db.execute(update(UserSession).values(reauth_at=utcnow() - timedelta(minutes=minutes)))
    await db.commit()


# --- configuration -----------------------------------------------------------------------------


async def test_methods_report_personal_google_and_apple(app: FastAPI, client: AsyncClient) -> None:
    configure(app)
    methods = (await client.get("/api/v1/auth/methods")).json()
    assert methods["google"]["personal"] == "invite" and methods["google"]["enabled"] is True
    assert methods["apple"] == {"enabled": True}
    # Personal accounts are taken: Google's chooser is not narrowed to the one domain.
    started = await client.get(
        "/api/v1/auth/sso/google/start", params={"platform": "web", "challenge": "c" * 43}
    )
    # The parameter, not the substring: the state and nonce are random and may contain "hd".
    assert "hd" not in parse_qs(urlparse(started.headers["location"]).query)


async def test_personal_google_never_runs_without_apple(app: FastAPI, client: AsyncClient) -> None:
    google = configure(app, sso_apple="off")
    methods = (await client.get("/api/v1/auth/methods")).json()
    assert methods["google"]["personal"] == "off" and methods["apple"] == {"enabled": False}
    back = await google_ticket(client, google, purpose="login", **personal())
    assert back == {"sso_error": "domain_not_allowed"}
    # Apple on by itself (no personal Google) is possible.
    configure(app, sso_google_personal_accounts="off", sso_apple="on")
    methods = (await client.get("/api/v1/auth/methods")).json()
    assert methods["google"]["personal"] == "off" and methods["apple"] == {"enabled": True}


def test_google_without_domains_needs_personal_accounts_and_apple() -> None:
    base = {
        "sso_google_client_id": "id",
        "sso_google_client_secret": "secret",
        "public_base_url": BASE,
    }
    assert build_google(build_settings(**base)) is None
    assert build_google(build_settings(**base, sso_google_personal_accounts="invite")) is not None
    off = build_settings(**base, sso_google_personal_accounts="invite", sso_apple="off")
    assert build_google(off) is None
    assert sign_in.sign_in_config(off, True).personal_google is False
    no_url = build_settings(sso_google_personal_accounts="invite", sso_apple="on")
    assert sign_in.sign_in_config(no_url, False).apple is False
    # Apple that would refuse every token (no audience) is no Apple: personal accounts stay off.
    no_app = build_settings(**base, sso_google_personal_accounts="invite", sso_apple_audiences="")
    assert sign_in.sign_in_config(no_app, True).personal_google is False


# --- personal accounts sign in only when linked ---------------------------------------------


async def test_a_personal_account_is_never_linked_or_made_by_itself(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app, sso_auto_provision=True)
    victim = await make_user(db, "victim")
    victim.email = "taro.yamada@gmail.com"  # someone typed this address into a profile
    await db.commit()
    back = await google_ticket(client, google, purpose="login", platform="web", **personal())
    assert back == {"sso_error": "identity_not_linked"}
    assert (await db.execute(select(UserIdentity))).scalars().all() == []
    assert (await db.execute(select(User).where(User.username != "victim"))).all() == []


async def test_old_ios_apps_get_no_personal_sign_in(app: FastAPI, client: AsyncClient) -> None:
    google = configure(app)
    back = await google_ticket(client, google, purpose="login", apple_shown=False, **personal())
    assert back == {"sso_error": "app_update_required"}
    back = await google_ticket(client, google, purpose="login", apple_shown=True, **personal())
    assert back == {"sso_error": "identity_not_linked"}
    # Organisation accounts are unaffected (the existing exemption of guideline 4.8).
    back = await google_ticket(client, google, purpose="login", apple_shown=False)
    assert back == {"sso_error": "not_registered"}


async def test_claim_tickets_prove_an_account_and_never_sign_in(
    app: FastAPI, client: AsyncClient
) -> None:
    google = configure(app)
    back = await google_ticket(client, google, platform="web", **personal())
    ticket = back["sso_ticket"]
    info = await client.post(INFO, json=sso(ticket))
    assert info.status_code == 200, info.text
    assert info.json() == {
        "provider": "google",
        "kind": "personal",
        "email": "taro.yamada@gmail.com",
        "is_private_email": False,
        "name": "Taro Yamada",
    }
    assert (await client.post(INFO, json=sso(ticket, OTHER_VERIFIER))).status_code == 401
    assert (await client.post(INFO, json=sso(ticket))).status_code == 200  # not spent
    exchanged = await client.post(EXCHANGE, json={**sso(ticket), "device": {"platform": "web"}})
    assert exchanged.status_code == 401
    assert exchanged.json()["error"]["code"] == "invalid_ticket"
    assert (await client.post(INFO, json=sso(ticket))).status_code == 401  # spent by the try


# --- joining with an account (§5.6) -------------------------------------------------------------


async def test_join_with_a_personal_google_account(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    general = await client.post(
        "/api/v1/channels", json={"name": "general"}, headers=bearer(root_token)
    )
    token = await invite_token(client, root_token, channel_ids=[general.json()["id"]])
    preview = (await client.get(f"/api/v1/invites/{token}")).json()
    assert preview["kind"] == "join" and preview["account"] is None
    assert preview["methods"] == {"password": True, "google": True, "apple": True}

    ticket = (await google_ticket(client, google, **personal()))["ticket"]
    joined = await join(client, token, ticket)
    assert joined.status_code == 201, joined.text
    me = joined.json()["user"]
    assert me["username"] == "taro" and me["has_password"] is False
    assert me["email"] is None  # a personal address never becomes the profile's
    identity = (await db.execute(select(UserIdentity))).scalar_one()
    assert (identity.kind, identity.linked_via, identity.email) == (
        "personal",
        "invite",
        "taro.yamada@gmail.com",
    )
    members = await db.execute(
        select(ChannelMember.user_id).where(
            ChannelMember.channel_id == uuid.UUID(general.json()["id"])
        )
    )
    assert me["id"] in {str(m) for m in members.scalars().all()}  # the invite's channel
    session = await db.get(UserSession, uuid.UUID(joined.json()["session_id"]))
    assert session is not None and session.auth_method == "google"
    assert session.reauth_at is not None
    created = await audit_rows(db, "admin.user_created")
    assert created[-1].details["method"] == "google"
    linked = await audit_rows(db, "auth.identity_linked")
    assert linked[-1].details == {
        "provider": "google",
        "kind": "personal",
        "email": "taro.yamada@gmail.com",
        "via": "invite",
    }

    # From now on Google signs in to that account (the iOS app shows Apple beside it).
    back = await google_ticket(client, google, purpose="login", **personal())
    tokens = await client.post(
        EXCHANGE, json={**sso(back["ticket"]), "device": {"platform": "ios"}}
    )
    assert tokens.status_code == 200, tokens.text
    assert tokens.json()["user"]["id"] == me["id"]
    login = (await audit_rows(db, "auth.sso_login"))[-1]
    assert login.details == {"platform": "ios", "provider": "google", "kind": "personal"}

    # The invite was for one use: neither a password nor another account joins with it again.
    again = (await google_ticket(client, google, **personal(subject="gmail-sub-2")))["ticket"]
    replay = await join(client, token, again, username="jiro")
    assert replay.status_code == 410 and replay.json()["error"]["code"] == "invite_exhausted"


async def test_join_with_an_organisation_account_keeps_its_address(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    token = await invite_token(client, root_token, max_uses=5)
    ticket = (await google_ticket(client, google))["ticket"]  # taro@example.ac.jp
    joined = await join(client, token, ticket)
    assert joined.status_code == 201, joined.text
    assert joined.json()["user"]["email"] == "taro@example.ac.jp"
    # The same address cannot make a second account (that account signs in with it).
    taken = (await google_ticket(client, google, subject="google-sub-2"))["ticket"]
    second = await join(client, token, taken, username="taro2")
    assert second.status_code == 409 and second.json()["error"]["code"] == "email_taken"


async def test_an_account_linked_elsewhere_joins_nothing(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    token = await invite_token(client, root_token, max_uses=5)
    first = (await google_ticket(client, google, **personal()))["ticket"]
    assert (await join(client, token, first)).status_code == 201
    second = (await google_ticket(client, google, **personal()))["ticket"]
    again = await join(client, token, second, username="other")
    assert again.status_code == 409 and again.json()["error"]["code"] == "identity_in_use"
    assert "taro" not in again.text  # whose it is stays unsaid


async def test_claim_tickets_need_their_verifier_platform_and_one_use(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    token = await invite_token(client, root_token, max_uses=5)
    stolen = (await google_ticket(client, google, **personal()))["ticket"]
    # Someone who read the ticket from the custom scheme has no verifier: spent, refused.
    wrong = await join(client, token, stolen, verifier=OTHER_VERIFIER)
    assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "invalid_ticket"
    right = await join(client, token, stolen)
    assert right.status_code == 401  # one try per ticket
    other_platform = (await google_ticket(client, google, **personal()))["ticket"]
    moved = await join(client, token, other_platform, platform="android")
    assert moved.status_code == 401
    # A login ticket is no claim.
    login = await google_ticket(client, google, purpose="login")
    assert login == {"sso_error": "not_registered"}
    # Expired.
    late = (await google_ticket(client, google, **personal()))["ticket"]
    await db.execute(update(SsoTicket).values(expires_at=utcnow() - timedelta(seconds=1)))
    await db.commit()
    assert (await join(client, token, late)).status_code == 401
    assert (await db.execute(select(User).where(User.username == "taro"))).first() is None


async def test_joining_needs_exactly_one_way(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    configure(app)
    _, root_token = await admin(db, client)
    token = await invite_token(client, root_token)
    base = {"username": "taro", "display_name": "太郎", "device": {"platform": "ios"}}
    neither = await client.post(f"/api/v1/invites/{token}/accept", json=base)
    assert neither.status_code == 422
    both = await client.post(
        f"/api/v1/invites/{token}/accept",
        json={**base, "password": PASSWORD, "sso": sso("t" * 43)},
    )
    assert both.status_code == 422


async def test_a_guest_invite_makes_a_guest(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    lobby = (
        await client.post("/api/v1/channels", json={"name": "lobby"}, headers=bearer(root_token))
    ).json()
    saved = await client.patch(
        "/api/v1/admin/workspace-settings",
        json={"default_channel_ids": [lobby["id"]]},
        headers=bearer(root_token),
    )
    assert saved.status_code == 200, saved.text
    token = await invite_token(client, root_token, role="guest")
    ticket = (await google_ticket(client, google, **personal()))["ticket"]
    joined = await join(client, token, ticket)
    assert joined.status_code == 201, joined.text
    assert joined.json()["user"]["role"] == "guest"
    rows = await db.execute(
        select(ChannelMember).where(ChannelMember.user_id == uuid.UUID(joined.json()["user"]["id"]))
    )
    assert rows.scalars().all() == []  # no default channels for a guest


async def test_personal_accounts_cannot_join_while_they_are_off(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    token = await invite_token(client, root_token)
    ticket = (await google_ticket(client, google, **personal()))["ticket"]
    configure(app, sso_google_personal_accounts="off")
    refused = await join(client, token, ticket)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "domain_not_allowed"


# --- 「ログイン方法」 and the re-authentication window (§5.7) --------------------------------


async def test_link_and_unlink_with_the_window(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    taro = await make_user(db, "taro", password=PASSWORD)
    access = await password_login(client, "taro", platform="web")
    listed = (await client.get(METHODS, headers=bearer(access))).json()
    assert listed["password"] == {"set": True, "totp": False} and listed["identities"] == []
    assert listed["reauth_until"] is not None  # the sign-in itself proved who this is

    ticket = (await google_ticket(client, google, platform="web", **personal()))["sso_ticket"]
    linked = await client.post(IDENTITIES, json=sso(ticket), headers=bearer(access))
    assert linked.status_code == 201, linked.text
    [identity] = linked.json()["identities"]
    assert identity["provider"] == "google" and identity["kind"] == "personal"
    assert identity["usable"] is True and identity["subject"] is None  # Apple's only
    texts = await dm_texts(db, taro.id)
    assert len(texts) == 1 and "`taro.yamada@gmail.com`" in texts[0] and "ブラウザ版" in texts[0]
    assert (await audit_rows(db, "auth.identity_linked"))[-1].details["via"] == "settings"

    # Ten minutes later the window has closed: unlinking asks to prove who this is first.
    await age_sessions(db)
    closed = await client.delete(f"{IDENTITIES}/{identity['id']}", headers=bearer(access))
    assert closed.status_code == 403
    assert closed.json()["error"]["code"] == "reauth_required"
    assert closed.json()["error"]["details"]["methods"] == ["password", "google"]
    wrong = await client.post(
        "/api/v1/auth/reauth", json={"password": "nope"}, headers=bearer(access)
    )
    assert wrong.status_code == 422 and wrong.json()["error"]["code"] == "invalid_password"
    again = await client.post(
        "/api/v1/auth/reauth", json={"password": PASSWORD}, headers=bearer(access)
    )
    assert again.status_code == 200 and again.json()["reauth_until"]
    gone = await client.delete(f"{IDENTITIES}/{identity['id']}", headers=bearer(access))
    assert gone.status_code == 204, gone.text
    assert (await db.execute(select(UserIdentity))).scalars().all() == []
    assert (await audit_rows(db, "auth.identity_unlinked"))[-1].details == {
        "provider": "google",
        "kind": "personal",
        "email": "taro.yamada@gmail.com",
    }
    assert len(await dm_texts(db, taro.id)) == 2


async def test_reauth_with_a_linked_account_only(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    token = await invite_token(client, root_token)
    joined = await join(
        client, token, (await google_ticket(client, google, **personal()))["ticket"]
    )
    access = joined.json()["access_token"]
    await age_sessions(db)
    # Someone else's Google account proves nothing about this person.
    other = (await google_ticket(client, google, **personal(subject="someone-else")))["ticket"]
    refused = await client.post(
        "/api/v1/auth/reauth", json={"sso": sso(other)}, headers=bearer(access)
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "identity_not_linked"
    # A wrong verifier is 422 too (a 401 would sign the app out).
    mine = (await google_ticket(client, google, **personal()))["ticket"]
    bad = await client.post(
        "/api/v1/auth/reauth", json={"sso": sso(mine, OTHER_VERIFIER)}, headers=bearer(access)
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_ticket"
    # A claim made before personal accounts were switched off proves nothing any more.
    mine = (await google_ticket(client, google, **personal()))["ticket"]
    configure(app, sso_google_personal_accounts="off")
    off = await client.post("/api/v1/auth/reauth", json={"sso": sso(mine)}, headers=bearer(access))
    assert off.status_code == 403 and off.json()["error"]["code"] == "domain_not_allowed"
    google = configure(app)
    mine = (await google_ticket(client, google, **personal()))["ticket"]
    ok = await client.post("/api/v1/auth/reauth", json={"sso": sso(mine)}, headers=bearer(access))
    assert ok.status_code == 200, ok.text
    # Without a password, the person sets one inside the window (other sessions stay).
    set_pw = await client.put(
        "/api/v1/users/me/password", json={"new_password": "a-new-password"}, headers=bearer(access)
    )
    assert set_pw.status_code == 204
    assert await audit_rows(db, "auth.password_set")
    await age_sessions(db)
    late = await client.put(
        "/api/v1/users/me/password",
        json={"current_password": "a-new-password", "new_password": "another-password"},
        headers=bearer(access),
    )
    assert late.status_code == 204  # with a password: the current password as always


async def test_setting_a_password_outside_the_window_is_refused(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    token = await invite_token(client, root_token)
    joined = await join(
        client, token, (await google_ticket(client, google, **personal()))["ticket"]
    )
    access = joined.json()["access_token"]
    await age_sessions(db)
    refused = await client.put(
        "/api/v1/users/me/password", json={"new_password": "a-new-password"}, headers=bearer(access)
    )
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["methods"] == ["google"]
    # A session from before 0144 (no reauth_at) has to prove it too.
    await db.execute(update(UserSession).values(reauth_at=None))
    await db.commit()
    listed = (await client.get(METHODS, headers=bearer(access))).json()
    assert listed["reauth_until"] is None


async def test_the_last_sign_in_method_stays(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    token = await invite_token(client, root_token)
    joined = await join(
        client, token, (await google_ticket(client, google, **personal()))["ticket"]
    )
    access = joined.json()["access_token"]
    [identity] = (await client.get(METHODS, headers=bearer(access))).json()["identities"]
    last = await client.delete(f"{IDENTITIES}/{identity['id']}", headers=bearer(access))
    assert last.status_code == 409 and last.json()["error"]["code"] == "last_sign_in_method"
    other = uuid.uuid4()
    missing = await client.delete(f"{IDENTITIES}/{other}", headers=bearer(access))
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "identity_not_found"


async def test_remove_the_password_only_with_another_usable_method(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    taro = await make_user(db, "taro", password=PASSWORD)
    access = await password_login(client, "taro", platform="web")
    body = {"current_password": PASSWORD}
    alone = await client.request(
        "DELETE", "/api/v1/users/me/password", json=body, headers=bearer(access)
    )
    assert alone.status_code == 409 and alone.json()["error"]["code"] == "last_sign_in_method"
    # An organisation's account whose domain is no longer allowed is not a way in.
    ticket = (await google_ticket(client, google, platform="web"))["sso_ticket"]
    assert (
        await client.post(IDENTITIES, json=sso(ticket), headers=bearer(access))
    ).status_code == 201
    configure(app, sso_google_allowed_domains="other.ac.jp")
    listed = (await client.get(METHODS, headers=bearer(access))).json()
    assert [i["usable"] for i in listed["identities"]] == [False]
    still = await client.request(
        "DELETE", "/api/v1/users/me/password", json=body, headers=bearer(access)
    )
    assert still.status_code == 409
    configure(app)
    wrong = await client.request(
        "DELETE",
        "/api/v1/users/me/password",
        json={"current_password": "nope"},
        headers=bearer(access),
    )
    assert wrong.status_code == 422 and wrong.json()["error"]["code"] == "invalid_password"
    removed = await client.request(
        "DELETE", "/api/v1/users/me/password", json=body, headers=bearer(access)
    )
    assert removed.status_code == 204, removed.text
    await db.refresh(taro)
    assert taro.password_hash is None
    assert await audit_rows(db, "auth.password_removed")
    assert any("パスワードを削除" in t for t in await dm_texts(db, taro.id))


async def test_six_external_accounts_are_too_many(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    await make_user(db, "taro", password=PASSWORD)
    access = await password_login(client, "taro", platform="web")
    for n in range(5):
        ticket = await google_ticket(client, google, platform="web", **personal(subject=f"s{n}"))
        linked = await client.post(
            IDENTITIES, json=sso(ticket["sso_ticket"]), headers=bearer(access)
        )
        assert linked.status_code == 201, linked.text
    sixth = await google_ticket(client, google, platform="web", **personal(subject="s6"))
    refused = await client.post(IDENTITIES, json=sso(sixth["sso_ticket"]), headers=bearer(access))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "too_many_identities"


async def test_linking_someone_elses_account_is_refused(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    token = await invite_token(client, root_token)
    await join(client, token, (await google_ticket(client, google, **personal()))["ticket"])
    await make_user(db, "jiro", password=PASSWORD)
    access = await password_login(client, "jiro", platform="web")
    ticket = (await google_ticket(client, google, platform="web", **personal()))["sso_ticket"]
    refused = await client.post(IDENTITIES, json=sso(ticket), headers=bearer(access))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "identity_in_use"
    # A wrong ticket inside a session is 422, never a 401 that would sign the app out.
    bad = await client.post(IDENTITIES, json=sso("x" * 43), headers=bearer(access))
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_ticket"


async def test_disabled_people_and_revoked_sessions(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    token = await invite_token(client, root_token)
    joined = await join(
        client, token, (await google_ticket(client, google, **personal()))["ticket"]
    )
    user_id = joined.json()["user"]["id"]
    access = joined.json()["access_token"]
    off = await client.patch(
        f"/api/v1/admin/users/{user_id}", json={"deactivated": True}, headers=bearer(root_token)
    )
    assert off.status_code == 200
    back = await google_ticket(client, google, purpose="login", **personal())
    assert back == {"sso_error": "account_disabled"}
    assert (await client.get(METHODS, headers=bearer(access))).status_code == 401
    reauth = await client.post(
        "/api/v1/auth/reauth", json={"password": "x"}, headers=bearer(access)
    )
    assert reauth.status_code == 401


# --- the administrator (§5.8) -----------------------------------------------------------------


async def test_admins_see_and_remove_sign_in_methods(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    root, root_token = await admin(db, client)
    await make_user(db, "boss", role="manager", password=PASSWORD)
    manager_token = await password_login(client, "boss", platform="desktop")
    token = await invite_token(client, root_token)
    joined = await join(
        client, token, (await google_ticket(client, google, **personal()))["ticket"]
    )
    taro_id = joined.json()["user"]["id"]

    rows = {
        u["username"]: u
        for u in (await client.get("/api/v1/admin/users", headers=bearer(root_token))).json()
    }
    assert rows["taro"]["sign_in_methods"] == ["google_personal"] and rows["taro"]["can_sign_in"]
    assert rows["root"]["sign_in_methods"] == ["password"]
    managers = (await client.get("/api/v1/admin/users", headers=bearer(manager_token))).json()
    assert all(u["sign_in_methods"] is None and u["can_sign_in"] is None for u in managers)

    viewed = await client.get(
        f"/api/v1/admin/users/{taro_id}/sign-in-methods", headers=bearer(root_token)
    )
    assert viewed.status_code == 200
    [identity] = viewed.json()["identities"]
    assert viewed.json()["reauth_until"] is None and identity["subject"] is None
    forbidden = await client.get(
        f"/api/v1/admin/users/{taro_id}/sign-in-methods", headers=bearer(manager_token)
    )
    assert forbidden.status_code == 403
    removed = await client.delete(
        f"/api/v1/admin/users/{taro_id}/identities/{identity['id']}", headers=bearer(root_token)
    )
    assert removed.status_code == 204  # even the last one
    assert (await audit_rows(db, "admin.identity_removed"))[-1].actor_id == root.id
    assert any("管理者" in t for t in await dm_texts(db, uuid.UUID(taro_id)))
    rows = {
        u["username"]: u
        for u in (await client.get("/api/v1/admin/users", headers=bearer(root_token))).json()
    }
    assert rows["taro"]["sign_in_methods"] == [] and rows["taro"]["can_sign_in"] is False


# --- recovery links (§5.6) ----------------------------------------------------------------------


async def test_a_recovery_link_sets_a_password(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    configure(app)
    _, root_token = await admin(db, client)
    await make_user(db, "boss", role="manager", password=PASSWORD)
    manager_token = await password_login(client, "boss", platform="desktop")
    grad = await make_user(db, "grad")
    grad.password_hash = None
    await db.commit()
    url = f"/api/v1/admin/users/{grad.id}/recovery-invite"
    assert (await client.post(url, json={}, headers=bearer(manager_token))).status_code == 403
    first = await client.post(url, json={}, headers=bearer(root_token))
    assert first.status_code == 201, first.text
    assert first.json()["invite"]["kind"] == "recover"
    assert first.json()["invite"]["target_user_id"] == str(grad.id)
    second = await client.post(url, json={"expires_in_hours": 24}, headers=bearer(root_token))
    token = second.json()["token"]
    old = await client.get(f"/api/v1/invites/{first.json()['token']}")
    assert old.status_code == 410  # the newer link replaced it
    preview = (await client.get(f"/api/v1/invites/{token}")).json()
    assert preview["kind"] == "recover" and preview["account"] == {
        "username": "grad",
        "display_name": "Grad",
    }
    # A recovery link makes no account, and a join link recovers none.
    accept = await client.post(
        f"/api/v1/invites/{token}/accept",
        json={
            "username": "x-user",
            "display_name": "X",
            "password": PASSWORD,
            "device": {"platform": "ios"},
        },
    )
    assert accept.status_code == 409 and accept.json()["error"]["code"] == "invite_kind_mismatch"
    join_token = await invite_token(client, root_token)
    wrong = await client.post(
        f"/api/v1/invites/{join_token}/recover",
        json={"password": PASSWORD, "device": {"platform": "ios"}},
    )
    assert wrong.status_code == 409

    recovered = await client.post(
        f"/api/v1/invites/{token}/recover",
        json={"password": "my-new-password", "device": {"platform": "android"}},
    )
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["user"]["id"] == str(grad.id)
    assert recovered.json()["user"]["has_password"] is True
    assert recovered.json()["user"]["must_change_password"] is False
    assert (await audit_rows(db, "auth.recovered"))[-1].details["method"] == "password"
    assert await audit_rows(db, "admin.recovery_invite_created")
    assert any("復帰リンク" in t for t in await dm_texts(db, grad.id))
    replay = await client.post(
        f"/api/v1/invites/{token}/recover",
        json={"password": "my-new-password", "device": {"platform": "android"}},
    )
    assert replay.status_code == 410
    listed = (await client.get("/api/v1/admin/invites", headers=bearer(root_token))).json()
    assert {i["kind"] for i in listed} == {"join", "recover"}


async def test_a_recovery_link_links_an_account_and_drops_a_temporary_password(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    grad = await make_user(db, "grad", password="temporary-pass", must_change_password=True)
    issued = await client.post(
        f"/api/v1/admin/users/{grad.id}/recovery-invite", json={}, headers=bearer(root_token)
    )
    token = issued.json()["token"]
    ticket = (await google_ticket(client, google, platform="android", **personal()))["ticket"]
    recovered = await client.post(
        f"/api/v1/invites/{token}/recover",
        json={"sso": sso(ticket), "device": {"platform": "android"}},
    )
    assert recovered.status_code == 200, recovered.text
    user = recovered.json()["user"]
    assert user["has_password"] is False and user["must_change_password"] is False
    identity = (await db.execute(select(UserIdentity))).scalar_one()
    assert identity.user_id == grad.id and identity.linked_via == "recovery"
    session = await db.get(UserSession, uuid.UUID(recovered.json()["session_id"]))
    assert session is not None and session.auth_method == "google"


async def test_recovery_links_of_disabled_or_anonymized_people(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    configure(app)
    _, root_token = await admin(db, client)
    grad = await make_user(db, "grad")
    url = f"/api/v1/admin/users/{grad.id}/recovery-invite"
    token = (await client.post(url, json={}, headers=bearer(root_token))).json()["token"]
    await client.patch(
        f"/api/v1/admin/users/{grad.id}", json={"deactivated": True}, headers=bearer(root_token)
    )
    # Deactivating revoked it: it does not come back if the account is reactivated.
    gone = await client.get(f"/api/v1/invites/{token}")
    assert gone.status_code == 410 and gone.json()["error"]["code"] == "invite_revoked"
    # A link made while the account is deactivated cannot be used until it is active again.
    token = (await client.post(url, json={}, headers=bearer(root_token))).json()["token"]
    preview = await client.get(f"/api/v1/invites/{token}")
    assert preview.status_code == 403 and preview.json()["error"]["code"] == "account_disabled"
    used = await client.post(
        f"/api/v1/invites/{token}/recover",
        json={"password": "my-new-password", "device": {"platform": "ios"}},
    )
    assert used.status_code == 403
    # Anonymizing revokes the person's recovery links.
    grad_id = grad.id
    await client.post(f"/api/v1/admin/users/{grad_id}/anonymize", headers=bearer(root_token))
    db.expire_all()
    invites = (await db.execute(select(Invite).where(Invite.target_user_id == grad_id))).scalars()
    assert all(invite.revoked_at is not None for invite in invites.all())


async def test_a_recovery_link_dies_with_its_issuers_rights(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    configure(app)
    _, root_token = await admin(db, client)
    second = await make_user(db, "second", role="admin", password=PASSWORD)
    second_token = await password_login(client, "second", platform="desktop")
    grad = await make_user(db, "grad")
    issued = await client.post(
        f"/api/v1/admin/users/{grad.id}/recovery-invite", json={}, headers=bearer(second_token)
    )
    token = issued.json()["token"]
    # The administrator who made it is a member now: the link no longer works.
    demoted = await client.patch(
        f"/api/v1/admin/users/{second.id}", json={"role": "member"}, headers=bearer(root_token)
    )
    assert demoted.status_code == 200, demoted.text
    preview = await client.get(f"/api/v1/invites/{token}")
    assert preview.status_code == 410 and preview.json()["error"]["code"] == "invite_revoked"
    used = await client.post(
        f"/api/v1/invites/{token}/recover",
        json={"password": "my-new-password", "device": {"platform": "ios"}},
    )
    assert used.status_code == 410
    # Making a new link audits the one it replaces.
    await client.post(
        f"/api/v1/admin/users/{grad.id}/recovery-invite", json={}, headers=bearer(root_token)
    )
    revoked = await audit_rows(db, "admin.invite_revoked")
    assert revoked and revoked[-1].details == {"replaced": True}


# --- the rollover's reminder (§5.8) -----------------------------------------------------------


async def test_rollover_names_graduates_who_sign_in_only_with_the_university(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    token = await invite_token(client, root_token, max_uses=5)
    org = await join(
        client, token, (await google_ticket(client, google))["ticket"], username="mtwo"
    )
    mixed = await join(
        client,
        token,
        (await google_ticket(client, google, subject="sub-2", email="hana@example.ac.jp"))[
            "ticket"
        ],
        username="dthree",
    )
    mtwo, dthree = org.json()["user"]["id"], mixed.json()["user"]["id"]
    # dthree also has a personal account: graduation leaves a way in.
    ticket = (await google_ticket(client, google, **personal()))["ticket"]
    await client.post(IDENTITIES, json=sso(ticket), headers=bearer(mixed.json()["access_token"]))
    for user_id, grade in ((mtwo, "M2"), (dthree, "D3")):
        line = await client.put(
            f"/api/v1/lab/roster/{user_id}",
            json={"affiliation": "student", "grade": grade},
            headers=bearer(root_token),
        )
        assert line.status_code == 200, line.text
    preview = await client.post(
        "/api/v1/lab/rollover/preview", json={"academic_year": 2026}, headers=bearer(root_token)
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["graduates_org_only"] == [mtwo]
    flags = {i["user_id"]: i["org_google_only"] for i in preview.json()["items"]}
    assert flags == {mtwo: True, dthree: False}
    sent = await client.post(
        "/api/v1/lab/rollover/sign-in-reminder",
        json={"user_ids": [mtwo, dthree]},
        headers=bearer(root_token),
    )
    assert sent.json() == {"sent": 1, "skipped": 1}
    texts = await dm_texts(db, uuid.UUID(mtwo))
    assert len(texts) == 1 and "卒業" in texts[0] and "個人の Google" in texts[0]
    assert all("卒業" not in t for t in await dm_texts(db, uuid.UUID(dthree)))
