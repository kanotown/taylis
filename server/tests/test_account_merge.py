"""M242 (docs/SIGN_IN.md §16): an administrator merges a new account that joined with an invite
link (the source, A) into the same person's old account (the target, B). The preview, every
condition of §16.4, and each thing §16.5 moves; then signing in with A's methods reaches B."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.events.models import OutboxEvent
from app.modules.attachments.models import Attachment
from app.modules.auth.models import UserSession
from app.modules.channels.models import Channel, ChannelMember
from app.modules.channels.service import dm_key_for
from app.modules.groups.models import UserGroupMember
from app.modules.messages.models import Message, MessageAck, PollVote, Reaction
from app.modules.reads.models import ReadState
from app.modules.sso.models import UserIdentity
from app.modules.threads.models import ThreadFollow
from app.modules.totp.models import UserTotp
from app.modules.users.models import User
from tests.helpers import make_user
from tests.sign_in_helpers import (
    PASSWORD,
    FakeOIDC,
    bearer,
    configure,
    dm_texts,
    google_ticket,
    invite_token,
    password_login,
    personal,
)
from tests.test_sign_in import EXCHANGE, admin, audit_rows, join, sso

A_PASSWORD = "a-brand-new-password"


def preview_url(source_id: uuid.UUID, target_id: uuid.UUID) -> str:
    return f"/api/v1/admin/users/{source_id}/merge-preview?target_id={target_id}"


def merge_url(source_id: uuid.UUID) -> str:
    return f"/api/v1/admin/users/{source_id}/merge"


def code(response: Any) -> str:
    return str(response.json()["error"]["code"])


async def post(
    client: AsyncClient, token: str, channel_id: str | uuid.UUID, body: str, **extra: Any
) -> dict[str, Any]:
    sent = await client.post(
        f"/api/v1/channels/{channel_id}/messages",
        json={"client_msg_id": str(uuid.uuid4()), "body": body, **extra},
        headers=bearer(token),
    )
    assert sent.status_code in (200, 201), sent.text
    return dict(sent.json())


async def channel(client: AsyncClient, token: str, name: str, **extra: Any) -> str:
    made = await client.post(
        "/api/v1/channels", json={"name": name, **extra}, headers=bearer(token)
    )
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


async def add(client: AsyncClient, token: str, channel_id: str, user_id: uuid.UUID) -> None:
    added = await client.post(
        f"/api/v1/channels/{channel_id}/members",
        json={"user_id": str(user_id)},
        headers=bearer(token),
    )
    assert added.status_code == 200, added.text


async def dm(client: AsyncClient, token: str, *user_ids: uuid.UUID) -> str:
    made = await client.post(
        "/api/v1/dms", json={"user_ids": [str(u) for u in user_ids]}, headers=bearer(token)
    )
    assert made.status_code in (200, 201), made.text
    return str(made.json()["id"])


async def join_with_google(
    client: AsyncClient,
    google: FakeOIDC,
    token: str,
    *,
    username: str = "taro",
    subject: str = "gmail-sub-1",
) -> tuple[uuid.UUID, str]:
    ticket = (await google_ticket(client, google, **personal(subject=subject)))["ticket"]
    joined = await join(client, token, ticket, username=username)
    assert joined.status_code == 201, joined.text
    return uuid.UUID(joined.json()["user"]["id"]), str(joined.json()["access_token"])


async def join_with_password(
    client: AsyncClient, token: str, *, username: str = "taro"
) -> tuple[uuid.UUID, str]:
    joined = await client.post(
        f"/api/v1/invites/{token}/accept",
        json={
            "username": username,
            "display_name": "山田 太郎",
            "password": A_PASSWORD,
            "device": {"platform": "android"},
        },
    )
    assert joined.status_code == 201, joined.text
    return uuid.UUID(joined.json()["user"]["id"]), str(joined.json()["access_token"])


async def old_account(db: AsyncSession, username: str = "yamada", **fields: Any) -> User:
    """An account imported long ago (B): made a year before, with a password for the test to
    post as it (cleared later where it matters)."""
    user = await make_user(db, username, password=PASSWORD)
    user.created_at = utcnow() - timedelta(days=400)
    for name, value in fields.items():
        setattr(user, name, value)
    await db.commit()
    return user


async def age(db: AsyncSession, user_id: uuid.UUID, days: int = 60) -> None:
    """Nobody used the account for `days` days (sign-in, app, sessions)."""
    then = utcnow() - timedelta(days=days)
    await db.execute(
        update(User).where(User.id == user_id).values(last_login_at=then, last_active_at=then)
    )
    await db.execute(
        update(UserSession).where(UserSession.user_id == user_id).values(last_used_at=then)
    )
    await db.commit()


async def outbox(db: AsyncSession, event_type: str) -> list[OutboxEvent]:
    rows = await db.execute(
        select(OutboxEvent).where(OutboxEvent.event_type == event_type).order_by(OutboxEvent.id)
    )
    return list(rows.scalars().all())


async def outbox_count(db: AsyncSession) -> int:
    return int((await db.execute(select(func.count()).select_from(OutboxEvent))).scalar_one())


async def members(db: AsyncSession, channel_id: str | uuid.UUID) -> set[uuid.UUID]:
    rows = await db.execute(
        select(ChannelMember.user_id).where(ChannelMember.channel_id == uuid.UUID(str(channel_id)))
    )
    return set(rows.scalars().all())


async def read_seq(db: AsyncSession, user_id: uuid.UUID, channel_id: str) -> int | None:
    row = await db.get(ReadState, (user_id, uuid.UUID(channel_id)))
    return row.last_read_seq if row is not None else None


# --- the big picture --------------------------------------------------------------------------


@dataclass
class World:
    google: FakeOIDC
    root: User
    root_token: str
    b: User
    b_token: str
    a_id: uuid.UUID
    a_token: str
    carol: User
    carol_token: str
    dave: User
    general: str  # both are in it
    lab: str  # only B
    club: str  # only A (added by root, after B's time)
    dm_dave: str  # A and Dave: moves
    dm_carol_a: str  # A and Carol, while B and Carol have one: stays
    dm_carol_b: str
    dm_ab: str  # A and B: stays
    msgs: dict[str, dict[str, Any]]


async def world(app: FastAPI, client: AsyncClient, db: AsyncSession) -> World:
    google = configure(app)
    root, root_token = await admin(db, client)
    carol = await make_user(db, "carol", password=PASSWORD)
    dave = await make_user(db, "dave", password=PASSWORD)
    carol_token = await password_login(client, "carol")
    b = await old_account(db)
    b_token = await password_login(client, "yamada")
    general = await channel(client, root_token, "general")
    lab = await channel(client, root_token, "lab", type="private")
    club = await channel(client, root_token, "club")
    for c in (general, lab):
        await add(client, root_token, c, b.id)
    for c in (general, club):
        await add(client, root_token, c, carol.id)
    msgs: dict[str, dict[str, Any]] = {}
    msgs["b_general"] = await post(client, b_token, general, "昔の投稿")
    msgs["carol"] = await post(client, carol_token, general, "質問です", ack_requested=True)
    msgs["carol_poll"] = await post(
        client,
        carol_token,
        general,
        "",
        poll={"question": "どちらにする", "options": ["A", "B"]},
    )
    ok = await client.put(
        f"/api/v1/messages/{msgs['carol']['id']}/reactions/👍", headers=bearer(b_token)
    )
    assert ok.status_code in (200, 201), ok.text
    assert (
        await client.put(f"/api/v1/messages/{msgs['carol']['id']}/ack", headers=bearer(b_token))
    ).status_code in (200, 201)
    assert (
        await client.put(
            f"/api/v1/messages/{msgs['carol_poll']['id']}/poll/votes/0", headers=bearer(b_token)
        )
    ).status_code in (200, 201)
    dm_carol_b = await dm(client, b_token, carol.id)
    await post(client, b_token, dm_carol_b, "久しぶり")

    # The person joins again with an invite link and their personal Google account.
    token = await invite_token(client, root_token, channel_ids=[general], max_uses=20)
    a_id, a_token = await join_with_google(client, google, token)
    await add(client, root_token, club, a_id)
    msgs["a_general"] = await post(client, a_token, general, "戻ってきました")
    msgs["a_club"] = await post(client, a_token, club, "club の投稿")
    for _ in range(2):  # the club goes on after A read it
        await post(client, carol_token, club, "続き")
    msgs["a_reply"] = await post(
        client, a_token, general, "スレッドの返事", parent_id=msgs["carol"]["id"]
    )
    msgs["mention"] = await post(client, carol_token, general, f"<@{a_id}> おかえり")
    for emoji in ("👍", "🎉"):
        reacted = await client.put(
            f"/api/v1/messages/{msgs['carol']['id']}/reactions/{emoji}", headers=bearer(a_token)
        )
        assert reacted.status_code in (200, 201), reacted.text
    assert (
        await client.put(f"/api/v1/messages/{msgs['carol']['id']}/ack", headers=bearer(a_token))
    ).status_code in (200, 201)
    assert (
        await client.put(
            f"/api/v1/messages/{msgs['carol_poll']['id']}/poll/votes/1", headers=bearer(a_token)
        )
    ).status_code in (200, 201)
    pinned = await client.put(
        f"/api/v1/messages/{msgs['b_general']['id']}/pin", headers=bearer(a_token)
    )
    assert pinned.status_code in (200, 201), pinned.text
    dm_dave = await dm(client, a_token, dave.id)
    msgs["a_dm_dave"] = await post(client, a_token, dm_dave, "デイブさんへ")
    dm_carol_a = await dm(client, a_token, carol.id)
    msgs["a_dm_carol"] = await post(client, a_token, dm_carol_a, "キャロルさんへ")
    dm_ab = await dm(client, a_token, b.id)
    await age(db, b.id)
    return World(
        google=google,
        root=root,
        root_token=root_token,
        b=b,
        b_token=b_token,
        a_id=a_id,
        a_token=a_token,
        carol=carol,
        carol_token=carol_token,
        dave=dave,
        general=general,
        lab=lab,
        club=club,
        dm_dave=dm_dave,
        dm_carol_a=dm_carol_a,
        dm_carol_b=dm_carol_b,
        dm_ab=dm_ab,
        msgs=msgs,
    )


async def test_the_preview_counts_and_writes_nothing(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    w = await world(app, client, db)
    events_before = await outbox_count(db)
    shown = await client.get(preview_url(w.a_id, w.b.id), headers=bearer(w.root_token))
    assert shown.status_code == 200, shown.text
    body = shown.json()
    assert body["source"]["id"] == str(w.a_id) and body["source"]["joined_by_invite"] is True
    assert body["target"]["id"] == str(w.b.id) and body["target"]["joined_by_invite"] is False
    assert body["target"]["sign_in_methods"] == ["password"]
    assert body["role_after"] == "member"
    assert body["sign_in_methods"] == ["google_personal"]
    assert body["password_moves"] is False
    assert body["channels_joined"] == [{"id": w.club, "name": "club"}]
    assert body["channels_left"] == []
    assert (body["dms_moved"], body["dms_kept"]) == (1, 2)
    assert body["messages"] == 4  # general, club, the reply, the DM to Dave
    assert body["reactions"] == 1  # 🎉 (B has its own 👍 there)

    db.expunge_all()  # fresh rows; the objects above keep their ids
    a = await db.get(User, w.a_id)
    assert a is not None and a.is_active and a.username == "taro"
    identity = (await db.execute(select(UserIdentity))).scalar_one()
    assert identity.user_id == w.a_id
    assert await outbox_count(db) == events_before
    assert await audit_rows(db, "admin.user_merged") == []


async def test_a_merge_moves_everything_to_the_old_account(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    w = await world(app, client, db)
    a_read_club = await read_seq(db, w.a_id, w.club)
    general_before = await read_seq(db, w.a_id, w.general)
    b_session = (
        await db.execute(select(UserSession).where(UserSession.user_id == w.b.id))
    ).scalar_one()
    group = await client.post(
        "/api/v1/admin/groups",
        json={"name": "returners", "member_ids": [str(w.a_id), str(w.carol.id)]},
        headers=bearer(w.root_token),
    )
    assert group.status_code == 201, group.text
    events_before = await outbox_count(db)

    merged = await client.post(
        merge_url(w.a_id), json={"target_id": str(w.b.id)}, headers=bearer(w.root_token)
    )
    assert merged.status_code == 200, merged.text
    out = merged.json()
    assert out["id"] == str(w.b.id) and out["username"] == "yamada"
    assert out["role"] == "member" and out["deactivated_at"] is None
    assert out["sign_in_methods"] == ["password", "google_personal"]

    db.expunge_all()  # fresh rows; the objects above keep their ids
    # The new account is gone (anonymized) and its sessions with it.
    a = await db.get(User, w.a_id)
    assert a is not None and a.username.startswith("deleted-") and not a.is_active
    assert (await client.get("/api/v1/users/me", headers=bearer(w.a_token))).status_code == 401
    a_sessions = (
        await db.execute(select(UserSession).where(UserSession.user_id == w.a_id))
    ).scalars()
    assert {s.revoke_reason for s in a_sessions.all()} == {"anonymized"}
    # The old account's sessions end too (someone may have kept one).
    ended = await db.get(UserSession, b_session.id)
    assert ended is not None
    assert ended.revoked_at is not None and ended.revoke_reason == "merged"

    # Sign-in methods: the Google account is B's; B keeps its own password (A had none).
    identity = (await db.execute(select(UserIdentity))).scalar_one()
    assert identity.user_id == w.b.id
    b = await db.get(User, w.b.id)
    assert b is not None and b.password_hash is not None

    # Channels: B is in A's club, reading from where A was; A left; B keeps lab.
    assert await members(db, w.club) == {w.root.id, w.carol.id, w.b.id}
    assert await read_seq(db, w.b.id, w.club) == a_read_club
    club = await db.get(Channel, uuid.UUID(w.club))
    assert club is not None and a_read_club is not None and a_read_club < club.last_seq
    assert w.b.id in await members(db, w.general) and w.a_id not in await members(db, w.general)
    assert general_before is not None
    assert (await read_seq(db, w.b.id, w.general) or 0) >= general_before
    assert w.b.id in await members(db, w.lab)

    # DMs: the one with Dave is B's now; the one with Carol (B has its own) and A-B stay.
    dave_dm = await db.get(Channel, uuid.UUID(w.dm_dave))
    assert dave_dm is not None and dave_dm.dm_key == dm_key_for([w.b.id, w.dave.id])
    assert await members(db, w.dm_dave) == {w.b.id, w.dave.id}
    assert await members(db, w.dm_carol_a) == {w.a_id, w.carol.id}
    assert await members(db, w.dm_ab) == {w.a_id, w.b.id}

    # Messages: A's posts are B's (not in the kept DM); the mention names B.
    async def message(key: str) -> Message:
        found = await db.get(Message, uuid.UUID(w.msgs[key]["id"]))
        assert found is not None
        return found

    for key in ("a_general", "a_club", "a_reply", "a_dm_dave"):
        assert (await message(key)).sender_id == w.b.id, key
    assert (await message("a_dm_carol")).sender_id == w.a_id
    mention = await message("mention")
    assert mention.body == f"<@{w.b.id}> おかえり"
    assert mention.mentioned_user_ids == [w.b.id]
    assert mention.edited_at is None
    parent = await message("carol")
    assert parent.reply_user_ids == [w.b.id]
    assert (await message("b_general")).pinned_by == w.b.id

    # Reactions, acknowledgements and poll votes: B's own stay, A's duplicates go.
    reactions = await db.execute(
        select(Reaction.user_id, Reaction.emoji).where(
            Reaction.message_id == uuid.UUID(w.msgs["carol"]["id"])
        )
    )
    assert sorted(reactions.all()) == sorted([(w.b.id, "👍"), (w.b.id, "🎉")])
    acks = await db.execute(
        select(MessageAck.user_id).where(MessageAck.message_id == uuid.UUID(w.msgs["carol"]["id"]))
    )
    assert list(acks.scalars().all()) == [w.b.id]
    votes = await db.execute(
        select(PollVote.user_id, PollVote.option_index).where(
            PollVote.message_id == uuid.UUID(w.msgs["carol_poll"]["id"])
        )
    )
    assert votes.all() == [(w.b.id, 0)]  # a single-choice poll keeps B's one answer
    follows = await db.execute(
        select(ThreadFollow.user_id).where(
            ThreadFollow.parent_id == uuid.UUID(w.msgs["carol"]["id"])
        )
    )
    assert w.b.id in set(follows.scalars().all())
    in_group = await db.execute(
        select(UserGroupMember.user_id).where(
            UserGroupMember.group_id == uuid.UUID(group.json()["id"])
        )
    )
    assert set(in_group.scalars().all()) == {w.b.id, w.carol.id}

    # Events: message.updated for each changed message, B's user.updated, A's deactivation.
    new = [e for e in await outbox(db, "message.updated") if e.id > events_before]
    updated = {e.payload["message"]["id"] for e in new}
    for key in ("a_general", "a_club", "a_reply", "a_dm_dave", "mention", "carol", "carol_poll"):
        assert w.msgs[key]["id"] in updated, key
    assert w.msgs["a_dm_carol"]["id"] not in updated
    changes = {e.payload["message"]["id"]: e.payload["change"] for e in new}
    assert changes[w.msgs["mention"]["id"]] == "body"
    assert changes[w.msgs["carol_poll"]["id"]] == "poll"
    b_updates = [
        e
        for e in await outbox(db, "user.updated")
        if e.id > events_before and e.payload["user"]["id"] == str(w.b.id)
    ]
    assert b_updates
    deactivated = await outbox(db, "user.deactivated")
    assert any(e.payload["user"]["id"] == str(w.a_id) for e in deactivated)
    added = [e for e in await outbox(db, "channel.member_added") if e.id > events_before]
    assert {(e.payload["channel_id"], e.payload["user_id"]) for e in added} >= {
        (w.club, str(w.b.id)),
        (w.dm_dave, str(w.b.id)),
    }
    removed = [e for e in await outbox(db, "channel.member_removed") if e.id > events_before]
    assert (w.club, str(w.a_id)) in {
        (e.payload["channel_id"], e.payload["user_id"]) for e in removed
    }

    # The audit and the person's notice.
    row = (await audit_rows(db, "admin.user_merged"))[-1]
    assert row.actor_id == w.root.id and row.target_id == str(w.b.id)
    assert row.details == {
        "source_id": str(w.a_id),
        "identities": [{"provider": "google", "kind": "personal"}],
        "password": False,
        "channels_joined": [w.club],
        "channels_left": [],
        "dms_moved": 1,
        "dms_kept": 2,
        "messages": 4,
        "reactions": 1,
    }
    away = (await audit_rows(db, "admin.user_merged_away"))[-1]
    assert away.target_id == str(w.a_id)
    texts = await dm_texts(db, w.b.id)
    assert any("@taro" in t and "まとめました" in t and "taro.yamada@gmail.com" in t for t in texts)

    # The next Google sign-in is B.
    back = await google_ticket(client, w.google, purpose="login", **personal())
    tokens = await client.post(
        EXCHANGE, json={**sso(back["ticket"]), "device": {"platform": "ios"}}
    )
    assert tokens.status_code == 200, tokens.text
    assert tokens.json()["user"]["id"] == str(w.b.id)
    assert tokens.json()["user"]["username"] == "yamada"


async def test_join_lines_name_the_old_account(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    configure(app)
    _, root_token = await admin(db, client)
    await db.execute(text("UPDATE workspace_settings SET show_membership_messages = true"))
    await db.commit()
    b = await old_account(db)
    hall = await channel(client, root_token, "hall")
    token = await invite_token(client, root_token)
    a_id, a_token = await join_with_password(client, token)
    joined = await client.post(f"/api/v1/channels/{hall}/join", headers=bearer(a_token))
    assert joined.status_code == 200, joined.text
    club = await channel(client, root_token, "club")
    await add(client, root_token, club, a_id)
    await age(db, b.id)
    merged = await client.post(
        merge_url(a_id), json={"target_id": str(b.id)}, headers=bearer(root_token)
    )
    assert merged.status_code == 200, merged.text
    db.expunge_all()  # fresh rows; the objects above keep their ids
    lines = (
        await db.execute(select(Message).where(Message.type == "system").order_by(Message.seq))
    ).scalars()
    events: dict[tuple[uuid.UUID, str], dict[str, Any]] = {}
    for line in lines.all():
        assert line.system_event is not None
        events[(line.sender_id, line.system_event["kind"])] = line.system_event
    joined_line = events[(b.id, "member_joined")]
    assert joined_line["actor_id"] == str(b.id) and joined_line["user_ids"] == [str(b.id)]
    added_line = next(e for (_, kind), e in events.items() if kind == "members_added")
    assert added_line["user_ids"] == [str(b.id)]
    # The merge itself writes no join or leave line.
    count = (
        await db.execute(
            select(func.count()).select_from(Message).where(Message.channel_id == uuid.UUID(club))
        )
    ).scalar_one()
    assert count == 1


# --- sign-in methods ------------------------------------------------------------------------------


async def test_a_password_and_second_factor_move_as_a_pair(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db, must_change_password=True)
    db.add(UserTotp(user_id=b.id, secret=b"b-secret", recovery_hashes=[], enabled_at=utcnow()))
    await db.commit()
    token = await invite_token(client, root_token)
    a_id, _ = await join_with_password(client, token)
    db.add(UserTotp(user_id=a_id, secret=b"a-secret", recovery_hashes=[], enabled_at=utcnow()))
    await db.commit()
    await age(db, b.id)
    shown = await client.get(preview_url(a_id, b.id), headers=bearer(root_token))
    assert shown.json()["password_moves"] is True
    assert shown.json()["sign_in_methods"] == ["password"]
    merged = await client.post(
        merge_url(a_id), json={"target_id": str(b.id)}, headers=bearer(root_token)
    )
    assert merged.status_code == 200, merged.text
    assert merged.json()["must_change_password"] is False
    assert merged.json()["totp_enabled"] is True
    db.expunge_all()  # fresh rows; the objects above keep their ids
    secret = (await db.execute(select(UserTotp.secret).where(UserTotp.user_id == b.id))).scalar()
    assert secret == b"a-secret"
    # B's old password no longer works; A's signs in as B (with the second factor).
    old = await client.post(
        "/api/v1/auth/login",
        json={"username": "yamada", "password": PASSWORD, "device": {"platform": "ios"}},
    )
    assert old.status_code == 401
    new = await client.post(
        "/api/v1/auth/login",
        json={"username": "yamada", "password": A_PASSWORD, "device": {"platform": "ios"}},
    )
    assert new.status_code == 401 and code(new) == "totp_required"
    assert (await audit_rows(db, "admin.user_merged"))[-1].details["password"] is True
    texts = await dm_texts(db, b.id)
    assert any("パスワード" in t and "@taro" in t for t in texts)


async def test_without_a_password_the_old_one_and_its_second_factor_stay(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db)
    db.add(UserTotp(user_id=b.id, secret=b"b-secret", recovery_hashes=[], enabled_at=utcnow()))
    await db.commit()
    token = await invite_token(client, root_token)
    a_id, _ = await join_with_google(client, google, token)
    await age(db, b.id)
    merged = await client.post(
        merge_url(a_id), json={"target_id": str(b.id)}, headers=bearer(root_token)
    )
    assert merged.status_code == 200, merged.text
    db.expunge_all()  # fresh rows; the objects above keep their ids
    secret = (await db.execute(select(UserTotp.secret).where(UserTotp.user_id == b.id))).scalar()
    assert secret == b"b-secret"
    login = await client.post(
        "/api/v1/auth/login",
        json={"username": "yamada", "password": PASSWORD, "device": {"platform": "ios"}},
    )
    assert login.status_code == 401 and code(login) == "totp_required"


async def test_the_old_accounts_recovery_links_are_revoked(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db, password_hash=None)
    link = await client.post(
        f"/api/v1/admin/users/{b.id}/recovery-invite", json={}, headers=bearer(root_token)
    )
    assert link.status_code == 201, link.text
    token = await invite_token(client, root_token)
    a_id, _ = await join_with_google(client, google, token)
    merged = await client.post(
        merge_url(a_id), json={"target_id": str(b.id)}, headers=bearer(root_token)
    )
    assert merged.status_code == 200, merged.text
    gone = await client.get(f"/api/v1/invites/{link.json()['token']}")
    assert gone.status_code == 410


# --- roles and channels ---------------------------------------------------------------------------


async def test_a_guest_leaves_the_old_accounts_channels_but_keeps_its_times(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db)
    b_token = await password_login(client, "yamada")
    times = await client.post("/api/v1/times", headers=bearer(b_token))
    assert times.status_code in (200, 201), times.text
    times_id = times.json()["id"]
    lab = await channel(client, root_token, "lab", type="private")
    general = await channel(client, root_token, "general")
    alumni = await channel(client, root_token, "alumni")
    for c in (lab, general):
        await add(client, root_token, c, b.id)
    b_dm = await dm(client, b_token, (await make_user(db, "eve")).id)
    deactivated = await client.patch(
        f"/api/v1/admin/users/{b.id}", json={"deactivated": True}, headers=bearer(root_token)
    )
    assert deactivated.status_code == 200
    token = await invite_token(client, root_token, role="guest", channel_ids=[alumni])
    a_id, _ = await join_with_google(client, google, token)
    await age(db, b.id)

    shown = await client.get(preview_url(a_id, b.id), headers=bearer(root_token))
    assert shown.status_code == 200, shown.text
    assert shown.json()["role_after"] == "guest"
    assert shown.json()["channels_joined"] == [{"id": alumni, "name": "alumni"}]
    assert sorted(c["name"] for c in shown.json()["channels_left"]) == ["general", "lab"]

    merged = await client.post(
        merge_url(a_id), json={"target_id": str(b.id)}, headers=bearer(root_token)
    )
    assert merged.status_code == 200, merged.text
    assert merged.json()["role"] == "guest" and merged.json()["deactivated_at"] is None
    db.expunge_all()  # fresh rows; the objects above keep their ids
    assert b.id in await members(db, alumni)
    assert b.id in await members(db, times_id)
    assert b.id in await members(db, b_dm)  # DMs stay
    for c in (lab, general):
        assert b.id not in await members(db, c)
    row = (await audit_rows(db, "admin.user_merged"))[-1]
    assert sorted(row.details["channels_left"]) == sorted([lab, general])


async def test_an_owner_stays_an_owner(app: FastAPI, client: AsyncClient, db: AsyncSession) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db)
    token = await invite_token(client, root_token)
    a_id, a_token = await join_with_google(client, google, token)
    mine = await channel(client, a_token, "taro-project")  # A made it: its owner
    await age(db, b.id)
    merged = await client.post(
        merge_url(a_id), json={"target_id": str(b.id)}, headers=bearer(root_token)
    )
    assert merged.status_code == 200, merged.text
    db.expunge_all()  # fresh rows; the objects above keep their ids
    membership = await db.get(ChannelMember, (uuid.UUID(mine), b.id))
    assert membership is not None and membership.role == "owner"
    assert await members(db, mine) == {b.id}


async def test_the_role_comes_from_the_invite(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db, role="guest")
    token = await invite_token(client, root_token, role="manager")
    a_id, _ = await join_with_google(client, google, token)
    await age(db, b.id)
    merged = await client.post(
        merge_url(a_id), json={"target_id": str(b.id)}, headers=bearer(root_token)
    )
    assert merged.status_code == 200 and merged.json()["role"] == "manager"


async def test_a_dm_made_meanwhile_stays(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    """The plan said it moves; a DM with the same people made before the merge keeps it."""
    google = configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db)
    b_token = await password_login(client, "yamada")
    frank = await make_user(db, "frank")
    token = await invite_token(client, root_token)
    a_id, a_token = await join_with_google(client, google, token)
    a_dm = await dm(client, a_token, frank.id)
    shown = await client.get(preview_url(a_id, b.id), headers=bearer(root_token))
    assert shown.status_code == 409  # B was used just now
    await dm(client, b_token, frank.id)
    await age(db, b.id)
    shown = await client.get(preview_url(a_id, b.id), headers=bearer(root_token))
    assert (shown.json()["dms_moved"], shown.json()["dms_kept"]) == (0, 1)
    merged = await client.post(
        merge_url(a_id), json={"target_id": str(b.id)}, headers=bearer(root_token)
    )
    assert merged.status_code == 200, merged.text
    db.expunge_all()  # fresh rows; the objects above keep their ids
    assert await members(db, a_dm) == {a_id, frank.id}


async def test_files_of_posts_name_the_old_account(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db)
    general = await channel(client, root_token, "general")
    token = await invite_token(client, root_token, channel_ids=[general])
    a_id, a_token = await join_with_google(client, google, token)
    sent = await post(client, a_token, general, "ファイル")
    file = Attachment(
        uploader_id=a_id,
        message_id=uuid.UUID(sent["id"]),
        channel_id=uuid.UUID(general),
        status="attached",
        filename="a.txt",
        content_type="text/plain",
        size_bytes=3,
        storage_key=f"attachments/{uuid.uuid4()}",
    )
    db.add(file)
    await db.commit()
    await age(db, b.id)
    merged = await client.post(
        merge_url(a_id), json={"target_id": str(b.id)}, headers=bearer(root_token)
    )
    assert merged.status_code == 200, merged.text
    db.expunge_all()  # fresh rows; the objects above keep their ids
    moved = await db.get(Attachment, file.id)
    assert moved is not None and moved.uploader_id == b.id


# --- conditions (§16.4) ---------------------------------------------------------------------------


async def test_pairs_that_cannot_merge(app: FastAPI, client: AsyncClient, db: AsyncSession) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db)
    token = await invite_token(client, root_token, max_uses=10)
    a_id, _ = await join_with_google(client, google, token)
    bot = await old_account(db, "hook-bot", role="bot")
    other_admin = await old_account(db, "boss", role="admin")
    newer = await make_user(db, "newer")
    erased = await old_account(db, "deleted-0123456789ab", deactivated_at=utcnow())
    await age(db, b.id)
    for target in (a_id, bot.id, other_admin.id, newer.id, erased.id):
        shown = await client.get(preview_url(a_id, target), headers=bearer(root_token))
        assert shown.status_code == 409 and code(shown) == "merge_invalid_pair", target
        done = await client.post(
            merge_url(a_id), json={"target_id": str(target)}, headers=bearer(root_token)
        )
        assert done.status_code == 409 and code(done) == "merge_invalid_pair", target
    missing = await client.get(preview_url(a_id, uuid.uuid4()), headers=bearer(root_token))
    assert missing.status_code == 404 and code(missing) == "user_not_found"
    # A deactivated new account is not merged (activate it first).
    off = await client.patch(
        f"/api/v1/admin/users/{a_id}", json={"deactivated": True}, headers=bearer(root_token)
    )
    assert off.status_code == 200
    shown = await client.get(preview_url(a_id, b.id), headers=bearer(root_token))
    assert shown.status_code == 409 and code(shown) == "merge_invalid_pair"


async def test_only_accounts_made_by_a_join_link_merge(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db)
    made = await make_user(db, "made-by-admin")
    await age(db, b.id)
    shown = await client.get(preview_url(made.id, b.id), headers=bearer(root_token))
    assert shown.status_code == 409 and code(shown) == "merge_source_not_invited"
    # An account that came back with a recovery link was not made by an invite either.
    link = await client.post(
        f"/api/v1/admin/users/{made.id}/recovery-invite", json={}, headers=bearer(root_token)
    )
    recovered = await client.post(
        f"/api/v1/invites/{link.json()['token']}/recover",
        json={"password": "made-by-admin-password", "device": {"platform": "ios"}},
    )
    assert recovered.status_code == 200, recovered.text
    shown = await client.get(preview_url(made.id, b.id), headers=bearer(root_token))
    assert shown.status_code == 409 and code(shown) == "merge_source_not_invited"
    done = await client.post(
        merge_url(made.id), json={"target_id": str(b.id)}, headers=bearer(root_token)
    )
    assert done.status_code == 409 and code(done) == "merge_source_not_invited"


async def test_an_old_account_in_use_is_not_merged_into(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db)
    await password_login(client, "yamada")
    token = await invite_token(client, root_token)
    a_id, _ = await join_with_google(client, google, token)
    url = preview_url(a_id, b.id)

    async def answer() -> str:
        shown = await client.get(url, headers=bearer(root_token))
        return "ok" if shown.status_code == 200 else code(shown)

    assert await answer() == "merge_target_in_use"  # signed in just now
    await age(db, b.id)
    assert await answer() == "ok"
    recent = utcnow() - timedelta(days=29)
    for column in ("last_login_at", "last_active_at"):
        await age(db, b.id)
        await db.execute(update(User).where(User.id == b.id).values({column: recent}))
        await db.commit()
        assert await answer() == "merge_target_in_use", column
    # A session still used lately counts, a revoked one does not.
    await age(db, b.id)
    await db.execute(
        update(UserSession).where(UserSession.user_id == b.id).values(last_used_at=recent)
    )
    await db.commit()
    assert await answer() == "merge_target_in_use"
    await db.execute(
        update(UserSession).where(UserSession.user_id == b.id).values(revoked_at=utcnow())
    )
    await db.commit()
    assert await answer() == "ok"
    done = await client.post(
        merge_url(a_id), json={"target_id": str(b.id)}, headers=bearer(root_token)
    )
    assert done.status_code == 200, done.text


async def test_at_most_five_external_accounts_after_a_merge(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db)
    for n in range(5):
        db.add(
            UserIdentity(
                user_id=b.id,
                provider="google",
                subject=f"old-{n}",
                kind="personal",
                linked_via="settings",
            )
        )
    await db.commit()
    token = await invite_token(client, root_token)
    a_id, _ = await join_with_google(client, google, token)
    await age(db, b.id)
    shown = await client.get(preview_url(a_id, b.id), headers=bearer(root_token))
    assert shown.status_code == 409 and code(shown) == "too_many_identities"
    assert shown.json()["error"]["details"] == {"max": 5}


async def test_administrators_never_merge_their_own_account(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    b = await old_account(db)
    token = await invite_token(client, root_token)
    a_id, _ = await join_with_google(client, google, token)
    await age(db, b.id)
    a = await db.get(User, a_id)
    assert a is not None
    for actor in (a, b):
        actor.role = "admin"  # only as the request's actor (not committed)
        as_user(actor)
        shown = await client.get(preview_url(a_id, b.id))
        assert shown.status_code == 409 and code(shown) == "cannot_modify_self"
        done = await client.post(merge_url(a_id), json={"target_id": str(b.id)})
        assert done.status_code == 409 and code(done) == "cannot_modify_self"
    await db.rollback()


async def test_managers_cannot_merge(app: FastAPI, client: AsyncClient, db: AsyncSession) -> None:
    google = configure(app)
    _, root_token = await admin(db, client)
    await make_user(db, "boss", role="manager", password=PASSWORD)
    manager_token = await password_login(client, "boss", platform="desktop")
    b = await old_account(db)
    token = await invite_token(client, root_token)
    a_id, _ = await join_with_google(client, google, token)
    await age(db, b.id)
    shown = await client.get(preview_url(a_id, b.id), headers=bearer(manager_token))
    assert shown.status_code == 403 and code(shown) == "admin_required"
    done = await client.post(
        merge_url(a_id), json={"target_id": str(b.id)}, headers=bearer(manager_token)
    )
    assert done.status_code == 403 and code(done) == "admin_required"
    # Nor do they see who joined with an invite link (as with the sign-in methods).
    listed = (await client.get("/api/v1/admin/users", headers=bearer(manager_token))).json()
    assert {row["joined_by_invite"] for row in listed} == {None}


async def test_the_administrators_list_says_who_joined_with_an_invite(
    app: FastAPI, client: AsyncClient, db: AsyncSession
) -> None:
    google = configure(app)
    root, root_token = await admin(db, client)
    b = await old_account(db, password_hash=None)
    token = await invite_token(client, root_token)
    a_id, _ = await join_with_google(client, google, token)
    link = await client.post(
        f"/api/v1/admin/users/{b.id}/recovery-invite", json={}, headers=bearer(root_token)
    )
    recovered = await client.post(
        f"/api/v1/invites/{link.json()['token']}/recover",
        json={"password": "yamada-new-password", "device": {"platform": "ios"}},
    )
    assert recovered.status_code == 200, recovered.text
    listed = (await client.get("/api/v1/admin/users", headers=bearer(root_token))).json()
    invited = {row["id"]: row["joined_by_invite"] for row in listed}
    assert invited[str(a_id)] is True
    assert invited[str(b.id)] is False  # a recovery link brought it back; it made nothing
    assert invited[str(root.id)] is False
