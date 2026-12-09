"""「昔のアカウントにまとめる」 (M242, docs/SIGN_IN.md §16).

An administrator merges a new account that joined with an invite link (the source, A) into the
same person's old account (the target, B): typically an alumnus whose account was imported from
Mattermost or Slack with their old posts but no way to sign in. B keeps its name and history and
takes A's sign-in methods, role, channels, DMs, posts and reactions (§16.5); then A is anonymized
(M10). One transaction, after both rows are locked and the conditions of §16.4 checked. The
preview runs the same checks and plan and writes nothing.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import conflict, not_found
from app.core.time import utcnow
from app.modules.admin import service as admin
from app.modules.attachments import service as attachments
from app.modules.attachments.blobstore import BlobStore
from app.modules.audit import service as audit
from app.modules.auth import service as auth
from app.modules.channels import service as channels
from app.modules.channels.models import Channel
from app.modules.groups import service as groups
from app.modules.invites import repository as invites_repo
from app.modules.messages import merge as message_merge
from app.modules.sso import notices
from app.modules.sso import repository as sso_repo
from app.modules.sso.claims import MAX_IDENTITIES
from app.modules.sso.models import UserIdentity
from app.modules.threads import service as threads
from app.modules.totp import service as totp
from app.modules.users import service as users
from app.modules.users import username as usernames
from app.modules.users.events import USER_UPDATED, emit_user_event
from app.modules.users.models import User

# §16.4: the old account has not been used for this long (sign-in, app use, a live session).
IDLE = timedelta(days=30)


@dataclass
class Plan:
    """What the merge does (§16.5 3-4); the preview shows it."""

    source: User
    target: User
    identities: list[UserIdentity]
    # The source has a password: it (and the second factor) replaces the target's.
    password_moves: bool
    # The source's public and private channels with its role there: those the target is not in
    # (it joins), and those it is in already.
    joined: list[tuple[Channel, str]] = field(default_factory=list)
    shared: list[tuple[Channel, str]] = field(default_factory=list)
    # The target's channels it leaves because it becomes a guest (not the source's, not its times).
    left: list[Channel] = field(default_factory=list)
    dms_moved: list[Channel] = field(default_factory=list)
    dms_kept: list[Channel] = field(default_factory=list)

    @property
    def kept_ids(self) -> list[uuid.UUID]:
        return [channel.id for channel in self.dms_kept]


@dataclass
class Preview:
    plan: Plan
    messages: int
    reactions: int


async def _pair(
    db: AsyncSession, source_id: uuid.UUID, target_id: uuid.UUID, *, lock: bool
) -> tuple[User, User]:
    """Both accounts, locked in the order of their ids (two merges never wait on each other)."""
    found: dict[uuid.UUID, User] = {}
    for user_id in sorted({source_id, target_id}):
        user = await users.get_user(db, user_id, for_update=lock)
        if user is None:
            raise not_found("user_not_found", "User not found")
        found[user_id] = user
    return found[source_id], found[target_id]


def _invalid_pair(source: User, target: User) -> bool:
    return (
        source.id == target.id
        or "bot" in (source.role, target.role)
        or not source.is_active
        or target.is_admin
        # An erased account (M10, M104) is not brought back to life under someone else.
        or target.username.startswith(usernames.ANONYMIZED_PREFIX)
        or target.created_at >= source.created_at
    )


async def _in_use(db: AsyncSession, target: User, now: datetime) -> bool:
    since = now - IDLE
    if any(t is not None and t >= since for t in (target.last_login_at, target.last_active_at)):
        return True
    return await auth.has_session_used_since(db, target.id, since)


async def _check(
    db: AsyncSession, actor: User, source: User, target: User, now: datetime
) -> list[UserIdentity]:
    """The conditions of §16.4 (409s); returns the source's external accounts."""
    if actor.id in (source.id, target.id):
        raise conflict("cannot_modify_self", "Administrators cannot merge their own account")
    if _invalid_pair(source, target):
        raise conflict("merge_invalid_pair", "These two accounts cannot be merged")
    if source.id not in await invites_repo.joined_by_invite(db, [source.id]):
        raise conflict("merge_source_not_invited", "Only an account made by an invite link merges")
    if await _in_use(db, target, now):
        raise conflict("merge_target_in_use", "The old account was used in the last 30 days")
    identities = await sso_repo.identities_of(db, source.id)
    if len(identities) + await sso_repo.count_identities(db, target.id) > MAX_IDENTITIES:
        raise conflict(
            "too_many_identities",
            f"At most {MAX_IDENTITIES} external accounts",
            details={"max": MAX_IDENTITIES},
        )
    return identities


async def _plan(
    db: AsyncSession, source: User, target: User, identities: list[UserIdentity]
) -> Plan:
    plan = Plan(
        source=source,
        target=target,
        identities=identities,
        password_moves=source.password_hash is not None,
    )
    mine = await channels.conversations_of(db, source.id, include_dms=True)
    theirs = await channels.conversations_of(db, target.id)
    their_ids = {channel.id for channel, _ in theirs}
    for channel, role in mine:
        if channel.is_dm:
            key = await channels.dm_key_after_merge(db, channel, source.id, target.id)
            (plan.dms_kept if key is None else plan.dms_moved).append(channel)
        elif channel.id in their_ids:
            plan.shared.append((channel, role))
        else:
            plan.joined.append((channel, role))
    if source.role == "guest":
        # A guest sees the channels it is in: the old account's lab channels must not stay in
        # view (like a graduate made a guest by the rollover, LAB.md L7). Its own times stays.
        mine_ids = {channel.id for channel, _ in mine}
        plan.left = [
            channel
            for channel, _ in theirs
            if channel.id not in mine_ids and channel.times_owner_id != target.id
        ]
    return plan


async def _prepare(
    db: AsyncSession, actor: User, source_id: uuid.UUID, target_id: uuid.UUID, *, lock: bool
) -> Plan:
    source, target = await _pair(db, source_id, target_id, lock=lock)
    identities = await _check(db, actor, source, target, utcnow())
    return await _plan(db, source, target, identities)


async def preview(
    db: AsyncSession, actor: User, source_id: uuid.UUID, target_id: uuid.UUID
) -> Preview:
    """GET …/merge-preview: the same checks and plan as the merge; nothing is written."""
    plan = await _prepare(db, actor, source_id, target_id, lock=False)
    posts, reactions = await message_merge.counts(db, source_id, target_id, plan.kept_ids)
    return Preview(plan=plan, messages=posts, reactions=reactions)


# --- the merge -----------------------------------------------------------------------------------


async def merge(
    db: AsyncSession,
    actor: User,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    blobs: BlobStore | None = None,
) -> User:
    """POST …/merge: everything of §16.5 in one transaction; then the notice to the target.
    Returns the target as it is now."""
    await users.lock_admin_set(db)  # the source may be an administrator, anonymized below
    plan = await _prepare(db, actor, source_id, target_id, lock=True)
    source, target = plan.source, plan.target
    source_name = source.username
    notice = _method_refs(source, plan.identities)
    now = utcnow()
    await _move_sign_in(db, plan, now)
    await _move_channels(db, plan)
    await _move_dms(db, plan)
    merged = await message_merge.merge_in_tx(db, source.id, target.id, plan.kept_ids)
    files = await attachments.move_posted_uploader_in_tx(db, source.id, target.id, plan.kept_ids)
    merged.note(files, "attachments")
    await threads.move_follows_in_tx(db, source.id, target.id)
    await groups.replace_member_in_tx(db, source.id, target.id)
    await message_merge.announce_in_tx(db, merged.changes)
    await emit_user_event(db, USER_UPDATED, target)
    avatar_key = await admin.anonymize_in_tx(
        db, source, admin=actor, actor_id=actor.id, action="admin.user_merged_away"
    )
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="admin.user_merged",
        target_type="user",
        target_id=target.id,
        details=_details(plan, merged),
    )
    await db.commit()
    await admin.delete_avatar_after_commit(blobs, avatar_key)
    await notices.send(db, target.id, "merged", source=source_name, method_list=notice)
    return target


def _method_refs(source: User, identities: list[UserIdentity]) -> list[notices.MethodRef]:
    found: list[notices.MethodRef] = []
    if source.password_hash is not None:  # before the anonymization replaces it
        found.append(("password", None, False))
    found.extend((i.provider, i.email, i.is_private_email) for i in identities)
    return found


async def _move_sign_in(db: AsyncSession, plan: Plan, now: datetime) -> None:
    """§16.5 1-2: the external accounts; the password and second factor as a pair when the source
    has a password (else the target keeps its own); the source's role; active again. The target's
    old sessions and unused recovery links end."""
    source, target = plan.source, plan.target
    await sso_repo.move_identities_in_tx(db, source.id, target.id)
    if plan.password_moves:
        target.password_hash = source.password_hash
        target.must_change_password = source.must_change_password
        await totp.move_in_tx(db, source.id, target.id)
    target.role = source.role
    target.deactivated_at = None
    target.updated_at = now
    await db.flush()
    await auth.revoke_all_sessions(db, target.id, "merged", now)
    await invites_repo.revoke_recovery_in_tx(db, target.id, now)


async def _move_channels(db: AsyncSession, plan: Plan) -> None:
    """§16.5 3: the target takes the source's place in its public and private channels (no
    lines); a target that becomes a guest leaves the others."""
    for channel, role in [*plan.joined, *plan.shared]:
        await channels.take_place_in_tx(db, channel, plan.source.id, plan.target.id, role)
    for channel in plan.left:
        await channels.remove_member_in_tx(db, channel, plan.target.id)


async def _move_dms(db: AsyncSession, plan: Plan) -> None:
    """§16.5 4: a DM made meanwhile with the same people keeps the source's where it is."""
    moved: list[Channel] = []
    for channel in plan.dms_moved:
        if await channels.move_dm_in_tx(db, channel, plan.source.id, plan.target.id):
            moved.append(channel)
        else:
            plan.dms_kept.append(channel)
    plan.dms_moved = moved


def _details(plan: Plan, merged: message_merge.Merged) -> dict[str, object]:
    """The audit row (§16.5 8): ids and counts, no addresses."""
    return {
        "source_id": str(plan.source.id),
        "identities": [{"provider": i.provider, "kind": i.kind} for i in plan.identities],
        "password": plan.password_moves,
        "channels_joined": [str(channel.id) for channel, _ in plan.joined],
        "channels_left": [str(channel.id) for channel in plan.left],
        "dms_moved": len(plan.dms_moved),
        "dms_kept": len(plan.dms_kept),
        "messages": merged.messages,
        "reactions": merged.reactions,
    }
