"""Channels, memberships and DM resolution (DATA_MODEL.md §3, SECURITY.md §3.2)."""

import hashlib
import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, bad_request, conflict, forbidden, not_found
from app.core.roles import ensure_capability, has_capability, roles_with
from app.core.time import utcnow
from app.events.envelope import Audience
from app.events.models import OutboxEvent
from app.events.outbox import AudienceType, write_outbox
from app.modules.audit import service as audit
from app.modules.channels import events
from app.modules.channels import repository as repo
from app.modules.channels.models import Channel, ChannelMember
from app.modules.channels.schemas import (
    ChannelCreate,
    ChannelMergeOut,
    ChannelOut,
    ChannelReadStateOut,
    ChannelUpdate,
    MemberOut,
    MembershipOut,
)
from app.modules.lending import access as lending_access
from app.modules.moderation import blocks
from app.modules.reads import service as reads
from app.modules.reads.schemas import ReadMark, ReadStateOut
from app.modules.reservations import access as reservation_access
from app.modules.users import events as user_events
from app.modules.users.models import User
from app.modules.workspace import service as workspace

MAX_DM_MEMBERS = 9


async def load_users(db: AsyncSession, user_ids: list[uuid.UUID]) -> list[User]:
    """Resolve users referenced by membership / DM requests.

    Read-only access to the users table is an explicit exception to the module rule
    (ARCHITECTURE.md §5).
    """
    unique_ids = list(dict.fromkeys(user_ids))
    if not unique_ids:
        return []
    result = await db.execute(select(User).where(User.id.in_(unique_ids)))
    users = list(result.scalars().all())
    if len(users) != len(unique_ids):
        raise not_found("user_not_found", "User not found")
    return users


def _membership_out(membership: ChannelMember | None) -> MembershipOut | None:
    if membership is None:
        return None
    return MembershipOut(role=membership.role, joined_at=membership.joined_at)


def to_channel_out(
    channel: Channel,
    membership: ChannelMember | None,
    dm_user_ids: list[uuid.UUID] | None,
    member_count: int | None = None,
) -> ChannelOut:
    return ChannelOut(
        id=channel.id,
        type=channel.type,  # type: ignore[arg-type]
        name=channel.name,
        topic=channel.topic,
        purpose=channel.purpose,
        archived=channel.is_archived,
        created_by=channel.created_by,
        last_seq=channel.last_seq,
        last_message_at=channel.last_message_at,
        created_at=channel.created_at,
        updated_at=channel.updated_at,
        membership=_membership_out(membership),
        dm_user_ids=dm_user_ids,
        posting_policy=channel.posting_policy,  # type: ignore[arg-type]
        times_owner_id=channel.times_owner_id,
        files_to_drive=channel.files_to_drive,
        guest_joinable=guest_open(channel),
        merged_into_id=channel.merged_into_id,
        member_count=member_count
        if member_count is not None
        else (len(dm_user_ids) if dm_user_ids else None),
    )


def to_member_out(member: ChannelMember) -> MemberOut:
    return MemberOut(user_id=member.user_id, role=member.role, joined_at=member.joined_at)


def dm_key_for(user_ids: list[uuid.UUID]) -> str:
    return hashlib.sha256(",".join(str(i) for i in sorted(user_ids)).encode()).hexdigest()


# --- events -----------------------------------------------------------------------------------


# user.* events carry profiles: guests get only those of people they share a channel with (M13e).
USER_EVENTS = ("user.created", "user.updated", "user.deactivated")
GROUP_UPDATED = "group.updated"  # member lists: not for guests
ROSTER_UPDATED = "roster.updated"  # the lab roster (M23): not for guests either
# 在室状況 (M140, docs/PRESENCE.md §4): who is in the room is not for guests.
ATTENDANCE_EVENTS = ("attendance.updated", "attendance.config_updated")
ACTIONS_UPDATED = "actions.updated"  # 操作ボタン (M143): guests never press
RESERVATION_NOTICE = "reservation.notice"  # re-checked at delivery (review v0.1.37 #2)
LENDING_NOTICE = "lending.notice"  # likewise (M169: a keepers' notice names others' loans)


async def _user_event_audience(db: AsyncSession, subject: uuid.UUID) -> list[uuid.UUID]:
    audience = await repo.non_guest_user_ids(db)
    for guest_id in await repo.guest_user_ids(db):
        if guest_id == subject or subject in await shared_member_ids(db, guest_id):
            audience.append(guest_id)
    return audience


async def visible_user_ids(db: AsyncSession, actor: User) -> set[uuid.UUID] | None:
    """Whom the actor may see: everyone (None), or for a guest the people sharing a channel."""
    return await shared_member_ids(db, actor.id) if actor.is_guest else None


async def resolve_event_audience(db: AsyncSession, event: OutboxEvent) -> Audience:
    """Injected into the OutboxRelay: turns an outbox row's audience into user / session ids."""
    if event.audience_type == "all":
        # A public channel appearing or changing visibility (M15b): not for guests (M13e).
        if event.event_type in (
            events.CHANNEL_CREATED,
            events.CHANNEL_UPDATED,
            GROUP_UPDATED,
            ROSTER_UPDATED,
            *ATTENDANCE_EVENTS,
            ACTIONS_UPDATED,
        ):
            ids = await repo.non_guest_user_ids(db)
            if (
                event.event_type == events.CHANNEL_UPDATED
                and event.channel_id is not None
                and (event.payload.get("channel") or {}).get("type") == "private"
            ):
                # The bare event of a channel made private (update_channel): its members got
                # the full one and must not drop the channel on this one.
                members = await repo.member_ids_for_channels(db, [event.channel_id])
                ids = [uid for uid in ids if uid not in set(members.get(event.channel_id, []))]
            return Audience(kind="users", ids=tuple(ids))
        if event.event_type in USER_EVENTS:
            subject = uuid.UUID(str(event.payload["user"]["id"]))
            return Audience(kind="users", ids=tuple(await _user_event_audience(db, subject)))
        return Audience(kind="all")
    if event.audience_type == "user" and event.audience_id is not None:
        if event.event_type == RESERVATION_NOTICE and not await reservation_access.may_deliver(
            db, uuid.UUID(str(event.payload["item_id"])), event.audience_id
        ):
            # An operator's to-do (names, addresses) queued for someone who can no longer
            # operate the pool: not sent (review v0.1.37 #2).
            return Audience(kind="users", ids=())
        if event.event_type == LENDING_NOTICE and not await lending_access.may_deliver(
            db, uuid.UUID(str(event.payload["item_id"])), event.audience_id
        ):
            # A keepers' notice for someone who no longer keeps the equipment, or a reminder made
            # moot by a return or an extension before the relay ran (LENDING.md §8.3).
            return Audience(kind="users", ids=())
        return Audience(kind="users", ids=(event.audience_id,))
    if event.audience_type == "session" and event.audience_id is not None:
        return Audience(kind="sessions", ids=(event.audience_id,))
    if event.audience_type == "channel" and event.channel_id is not None:
        members = await repo.member_ids_for_channels(db, [event.channel_id])
        return Audience(kind="users", ids=tuple(members.get(event.channel_id, [])))
    raise ValueError(f"unresolvable audience {event.audience_type!r} for event {event.id}")


async def _emit_channel(
    db: AsyncSession,
    event_type: str,
    channel: Channel,
    *,
    audience_type: AudienceType,
    audience_id: uuid.UUID | None = None,
    bare: bool = False,
    read_position: int | None = None,
) -> None:
    """`bare`: the event for people outside a channel that just became private, without the
    topic, purpose, member count or member list (empty, so the clients drop the channel).
    `read_position` (M246): to someone just added, their read position (the channel's newest
    seq before the line that added them): the clients take `read_state` as their position, so
    the line, their one unread row, gets the 「新着メッセージ」 line above it, not the history."""
    member_ids = (await repo.member_ids_for_channels(db, [channel.id])).get(channel.id, [])
    if bare:
        out = to_channel_out(channel, None, None, None).model_copy(
            update={"topic": None, "purpose": None}
        )
        data = events.ChannelEventData(channel=out, member_ids=[])
    else:
        read = (
            None
            if read_position is None
            else ReadStateOut(
                last_read_seq=read_position, unread_count=0, mention_count=0, first_unread_at=None
            )
        )
        data = events.ChannelEventData(
            channel=to_channel_out(
                channel, None, member_ids if channel.is_dm else None, len(member_ids)
            ).model_copy(update={"read_state": read}),
            member_ids=member_ids,
        )
    await write_outbox(
        db,
        event_type=event_type,
        audience_type=audience_type,
        audience_id=audience_id,
        channel_id=channel.id,
        payload=data.model_dump(mode="json"),
    )


async def announce_created_in_tx(db: AsyncSession, channel: Channel) -> None:
    """channel.created for a channel made outside the API (M18 import), as create_channel does."""
    await _emit_channel(
        db,
        events.CHANNEL_CREATED,
        channel,
        audience_type="all" if channel.type == "public" else "channel",
    )


async def _emit_member(
    db: AsyncSession,
    event_type: str,
    channel_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    audience_type: AudienceType,
    audience_id: uuid.UUID | None = None,
) -> None:
    data = events.ChannelMemberData(channel_id=channel_id, user_id=user_id)
    await write_outbox(
        db,
        event_type=event_type,
        audience_type=audience_type,
        audience_id=audience_id,
        channel_id=channel_id,
        payload=data.model_dump(mode="json"),
    )
    if event_type == events.CHANNEL_MEMBER_ADDED and audience_type == "channel":
        await _introduce_to_guests_in_tx(db, channel_id, user_id)


async def _introduce_to_guests_in_tx(
    db: AsyncSession, channel_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """M244: a guest holds only the profiles of the people sharing a channel with them (M13e,
    from bootstrap), so the channel's guests get the newcomer's as user.updated. (A guest who
    joins connects again instead, the router: their whole set changes.)"""
    guests = [g for g in await repo.guest_member_ids(db, channel_id) if g != user_id]
    if not guests:
        return
    (newcomer,) = await load_users(db, [user_id])
    for guest_id in guests:
        await user_events.emit_user_event(db, user_events.USER_UPDATED, newcomer, to=guest_id)


# --- join / leave lines (M88, docs/MEMBERSHIP.md §1) -------------------------------------------

# (db, channel_id, actor_id, kind, user_ids) -> the line's seq. The messages module registers it
# (channels does not depend on messages).
MembershipWriter = Callable[
    [AsyncSession, uuid.UUID, uuid.UUID, str, list[uuid.UUID]], Awaitable[int]
]
_membership_writer: MembershipWriter | None = None


def set_membership_writer(writer: MembershipWriter | None) -> None:
    global _membership_writer
    _membership_writer = writer


# M245: the merge's lines, (db, channel_id, actor_id, kind, channel_ids, user_ids) -> seq. The
# messages module registers it.
MergeWriter = Callable[
    [AsyncSession, uuid.UUID, uuid.UUID, str, list[uuid.UUID], list[uuid.UUID]], Awaitable[int]
]
_merge_writer: MergeWriter | None = None


def set_merge_writer(writer: MergeWriter | None) -> None:
    global _merge_writer
    _merge_writer = writer


# M141: POST /dms resolving an existing DM opens it again if I had closed it. The dm_closes module
# registers it (channels does not depend on dm_closes).
DmResolvedHook = Callable[[AsyncSession, User, uuid.UUID], Awaitable[None]]
_dm_resolved_hook: DmResolvedHook | None = None


def set_dm_resolved_hook(hook: DmResolvedHook | None) -> None:
    global _dm_resolved_hook
    _dm_resolved_hook = hook


async def _bot_ids(db: AsyncSession, user_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if not user_ids:
        return set()
    stmt = select(User.id).where(User.id.in_(user_ids), User.role == "bot")
    return set((await db.execute(stmt)).scalars().all())


async def announce_membership_in_tx(
    db: AsyncSession,
    channel: Channel,
    actor_id: uuid.UUID,
    kind: str,
    user_ids: list[uuid.UUID],
) -> int | None:
    """A join / leave line in a public or private channel, unless 「参加・退出の表示」 is off. Not
    in DMs or archived channels, never about bots (webhooks, recurring posts, the AI) nor by
    them. Returns its seq (None when nothing was written); the caller commits."""
    if _membership_writer is None or channel.type not in ("public", "private"):
        return None
    if channel.is_archived:
        return None
    bots = await _bot_ids(db, [actor_id, *user_ids])
    subjects = [uid for uid in dict.fromkeys(user_ids) if uid not in bots]
    if actor_id in bots or not subjects:
        return None
    if not (await workspace.settings(db)).show_membership_messages:
        return None
    seq = await _membership_writer(db, channel.id, actor_id, kind, subjects)
    await db.refresh(
        channel, ["last_seq"]
    )  # the answer (a join's ChannelOut) carries the line's seq
    return seq


async def _joined_in_tx(
    db: AsyncSession, channel: Channel, actor_id: uuid.UUID, user_ids: list[uuid.UUID]
) -> None:
    """After memberships were added: the line (joined when the actor is the one who came, added
    otherwise). Someone who joined is read past their own line; the people someone else added
    stay read up to just before it, so the line is their one unread row (M246, SYNC_PROTOCOL.md
    §10.1 12.: the channel shows up bold, no badge number)."""
    kind = "member_joined" if user_ids == [actor_id] else "members_added"
    seq = await announce_membership_in_tx(db, channel, actor_id, kind, user_ids)
    if seq is not None:
        for user_id in user_ids:
            position = seq if user_id == actor_id else seq - 1
            await reads.initialize_in_tx(db, user_id, channel.id, position)


# --- access checks ----------------------------------------------------------------------------


def require_not_guest(actor: User) -> None:
    """M13e: guests neither create channels nor add members, and browse and join only the
    channels open to them (guest_open, M244)."""
    if actor.is_guest:
        raise forbidden("guest_restricted", "Guests cannot do this")


def guest_open(channel: Channel) -> bool:
    """M244 (SECURITY.md §3.1): a public channel, not a times, that administrators or managers
    opened to guests: guests find it in their browser and join it themselves (they read it only
    once in: no preview, since its people are not theirs to see before)."""
    return channel.guest_joinable and channel.type == "public" and channel.times_owner_id is None


async def guest_ids(db: AsyncSession) -> list[uuid.UUID]:
    """The active guests (M244: their devices connect again when a channel opens to them)."""
    return await repo.guest_user_ids(db)


async def is_guest(db: AsyncSession, user_id: uuid.UUID) -> bool:
    return (await db.execute(select(User.role).where(User.id == user_id))).scalar() == "guest"


async def shared_member_ids(db: AsyncSession, user_id: uuid.UUID) -> set[uuid.UUID]:
    """Everyone who shares a channel with the user (the people a guest may see and message)."""
    rows = await repo.list_user_channels(db, user_id)
    members = await repo.member_ids_for_channels(db, [c.id for c, _ in rows])
    return {uid for ids in members.values() for uid in ids} | {user_id}


async def member_channel_ids(db: AsyncSession, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Every conversation the user belongs to, DMs included (canvases: GET /canvases)."""
    return [channel.id for channel, _ in await repo.list_user_channels(db, user_id)]


async def member_ids_of(db: AsyncSession, channel_id: uuid.UUID) -> list[uuid.UUID]:
    return (await repo.member_ids_for_channels(db, [channel_id])).get(channel_id, [])


async def manager_ids_of(db: AsyncSession, channel_id: uuid.UUID) -> set[uuid.UUID]:
    """The members who manage a channel's content: its owners and the administrators among its
    members (the calendar's editors, CALENDAR.md §3)."""
    members = await repo.list_members(db, channel_id)
    owners = {m.user_id for m in members if m.role == "owner"}
    others = [m.user_id for m in members if m.role != "owner"]
    if not others:
        return owners
    admins = await db.execute(
        select(User.id).where(User.id.in_(others), User.role.in_(roles_with("channels.moderate")))
    )
    return owners | set(admins.scalars().all())


async def find_channel(db: AsyncSession, channel_id: uuid.UUID) -> Channel | None:
    """A channel row or None, for modules that own the access decision (M12h invites)."""
    return await repo.get_channel(db, channel_id)


async def find_channel_by_name(db: AsyncSession, name: str) -> Channel | None:
    """A public or private channel by name, for M48's default channels of new SSO accounts."""
    return await repo.get_channel_by_name(db, name)


async def require_channel(db: AsyncSession, channel_id: uuid.UUID) -> Channel:
    channel = await repo.get_channel(db, channel_id)
    if channel is None:
        raise not_found("channel_not_found", "Channel not found")
    return channel


async def require_member(
    db: AsyncSession, user_id: uuid.UUID, channel_id: uuid.UUID
) -> tuple[Channel, ChannelMember]:
    """Every access to a channel's content goes through here (SECURITY.md §3.2)."""
    channel = await require_channel(db, channel_id)
    membership = await repo.get_membership(db, channel_id, user_id)
    if membership is None:
        raise forbidden("not_a_member", "You are not a member of this channel")
    return channel, membership


async def require_readable(db: AsyncSession, actor: User, channel_id: uuid.UUID) -> Channel:
    """Reading a channel's messages (SECURITY.md §3.2): its members, and in a public channel
    everyone but a guest, who could join it anyway (M27: the preview before joining, Slack).
    Writing, reactions, votes and read positions stay with the members (require_member)."""
    channel = await require_channel(db, channel_id)
    if await repo.get_membership(db, channel_id, actor.id) is not None:
        return channel
    if channel.type == "public" and not actor.is_guest:
        # M88 (docs/MEMBERSHIP.md §3): an administrator can turn the preview off; administrators
        # are no exception (they join like everyone else).
        if not await preview_allowed(db):
            raise forbidden("preview_disabled", "Join this channel to read its messages")
        return channel
    raise forbidden("not_a_member", "You are not a member of this channel")


async def preview_allowed(db: AsyncSession) -> bool:
    """M88: whether public channels can be read before joining (the workspace setting)."""
    return (await workspace.settings(db)).preview_before_join


def require_writable(channel: Channel) -> None:
    if channel.is_archived:
        raise conflict("channel_archived", "Channel is archived")


def _require_not_dm(channel: Channel) -> None:
    if channel.is_dm:
        raise conflict("dm_immutable", "Direct message channels cannot be modified")


async def _load_for_manage(
    db: AsyncSession, actor: User, channel_id: uuid.UUID
) -> tuple[Channel, ChannelMember | None]:
    """Owner, or channels.manage (docs/ROLES.md §2): administrators and managers manage public
    channels and those they belong to; only channels.manage_any (administrators) reaches a
    private channel without being a member of it (a manager is told 403 not_a_member, as any
    non-member)."""
    if has_capability(actor, "channels.manage"):
        channel = await require_channel(db, channel_id)
        membership = await repo.get_membership(db, channel_id, actor.id)
        if (
            channel.type != "public"
            and membership is None
            and not has_capability(actor, "channels.manage_any")
        ):
            raise forbidden("not_a_member", "Not a member of this channel")
        return channel, membership
    channel, membership = await require_member(db, actor.id, channel_id)
    if membership.role != "owner":
        raise forbidden("forbidden", "Channel owner or administrator required")
    return channel, membership


# --- use cases --------------------------------------------------------------------------------


async def create_channel(db: AsyncSession, actor: User, data: ChannelCreate) -> ChannelOut:
    require_not_guest(actor)
    if await repo.get_channel_by_name(db, data.name) is not None:
        raise conflict("name_taken", "A channel with this name already exists")
    channel = Channel(
        type=data.type, name=data.name, topic=data.topic, purpose=data.purpose, created_by=actor.id
    )
    membership = ChannelMember(channel_id=channel.id, user_id=actor.id, role="owner")
    try:
        db.add(channel)
        await db.flush()
        membership.channel_id = channel.id
        db.add(membership)
        await db.flush()
        await reads.initialize_in_tx(db, actor.id, channel.id, channel.last_seq)
        await _emit_channel(
            db,
            events.CHANNEL_CREATED,
            channel,
            audience_type="all" if channel.type == "public" else "channel",
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise conflict("name_taken", "A channel with this name already exists") from exc
    return await _out_with_count(db, channel, membership)


async def list_channels(db: AsyncSession, actor: User, *, include_public: bool) -> list[ChannelOut]:
    rows = await repo.list_user_channels(db, actor.id)
    dm_ids = [c.id for c, _ in rows if c.is_dm]
    members = await repo.member_ids_for_channels(db, dm_ids)
    browsable = await repo.list_public_channels_not_member(db, actor.id) if include_public else []
    if actor.is_guest:  # M13e: guests see their channels, and (M244) those open to them
        browsable = [c for c in browsable if guest_open(c)]
    counts = await repo.member_counts_for_channels(
        db, [c.id for c, _ in rows if not c.is_dm] + [c.id for c in browsable]
    )
    out = [to_channel_out(c, m, members.get(c.id), counts.get(c.id)) for c, m in rows]
    out.extend(to_channel_out(c, None, None, counts.get(c.id, 0)) for c in browsable)
    return out


async def list_public_searchable_not_member(db: AsyncSession, actor: User) -> list[ChannelOut]:
    """The public channels, archived ones too, that the message search adds to the caller's own
    (SECURITY.md §3.2: what they could read before joining, M27). Never for guests (M13e), and
    none while the preview is off (M88)."""
    if actor.is_guest or not await preview_allowed(db):
        return []
    rows = await repo.list_public_searchable_not_member(db, actor.id)
    counts = await repo.member_counts_for_channels(db, [c.id for c in rows])
    return [to_channel_out(c, None, None, counts.get(c.id, 0)) for c in rows]


async def _out_with_count(
    db: AsyncSession, channel: Channel, membership: ChannelMember | None
) -> ChannelOut:
    """A single non-DM channel with its current member count (M11h)."""
    counts = await repo.member_counts_for_channels(db, [channel.id])
    out = to_channel_out(channel, membership, None, counts.get(channel.id, 0))
    out.files_to_drive_effective = await files_to_drive_effective(db, channel)
    return out


async def files_to_drive_effective(db: AsyncSession, channel: Channel) -> bool:
    """CF1 (docs/CHANNEL_FILES.md §9): the channel's own choice, else the workspace's (a DM
    never)."""
    if channel.is_dm:
        return False
    if channel.files_to_drive is not None:
        return bool(channel.files_to_drive)
    return (await workspace.settings(db)).channel_files_to_drive


async def get_channel(db: AsyncSession, actor: User, channel_id: uuid.UUID) -> ChannelOut:
    channel = await require_channel(db, channel_id)
    membership = await repo.get_membership(db, channel_id, actor.id)
    # The same rule as reading its messages (require_readable): a guest sees nothing of a public
    # channel they are not in, not even its name and size (M13e), unless it is open to guests
    # (M244: its name, topic and size, as in their browser; still not its messages).
    if membership is None and (
        channel.type != "public" or (actor.is_guest and not guest_open(channel))
    ):
        raise forbidden("not_a_member", "You are not a member of this channel")
    dm_ids = None
    if channel.is_dm:
        dm_ids = (await repo.member_ids_for_channels(db, [channel.id])).get(channel.id)
    counts = await repo.member_counts_for_channels(db, [channel.id])
    out = to_channel_out(channel, membership, dm_ids, counts.get(channel.id, 0))
    out.files_to_drive_effective = await files_to_drive_effective(db, channel)
    return out


async def update_channel(
    db: AsyncSession, actor: User, channel_id: uuid.UUID, data: ChannelUpdate
) -> ChannelOut:
    return (await update_channel_with_reach(db, actor, channel_id, data))[0]


async def update_channel_with_reach(
    db: AsyncSession, actor: User, channel_id: uuid.UUID, data: ChannelUpdate
) -> tuple[ChannelOut, bool]:
    """PATCH /channels/{id}; True when guests' reach changed (M244: the channel was opened to
    them or closed, by its switch, by being made private or marked as a times), so the router
    has the guests' devices connect again for their browser."""
    channel, membership = await _load_for_manage(db, actor, channel_id)
    _require_not_dm(channel)
    reach_before = guest_open(channel)
    if data.guest_joinable is not None and data.guest_joinable != channel.guest_joinable:
        ensure_capability(actor, "channels.manage")  # administrators and managers (M244)
        channel.guest_joinable = data.guest_joinable
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="channel.guest_joinable",
            target_type="channel",
            target_id=channel.id,
            details={"guest_joinable": data.guest_joinable},
        )
    if data.name is not None and data.name.lower() != (channel.name or "").lower():
        if await repo.get_channel_by_name(db, data.name) is not None:
            raise conflict("name_taken", "A channel with this name already exists")
        channel.name = data.name
    if data.topic is not None:
        channel.topic = data.topic
    if data.purpose is not None:
        channel.purpose = data.purpose
    if data.posting_policy is not None:
        channel.posting_policy = data.posting_policy
    if "times_owner_id" in data.model_fields_set and data.times_owner_id != channel.times_owner_id:
        await _set_times_owner(db, actor, channel, data.times_owner_id)
    if "files_to_drive" in data.model_fields_set:
        channel.files_to_drive = data.files_to_drive  # CF1: later posts only
    converted = data.type is not None and data.type != channel.type
    if converted:
        # Making a private channel public exposes its whole history: administrators only, and (L4,
        # LAB.md J) only one who is a member, so a staff admin cannot open a students' channel.
        if data.type == "public" and not has_capability(actor, "channels.make_public"):
            raise forbidden("admin_required", "Only an administrator can make a channel public")
        if data.type == "public" and membership is None:
            raise forbidden(
                "admin_not_member", "Only an administrator who is a member can make it public"
            )
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="channel.converted",
            target_type="channel",
            target_id=channel.id,
            details={"from": channel.type, "to": data.type},
        )
        channel.type = data.type  # type: ignore[assignment]
        if channel.type != "public":  # M90: a default channel must stay public
            await workspace.drop_default_channel_in_tx(
                db, channel.id, actor.id, "channel_made_private"
            )
    if channel.guest_joinable and (channel.type != "public" or channel.times_owner_id is not None):
        if data.guest_joinable:
            raise conflict(
                "guest_joinable_invalid",
                "Only a public channel that is not a times can be open to guests",
            )
        channel.guest_joinable = False  # M244: made private or marked as a times: closed again
    if membership is None or membership.role != "owner":
        # M142 (docs/ROLES.md §6): a change made by right (channels.manage), not as an owner.
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="channel.updated",
            target_type="channel",
            target_id=channel.id,
            details=data.model_dump(exclude_unset=True, mode="json"),
        )
    channel.updated_at = utcnow()
    try:
        await db.flush()
        if converted and channel.type == "private":
            # Made private: the members get the full event; everyone else only learns that the
            # channel left their browser (a bare event without its topic or member list, since
            # those are now the members' business). resolve_event_audience keeps the members out
            # of the second one.
            await _emit_channel(db, events.CHANNEL_UPDATED, channel, audience_type="channel")
            await _emit_channel(db, events.CHANNEL_UPDATED, channel, audience_type="all", bare=True)
        else:
            # A visibility change reaches everyone (non-members gain the channel in their
            # browser); other changes only the members.
            await _emit_channel(
                db,
                events.CHANNEL_UPDATED,
                channel,
                audience_type="all" if converted else "channel",
            )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise conflict("name_taken", "A channel with this name already exists") from exc
    return await _out_with_count(db, channel, membership), guest_open(channel) != reach_before


# --- merge (M245, docs/MEMBERSHIP.md §7) --------------------------------------------------------

MERGE_MAX_SOURCES = 20


def _require_mergeable(channel: Channel, actor: User, membership: ChannelMember | None) -> None:
    """A public or private channel, not archived, not a times; a private one only for an
    administrator who is in it (as making it public, L4)."""
    if channel.is_dm or channel.times_owner_id is not None:
        raise conflict(
            "merge_not_allowed", "Only public and private channels other than a times merge"
        )
    if channel.is_archived:
        raise conflict("channel_archived", "Channel is archived")
    if channel.type == "private" and membership is None:
        raise forbidden("admin_not_member", "Only an administrator who is a member can merge it")


async def merge_channels(
    db: AsyncSession,
    actor: User,
    target_id: uuid.UUID,
    source_ids: list[uuid.UUID],
    *,
    dry_run: bool,
) -> tuple[ChannelMergeOut, list[uuid.UUID]]:
    """M245: the sources' members (guests too; not bots, not deactivated people) join the target,
    each source gets a line saying where it went and is archived with `merged_into_id` (its history
    stays there, readable and searchable), and the target a line naming them and the people who
    came. Administrators only (channels.manage_any). Returns the answer and the guests added (their
    devices connect again, the router). `dry_run`: the same answer, nothing changed."""
    ensure_capability(actor, "channels.manage_any")
    ids = list(dict.fromkeys(source_ids))
    if target_id in ids:
        raise bad_request("merge_into_itself", "A channel cannot be merged into itself")
    target = await require_channel(db, target_id)
    target_membership = await repo.get_membership(db, target.id, actor.id)
    _require_mergeable(target, actor, target_membership)
    sources: list[Channel] = []
    for source_id in ids:
        source = await require_channel(db, source_id)
        _require_mergeable(source, actor, await repo.get_membership(db, source.id, actor.id))
        sources.append(source)

    members = await repo.member_ids_for_channels(db, [target.id, *ids])
    present = set(members.get(target.id, []))
    wanted = [uid for sid in ids for uid in members.get(sid, []) if uid not in present]
    people = {person.id: person for person in await load_users(db, list(dict.fromkeys(wanted)))}
    joining = [
        uid
        for uid in dict.fromkeys(wanted)
        if (person := people.get(uid)) is not None and person.is_active and person.role != "bot"
    ]
    guests = [uid for uid in joining if people[uid].is_guest]

    def answer(added: list[uuid.UUID], dry: bool) -> ChannelMergeOut:
        return ChannelMergeOut(
            channel=to_channel_out(target, target_membership, None),
            sources=[to_channel_out(source, None, None) for source in sources],
            added_count=len(added),
            guest_count=len([uid for uid in added if uid in set(guests)]),
            dry_run=dry,
        )

    if dry_run:
        return answer(joining, True), []
    if _merge_writer is None:
        raise RuntimeError("the messages module registers the merge writer")

    actor_id = actor.id
    added: list[uuid.UUID] = []
    for user_id in joining:
        try:
            async with db.begin_nested():
                db.add(ChannelMember(channel_id=target.id, user_id=user_id, role="member"))
                await db.flush()
        except IntegrityError:
            continue  # joined meanwhile
        await _emit_member(
            db, events.CHANNEL_MEMBER_ADDED, target.id, user_id, audience_type="channel"
        )
        await _emit_channel(
            db,
            events.CHANNEL_CREATED,
            target,
            audience_type="user",
            audience_id=user_id,
            read_position=target.last_seq,
        )
        added.append(user_id)
    seq = await _merge_writer(db, target.id, actor_id, "channels_merged", ids, added)
    for user_id in added:
        # M246: read up to just before the line, which is their one unread row (§10.1 12.)
        await reads.initialize_in_tx(db, user_id, target.id, seq - 1)
    now = utcnow()
    for source in sources:
        await _merge_writer(db, source.id, actor_id, "channel_merged_into", [target.id], [])
        await db.refresh(source, ["last_seq"])
        source.merged_into_id = target.id
        source.archived_at = now
        source.updated_at = now
        await db.flush()
        await _emit_channel(db, events.CHANNEL_UPDATED, source, audience_type="channel")
        await write_outbox(
            db,
            event_type=events.CHANNEL_ARCHIVED,
            audience_type="channel",
            channel_id=source.id,
            payload=events.ChannelArchivedData(channel_id=source.id).model_dump(mode="json"),
        )
        await workspace.drop_default_channel_in_tx(db, source.id, actor_id, "channel_archived")
    await audit.record_in_tx(
        db,
        actor_id=actor_id,
        action="channel.merged",
        target_type="channel",
        target_id=target.id,
        details={"source_ids": [str(sid) for sid in ids], "added": len(added)},
    )
    target.updated_at = now
    await db.commit()
    await db.refresh(target)
    for source in sources:
        await db.refresh(source)
    counts = await repo.member_counts_for_channels(db, [target.id])
    out = answer(added, False)
    out.channel = to_channel_out(target, target_membership, None, counts.get(target.id, 0))
    out.sources = [to_channel_out(source, None, None) for source in sources]
    return out, [uid for uid in added if uid in set(guests)]


# --- times (M24, DATA_MODEL.md channels) ---------------------------------------------------------

TIMES_NAME_TRIES = 20


async def ensure_times(
    db: AsyncSession, actor: User, followers: list[uuid.UUID]
) -> tuple[ChannelOut, bool]:
    """My times, made on the first call (True) as the public channel `times-{username}` I own;
    `followers` (the supervisors on the lab roster, main.py) become members. Later calls return
    it (False)."""
    require_not_guest(actor)
    existing = await repo.get_times_of(db, actor.id)
    if existing is not None:
        membership = await repo.get_membership(db, existing.id, actor.id)
        if membership is None and not existing.is_archived:
            # I had left my own times: back in, as its owner again.
            await add_member_in_tx(db, existing, actor.id, announce=True)
            membership = await repo.get_membership(db, existing.id, actor.id)
            if membership is not None:
                membership.role = "owner"
            await db.commit()
        return await _out_with_count(db, existing, membership), False
    try:
        channel, membership = await create_times_in_tx(db, actor, followers)
        await db.commit()
    except IntegrityError:
        # Made meanwhile by another request of mine (the one-per-person index): that one it is.
        await db.rollback()
        made = await repo.get_times_of(db, actor.id)
        if made is None:
            raise
        return await _out_with_count(
            db, made, await repo.get_membership(db, made.id, actor.id)
        ), False
    return await _out_with_count(db, channel, membership), True


async def create_times_in_tx(
    db: AsyncSession, owner: User, followers: list[uuid.UUID]
) -> tuple[Channel, ChannelMember]:
    """A new times for `owner` (who has none); also an invite's preset on acceptance (L7). The
    caller commits (and handles the one-per-person index)."""
    name = await _free_times_name(db, f"times-{owner.username}")
    channel = Channel(
        type="public",
        name=name,
        purpose=f"{owner.display_name} の作業ログ",
        created_by=owner.id,
        times_owner_id=owner.id,
    )
    db.add(channel)
    await db.flush()
    membership = ChannelMember(channel_id=channel.id, user_id=owner.id, role="owner")
    db.add(membership)
    await db.flush()
    await reads.initialize_in_tx(db, owner.id, channel.id, channel.last_seq)
    await _emit_channel(db, events.CHANNEL_CREATED, channel, audience_type="all")
    for user_id in dict.fromkeys(followers):
        if user_id != owner.id:
            await add_member_in_tx(db, channel, user_id)
    return channel, membership


async def times_of(db: AsyncSession, owner_id: uuid.UUID) -> Channel | None:
    """For the lab module (L7): someone's times, archived or not."""
    return await repo.get_times_of(db, owner_id)


async def set_archived_in_tx(db: AsyncSession, channel: Channel, archived: bool) -> bool:
    """For the lab module (L7): archive a graduate's times, or undo it; the caller commits.
    False when it already was so."""
    if channel.is_archived == archived:
        return False
    channel.archived_at = utcnow() if archived else None
    channel.updated_at = utcnow()
    await db.flush()
    if archived:
        await write_outbox(
            db,
            event_type=events.CHANNEL_ARCHIVED,
            audience_type="channel",
            channel_id=channel.id,
            payload=events.ChannelArchivedData(channel_id=channel.id).model_dump(mode="json"),
        )
        await workspace.drop_default_channel_in_tx(db, channel.id, None, "channel_archived")
    else:
        await _emit_channel(db, events.CHANNEL_UPDATED, channel, audience_type="channel")
    return True


async def conversations_of(
    db: AsyncSession, user_id: uuid.UUID, *, include_dms: bool = False
) -> list[tuple[Channel, str]]:
    """For the lab module (L7) and the calendar (M51): the public and private channels someone
    belongs to, with their role in each (DMs are left alone unless asked for: tasks, L9), by
    name."""
    return await repo.channel_memberships_of(db, user_id, include_dms=include_dms)


async def _free_times_name(db: AsyncSession, base: str) -> str:
    for n in range(1, TIMES_NAME_TRIES + 1):
        name = base if n == 1 else f"{base}-{n}"
        if await repo.get_channel_by_name(db, name) is None:
            return name
    raise conflict("name_taken", "A channel with this name already exists")


def times_name_follows(name: str | None, username: str) -> bool:
    """Whether a times channel's name is still the one made from `username` (`times-{username}`,
    or `-2` … when that was taken): renamed by hand, it is the owner's choice and stays."""
    if name is None:
        return False
    base = f"times-{username}".lower()
    lowered = name.lower()
    if lowered == base:
        return True
    suffix = lowered.removeprefix(base + "-")
    return suffix != lowered and suffix.isdigit() and 2 <= int(suffix) <= TIMES_NAME_TRIES


async def rename_times_for_username_in_tx(
    db: AsyncSession, owner_id: uuid.UUID, old_username: str, new_username: str
) -> tuple[str, str] | None:
    """M96 (DATA_MODEL.md users「ユーザー名の変更」): the owner's times follows a new username when
    its name still is the one made from the old (`times_name_follows`). Returns (from, to), or None
    when there is no such times or every candidate name is taken (the name then stays, also when
    a channel took the chosen name concurrently: review v0.1.30 #7, so that the rename never
    fails on the times' name). The caller commits."""
    channel = await repo.get_times_of(db, owner_id)
    if channel is None or not times_name_follows(channel.name, old_username):
        return None
    base = f"times-{new_username}"
    for n in range(1, TIMES_NAME_TRIES + 1):
        candidate = base if n == 1 else f"{base}-{n}"
        if candidate.lower() == (channel.name or "").lower():
            return None  # already right (cannot happen with a changed username, but harmless)
        if await repo.get_channel_by_name(db, candidate) is None:
            break
    else:
        return None
    previous = channel.name or ""
    try:
        async with db.begin_nested():
            channel.name = candidate
            channel.updated_at = utcnow()
            await db.flush()
    except IntegrityError:
        return None  # created meanwhile: the times keeps its name (the savepoint is undone)
    await _emit_channel(db, events.CHANNEL_UPDATED, channel, audience_type="channel")
    return previous, candidate


async def follow_times_in_tx(db: AsyncSession, owner_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """For the lab module: a supervisor joins their student's times, if any (caller commits)."""
    channel = await repo.get_times_of(db, owner_id)
    if channel is None or channel.is_archived or user_id == owner_id:
        return False
    return await add_member_in_tx(db, channel, user_id, announce=True)


async def _set_times_owner(
    db: AsyncSession, actor: User, channel: Channel, owner_id: uuid.UUID | None
) -> None:
    """An administrator marks a channel as someone's times (a Mattermost import's, say) or unmarks
    it; the owner becomes a channel owner, so they can switch it to threads only."""
    ensure_capability(actor, "channels.manage")  # M142: managers too
    if owner_id is not None:
        owners = await load_users(db, [owner_id])
        if owners[0].is_guest:
            raise forbidden("guest_restricted", "A guest cannot have a times channel")
        other = await repo.get_times_of(db, owner_id)
        if other is not None and other.id != channel.id:
            raise conflict("times_exists", "That person already has a times channel")
        membership = await repo.get_membership(db, channel.id, owner_id)
        if membership is None:
            await add_member_in_tx(db, channel, owner_id, announce=True, actor_id=actor.id)
            membership = await repo.get_membership(db, channel.id, owner_id)
        if membership is not None and membership.role != "owner":
            membership.role = "owner"
    channel.times_owner_id = owner_id
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="channel.times_owner_set",
        target_type="channel",
        target_id=channel.id,
        details={"times_owner_id": str(owner_id) if owner_id else None},
    )


async def archive_channel(db: AsyncSession, actor: User, channel_id: uuid.UUID) -> ChannelOut:
    channel, membership = await _load_for_manage(db, actor, channel_id)
    _require_not_dm(channel)
    if not channel.is_archived:
        channel.archived_at = utcnow()
        channel.updated_at = channel.archived_at
        await db.flush()
        await write_outbox(
            db,
            event_type=events.CHANNEL_ARCHIVED,
            audience_type="channel",
            channel_id=channel.id,
            payload=events.ChannelArchivedData(channel_id=channel.id).model_dump(mode="json"),
        )
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="channel.archived",
            target_type="channel",
            target_id=channel.id,
        )
        await workspace.drop_default_channel_in_tx(db, channel.id, actor.id, "channel_archived")
        await db.commit()
    return await _out_with_count(db, channel, membership)


async def unarchive_channel(db: AsyncSession, actor: User, channel_id: uuid.UUID) -> ChannelOut:
    """M13d: the reverse of archive (owner or admin); members learn through channel.updated."""
    channel, membership = await _load_for_manage(db, actor, channel_id)
    _require_not_dm(channel)
    if channel.is_archived:
        channel.archived_at = None
        channel.merged_into_id = None  # M245: back in use, no longer 「#A に統合されました」
        channel.updated_at = utcnow()
        await db.flush()
        await _emit_channel(db, events.CHANNEL_UPDATED, channel, audience_type="channel")
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="channel.unarchived",
            target_type="channel",
            target_id=channel.id,
        )
        await db.commit()
    return await _out_with_count(db, channel, membership)


async def join_channel(db: AsyncSession, actor: User, channel_id: uuid.UUID) -> ChannelOut:
    channel = await require_channel(db, channel_id)
    if channel.type != "public":
        raise forbidden("not_a_member", "You are not a member of this channel")
    if actor.is_guest and not guest_open(channel):
        raise forbidden("guest_restricted", "Guests cannot do this")  # M13e, M244
    require_writable(channel)
    membership = await repo.get_membership(db, channel_id, actor.id)
    if membership is None:
        actor_id = actor.id  # instances expire on rollback (a lazy load would fail in async code)
        membership = ChannelMember(channel_id=channel.id, user_id=actor.id, role="member")
        await reads.initialize_in_tx(db, actor.id, channel.id, channel.last_seq)
        db.add(membership)
        try:
            await db.flush()
            await _emit_member(
                db, events.CHANNEL_MEMBER_ADDED, channel.id, actor.id, audience_type="channel"
            )
            # The joiner's other devices learn about the channel this way.
            await _emit_channel(
                db, events.CHANNEL_CREATED, channel, audience_type="user", audience_id=actor.id
            )
            await _joined_in_tx(db, channel, actor_id, [actor_id])
            await db.commit()
        except IntegrityError:
            await db.rollback()  # a concurrent join won: answer with that membership
            membership = await repo.get_membership(db, channel_id, actor_id)
            if membership is None:
                raise
            channel = await require_channel(db, channel_id)
    return await _out_with_count(db, channel, membership)


async def leave_channel(db: AsyncSession, actor: User, channel_id: uuid.UUID) -> None:
    channel, membership = await require_member(db, actor.id, channel_id)
    _require_not_dm(channel)
    await _emit_member(
        db, events.CHANNEL_MEMBER_REMOVED, channel.id, actor.id, audience_type="channel"
    )
    await _emit_member(
        db,
        events.CHANNEL_MEMBER_REMOVED,
        channel.id,
        actor.id,
        audience_type="user",
        audience_id=actor.id,
    )
    await db.delete(membership)
    await db.flush()
    await announce_membership_in_tx(db, channel, actor.id, "member_left", [actor.id])
    await db.commit()


async def list_members(db: AsyncSession, actor: User, channel_id: uuid.UUID) -> list[MemberOut]:
    await require_member(db, actor.id, channel_id)
    return [to_member_out(m) for m in await repo.list_members(db, channel_id)]


async def add_member(
    db: AsyncSession, actor: User, channel_id: uuid.UUID, target: User
) -> MemberOut:
    return (await add_members(db, actor, channel_id, [target]))[0]


async def add_members(
    db: AsyncSession, actor: User, channel_id: uuid.UUID, targets: list[User]
) -> list[MemberOut]:
    """Add people (M88: several in one action, one 「A が B、C を追加しました」 line); those
    already in are answered as they are. One MemberOut per target, in order."""
    require_not_guest(actor)
    channel, _ = await require_member(db, actor.id, channel_id)
    _require_not_dm(channel)
    require_writable(channel)
    if any(not target.is_active for target in targets):
        raise conflict("user_deactivated", "User is deactivated")
    actor_id = actor.id
    target_ids = list(dict.fromkeys(target.id for target in targets))
    added: list[uuid.UUID] = []
    for target_id in target_ids:
        if await repo.get_membership(db, channel_id, target_id) is not None:
            continue
        try:
            async with db.begin_nested():
                db.add(ChannelMember(channel_id=channel_id, user_id=target_id, role="member"))
                await db.flush()
        except IntegrityError:
            continue  # added concurrently: that membership is the answer
        await reads.initialize_in_tx(db, target_id, channel_id, channel.last_seq)
        await _emit_member(
            db, events.CHANNEL_MEMBER_ADDED, channel_id, target_id, audience_type="channel"
        )
        await _emit_channel(
            db,
            events.CHANNEL_CREATED,
            channel,
            audience_type="user",
            audience_id=target_id,
            read_position=channel.last_seq,
        )
        added.append(target_id)
    if added:
        await _joined_in_tx(db, channel, actor_id, added)
    await db.commit()
    by_id: dict[uuid.UUID, MemberOut] = {}
    for target_id in target_ids:
        membership = await repo.get_membership(db, channel_id, target_id)
        if membership is None:  # removed again in the meantime
            raise not_found("member_not_found", "User is not a member of this channel")
        by_id[target_id] = to_member_out(membership)
    return [by_id[target_id] for target_id in target_ids]


async def membership_of(
    db: AsyncSession, user_id: uuid.UUID, channel_id: uuid.UUID
) -> ChannelMember | None:
    return await repo.get_membership(db, channel_id, user_id)


async def add_member_in_tx(
    db: AsyncSession,
    channel: Channel,
    user_id: uuid.UUID,
    *,
    announce: bool = False,
    actor_id: uuid.UUID | None = None,
) -> bool:
    """Membership for a freshly created account (M12h invites); the caller commits.

    Returns False when the user already belongs to the channel. Archived channels and DMs are the
    caller's responsibility (invites drop them silently, as the invite may be older than the
    archive). `announce` (M88): the join line — 「参加しました」, or 「追加しました」 by `actor_id`.
    Off for bots' plumbing and the lab rollover (a bulk operation with its own undo).
    """
    if await repo.get_membership(db, channel.id, user_id) is not None:
        return False
    membership = ChannelMember(channel_id=channel.id, user_id=user_id, role="member")
    await reads.initialize_in_tx(db, user_id, channel.id, channel.last_seq)
    db.add(membership)
    await db.flush()
    await _emit_member(
        db, events.CHANNEL_MEMBER_ADDED, channel.id, user_id, audience_type="channel"
    )
    await _emit_channel(
        db,
        events.CHANNEL_CREATED,
        channel,
        audience_type="user",
        audience_id=user_id,
        read_position=channel.last_seq,
    )
    if announce:
        await _joined_in_tx(db, channel, actor_id or user_id, [user_id])
    return True


async def add_members_in_tx(
    db: AsyncSession, channel: Channel, actor_id: uuid.UUID, user_ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    """Several memberships at once with one 「A が B、C … を追加しました」 line (M90: the
    administrator's 「今いる人も全員入れる」); the caller commits. Returns who was added (those
    already in, or added concurrently, are skipped). Archived channels and DMs are the caller's
    responsibility."""
    added: list[uuid.UUID] = []
    for user_id in dict.fromkeys(user_ids):
        if await repo.get_membership(db, channel.id, user_id) is not None:
            continue
        try:
            async with db.begin_nested():
                db.add(ChannelMember(channel_id=channel.id, user_id=user_id, role="member"))
                await db.flush()
        except IntegrityError:
            continue
        await reads.initialize_in_tx(db, user_id, channel.id, channel.last_seq)
        await _emit_member(
            db, events.CHANNEL_MEMBER_ADDED, channel.id, user_id, audience_type="channel"
        )
        await _emit_channel(
            db,
            events.CHANNEL_CREATED,
            channel,
            audience_type="user",
            audience_id=user_id,
            read_position=channel.last_seq,
        )
        added.append(user_id)
    if added:
        await _joined_in_tx(db, channel, actor_id, added)
    return added


async def remove_member_in_tx(db: AsyncSession, channel: Channel, user_id: uuid.UUID) -> bool:
    """Drop a membership without committing (M13a webhooks); False when there was none."""
    membership = await repo.get_membership(db, channel.id, user_id)
    if membership is None:
        return False
    await _emit_member(
        db, events.CHANNEL_MEMBER_REMOVED, channel.id, user_id, audience_type="channel"
    )
    await _emit_member(
        db,
        events.CHANNEL_MEMBER_REMOVED,
        channel.id,
        user_id,
        audience_type="user",
        audience_id=user_id,
    )
    await db.delete(membership)
    await db.flush()
    return True


async def remove_member(
    db: AsyncSession, actor: User, channel_id: uuid.UUID, target_user_id: uuid.UUID
) -> None:
    channel, own = await _load_for_manage(db, actor, channel_id)
    _require_not_dm(channel)
    membership = await repo.get_membership(db, channel_id, target_user_id)
    if membership is None:
        raise not_found("member_not_found", "User is not a member of this channel")
    if target_user_id != actor.id and (own is None or own.role != "owner"):
        # M142 (docs/ROLES.md §6): removed by right (channels.manage), not as an owner.
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="channel.member_removed",
            target_type="channel",
            target_id=channel.id,
            details={"user_id": str(target_user_id)},
        )
    await _emit_member(
        db, events.CHANNEL_MEMBER_REMOVED, channel.id, target_user_id, audience_type="channel"
    )
    await _emit_member(
        db,
        events.CHANNEL_MEMBER_REMOVED,
        channel.id,
        target_user_id,
        audience_type="user",
        audience_id=target_user_id,
    )
    await db.delete(membership)
    await db.flush()
    if target_user_id == actor.id:  # an owner or admin removing themselves left
        await announce_membership_in_tx(db, channel, actor.id, "member_left", [actor.id])
    else:
        await announce_membership_in_tx(db, channel, actor.id, "member_removed", [target_user_id])
    await db.commit()


async def update_member_role(
    db: AsyncSession, actor: User, channel_id: uuid.UUID, target_user_id: uuid.UUID, role: str
) -> MemberOut:
    """L4: an owner or an administrator makes a member an owner (e.g. a teacher of #お知らせ) or
    takes it back. A channel with owners keeps at least one; guests are never owners."""
    channel, _ = await _load_for_manage(db, actor, channel_id)
    _require_not_dm(channel)
    membership = await repo.get_membership(db, channel_id, target_user_id)
    if membership is None:
        raise not_found("member_not_found", "User is not a member of this channel")
    if membership.role == role:
        return to_member_out(membership)
    if role == "owner":
        target = await db.get(User, target_user_id)
        if target is None or target.is_guest or target.role == "bot":
            raise forbidden("owner_not_allowed", "Guests and bots cannot own a channel")
    elif await repo.count_owners(db, channel_id) <= 1:
        raise conflict("last_owner", "A channel keeps at least one owner")
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="channel.member_role",
        target_type="channel",
        target_id=channel.id,
        details={"user_id": str(target_user_id), "from": membership.role, "to": role},
    )
    await set_member_role_in_tx(db, channel, target_user_id, role, membership)
    await db.commit()
    return to_member_out(membership)


async def set_member_role_in_tx(
    db: AsyncSession,
    channel: Channel,
    user_id: uuid.UUID,
    role: str,
    membership: ChannelMember | None = None,
) -> bool:
    """A member's role and channel.member_updated (also a rollover's undo, L7); the caller
    commits."""
    membership = membership or await repo.get_membership(db, channel.id, user_id)
    if membership is None:
        return False
    membership.role = role
    data = events.ChannelMemberRoleData(channel_id=channel.id, user_id=user_id, role=role)
    await write_outbox(
        db,
        event_type=events.CHANNEL_MEMBER_UPDATED,
        audience_type="channel",
        channel_id=channel.id,
        payload=data.model_dump(mode="json"),
    )
    return True


async def get_or_create_dm(
    db: AsyncSession, actor: User, participants: list[User]
) -> tuple[ChannelOut, bool]:
    """Resolve the DM / group DM for a set of users. Idempotent and safe under concurrency."""
    for user in participants:
        if not user.is_active:
            raise conflict("user_deactivated", "User is deactivated")
    if actor.is_guest:  # M13e: only people who share a channel with the guest
        allowed = await shared_member_ids(db, actor.id)
        if any(u.id not in allowed for u in participants):
            raise forbidden("guest_restricted", "Guests can only message members of their channels")
    user_ids = sorted({u.id for u in participants} | {actor.id})
    if len(user_ids) > MAX_DM_MEMBERS:
        raise bad_request(
            "too_many_members", f"A group DM can have at most {MAX_DM_MEMBERS} members"
        )
    dm_type = "group_dm" if len(user_ids) > 2 else "dm"
    dm_key = dm_key_for(user_ids)

    created = False
    channel = await repo.get_by_dm_key(db, dm_key)
    if channel is None and dm_type == "dm":
        # M104: a person who blocked the actor gets no new 1:1 DM from them (a group DM is only
        # folded away on the blocker's side).
        other = next(uid for uid in user_ids if uid != actor.id) if len(user_ids) == 2 else None
        if other is not None and await blocks.is_blocked(db, other, actor.id):
            raise dm_unavailable()
    if channel is None:
        try:
            async with db.begin_nested():
                channel = Channel(type=dm_type, dm_key=dm_key, created_by=actor.id)
                db.add(channel)
                await db.flush()
                db.add_all(
                    ChannelMember(channel_id=channel.id, user_id=uid, role="member")
                    for uid in user_ids
                )
                await db.flush()
                for uid in user_ids:
                    await reads.initialize_in_tx(db, uid, channel.id, 0)
                await _emit_channel(db, events.CHANNEL_CREATED, channel, audience_type="channel")
            await db.commit()
            created = True
        except IntegrityError:
            # Someone created the same DM concurrently; the savepoint was rolled back.
            channel = await repo.get_by_dm_key(db, dm_key)
            if channel is None:
                raise
    if not created and _dm_resolved_hook is not None:
        await _dm_resolved_hook(db, actor, channel.id)
    membership = await repo.get_membership(db, channel.id, actor.id)
    return to_channel_out(channel, membership, user_ids), created


def dm_unavailable() -> AppError:
    """M104: neutral on purpose, the blocked person is not told why (docs/MODERATION.md §4)."""
    return forbidden("dm_unavailable", "You cannot send direct messages to this user")


async def require_dm_allowed(db: AsyncSession, sender_id: uuid.UUID, channel: Channel) -> None:
    """M104: no post into a 1:1 DM whose other member blocked the sender."""
    others = [uid for uid in await member_ids_of(db, channel.id) if uid != sender_id]
    if len(others) == 1 and await blocks.is_blocked(db, others[0], sender_id):
        raise dm_unavailable()


async def mark_all_read(
    db: AsyncSession, actor: User, *, only: set[uuid.UUID] | None = None
) -> list[ChannelReadStateOut]:
    """POST /channels/read-all (M12a): every channel I belong to (or those in `only`) is read to
    its end.

    Each channel that moves emits its own read.updated, so other devices catch up as usual.
    """
    states: list[ChannelReadStateOut] = []
    for channel in await list_channels(db, actor, include_public=False):
        if only is not None and channel.id not in only:
            continue
        state = await reads.advance_in_tx(
            db, actor.id, channel.id, channel.last_seq, last_seq=channel.last_seq
        )
        states.append(ChannelReadStateOut(channel_id=channel.id, **state.model_dump()))
    await db.commit()
    return states


async def mark_read(
    db: AsyncSession, actor: User, channel_id: uuid.UUID, data: ReadMark
) -> ReadStateOut:
    """PUT /channels/{id}/read (SYNC_PROTOCOL.md §4.5 / §10): monotonic, or exact with mode=set."""
    channel, _ = await require_member(db, actor.id, channel_id)
    if data.mode == "set":
        state = await reads.set_in_tx(
            db, actor.id, channel_id, data.last_read_seq, last_seq=channel.last_seq
        )
    else:
        state = await reads.advance_in_tx(
            db, actor.id, channel_id, data.last_read_seq, last_seq=channel.last_seq
        )
    await db.commit()
    return state


# --- M242: an account merged into another (docs/SIGN_IN.md §16.5 3-4) ---------------------------


async def take_place_in_tx(
    db: AsyncSession, channel: Channel, source_id: uuid.UUID, target_id: uuid.UUID, role: str
) -> bool:
    """In a public or private channel, `target_id` takes the place of `source_id`: it joins with
    the source's `role` (owner when either of them owned the channel, if it was in already), reads
    from the further of their two positions, and the source leaves. No join or leave line (a move,
    not news). Returns whether the target joined; the caller commits."""
    positions = await reads.last_read_seqs(db, [source_id, target_id], channel.id)
    joined = await add_member_in_tx(db, channel, target_id)
    membership = await repo.get_membership(db, channel.id, target_id)
    if membership is not None:
        wanted = role if joined or role == "owner" else membership.role
        if membership.role != wanted:
            await set_member_role_in_tx(db, channel, target_id, wanted, membership)
    await remove_member_in_tx(db, channel, source_id)
    await reads.set_in_tx(
        db, target_id, channel.id, max(positions.values(), default=0), last_seq=channel.last_seq
    )
    return joined


async def dm_key_after_merge(
    db: AsyncSession, channel: Channel, source_id: uuid.UUID, target_id: uuid.UUID
) -> str | None:
    """The key a DM or group DM of the source would have with the target in its place; None when
    it cannot move: the target is in it already (their own DM, say), or the target already has a
    conversation with those people."""
    members = await member_ids_of(db, channel.id)
    if target_id in members:
        return None
    key = dm_key_for([target_id if uid == source_id else uid for uid in members])
    return None if await repo.get_by_dm_key(db, key) is not None else key


async def move_dm_in_tx(
    db: AsyncSession, channel: Channel, source_id: uuid.UUID, target_id: uuid.UUID
) -> bool:
    """The target takes the source's place in a DM or group DM (dm_key_after_merge), reading from
    where the source was; channel.updated tells the others who is in it now. False when it stays
    the source's (also when the same conversation was made meanwhile). The caller commits."""
    key = await dm_key_after_merge(db, channel, source_id, target_id)
    if key is None:
        return False
    try:
        async with db.begin_nested():
            channel.dm_key = key
            await db.flush()
    except IntegrityError:
        await db.refresh(channel)  # the savepoint undid the key: that conversation exists now
        return False
    position = (await reads.last_read_seqs(db, [source_id], channel.id)).get(source_id, 0)
    await remove_member_in_tx(db, channel, source_id)
    await add_member_in_tx(db, channel, target_id)
    await reads.set_in_tx(db, target_id, channel.id, position, last_seq=channel.last_seq)
    await _emit_channel(db, events.CHANNEL_UPDATED, channel, audience_type="channel")
    return True
