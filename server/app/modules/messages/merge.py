"""M242 (docs/SIGN_IN.md §16.5 5): an account merged into another (admin/merge.py).

The source's posts (people's and system lines), the mentions of it, its reactions,
acknowledgements, poll answers and comments, and its pins become the target's. Not in the
conversations that stay with the source (`keep`: the DMs that are not moved, §16.5 4): there it
stays itself. Where the target already has the same reaction, has acknowledged the message, or
answered or commented on the poll, the target's stays and the source's goes. Every message that
changed takes a new seq and `message.updated` (announce_in_tx), so devices that missed the event
get it from the delta.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import ColumnElement, delete, exists, func, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.modules.messages import repository as repo
from app.modules.messages import service as messages
from app.modules.messages.models import Message, MessageAck, PollComment, PollVote, Reaction

# One message.updated per message: the change names the most visible thing that changed (who
# wrote it or what it says, then the reactions, …). Clients replace the row whatever it says.
CHANGE_ORDER = ("attachments", "pin", "poll", "ack", "reactions", "body")


@dataclass
class Merged:
    """What became the target's: live posts, reactions, and the message.updated to send."""

    messages: int = 0
    reactions: int = 0
    changes: dict[uuid.UUID, str] = field(default_factory=dict)

    def note(self, message_ids: set[uuid.UUID], change: str) -> None:
        for message_id in message_ids:
            known = self.changes.get(message_id)
            if known is None or CHANGE_ORDER.index(change) > CHANGE_ORDER.index(known):
                self.changes[message_id] = change


def _channel_outside(keep: list[uuid.UUID]) -> ColumnElement[bool]:
    return Message.channel_id.not_in(keep) if keep else true()


def _message_outside(column: Any, keep: list[uuid.UUID]) -> ColumnElement[bool]:
    """`column` (a message id) is not a message of the kept conversations."""
    if not keep:
        return true()
    kept: ColumnElement[bool] = column.in_(select(Message.id).where(Message.channel_id.in_(keep)))
    return ~kept


def _target_has(model: Any, target_id: uuid.UUID, same: tuple[str, ...]) -> ColumnElement[bool]:
    """The target has a row like this one (the same message, and the same `same` columns)."""
    twin = aliased(model)
    return exists().where(
        twin.user_id == target_id,
        twin.message_id == model.message_id,
        *(getattr(twin, name) == getattr(model, name) for name in same),
    )


# --- the preview (§16.6) -------------------------------------------------------------------------


async def counts(
    db: AsyncSession, source_id: uuid.UUID, target_id: uuid.UUID, keep: list[uuid.UUID]
) -> tuple[int, int]:
    """(live posts, reactions) of the source that would become the target's."""
    posts = (
        select(func.count())
        .select_from(Message)
        .where(
            Message.sender_id == source_id,
            Message.type == "user",
            Message.deleted_at.is_(None),
            _channel_outside(keep),
        )
    )
    reactions = (
        select(func.count())
        .select_from(Reaction)
        .where(
            Reaction.user_id == source_id,
            _message_outside(Reaction.message_id, keep),
            ~_target_has(Reaction, target_id, ("emoji",)),
        )
    )
    return int((await db.execute(posts)).scalar_one()), int(
        (await db.execute(reactions)).scalar_one()
    )


# --- the merge -----------------------------------------------------------------------------------


async def merge_in_tx(
    db: AsyncSession, source_id: uuid.UUID, target_id: uuid.UUID, keep: list[uuid.UUID]
) -> Merged:
    """Move everything (the module docstring); the caller announces (`announce_in_tx`) and
    commits."""
    merged = Merged()
    await _move_posts(db, source_id, target_id, keep, merged)
    await _move_system_lines(db, source_id, target_id, keep, merged)
    await _move_mentions(db, source_id, target_id, keep, merged)
    pins = await db.execute(
        update(Message)
        .where(Message.pinned_by == source_id, _channel_outside(keep))
        .values(pinned_by=target_id)
        .returning(Message.id)
        .execution_options(synchronize_session=False)
    )
    merged.note(set(pins.scalars().all()), "pin")
    reactions = await _move_rows(db, Reaction, source_id, target_id, keep, ("emoji",))
    merged.reactions = reactions[1]
    merged.note(reactions[0], "reactions")
    merged.note((await _move_rows(db, MessageAck, source_id, target_id, keep, ()))[0], "ack")
    merged.note((await _move_rows(db, PollVote, source_id, target_id, keep, ()))[0], "poll")
    merged.note((await _move_rows(db, PollComment, source_id, target_id, keep, ()))[0], "poll")
    return merged


async def _move_posts(
    db: AsyncSession,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    keep: list[uuid.UUID],
    merged: Merged,
) -> None:
    """The sender; and the threads' repliers (C3) of the parents that named the source."""
    parents = await db.execute(
        select(Message.id).where(
            Message.reply_user_ids.contains([source_id]), _channel_outside(keep)
        )
    )
    parent_ids = list(parents.scalars().all())
    moved = await db.execute(
        update(Message)
        .where(Message.sender_id == source_id, _channel_outside(keep))
        .values(sender_id=target_id)
        .returning(Message.id, Message.type, Message.deleted_at)
        .execution_options(synchronize_session=False)
    )
    rows = moved.all()
    merged.messages = sum(1 for _, kind, deleted in rows if kind == "user" and deleted is None)
    merged.note({message_id for message_id, _, _ in rows}, "body")
    await repo.refresh_reply_user_ids(db, parent_ids)
    merged.note(set(parent_ids), "body")


def _swap(value: object, source: str, target: str) -> object:
    return target if value == source else value


async def _move_system_lines(
    db: AsyncSession,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    keep: list[uuid.UUID],
    merged: Merged,
) -> None:
    """「@A が参加しました」 becomes 「@B が参加しました」: system_event's actor and people (M88).
    The plain-text fallback keeps the names as they were, like any other line."""
    source, target = str(source_id), str(target_id)
    rows = await db.execute(
        select(Message.id, Message.system_event).where(
            Message.type == "system",
            or_(
                Message.system_event.contains({"actor_id": source}),
                Message.system_event.contains({"user_ids": [source]}),
            ),
            _channel_outside(keep),
        )
    )
    for message_id, event in rows.all():
        people = [_swap(uid, source, target) for uid in event.get("user_ids") or []]
        changed = {
            **event,
            "actor_id": _swap(event.get("actor_id"), source, target),
            "user_ids": list(dict.fromkeys(people)),
        }
        await db.execute(
            update(Message)
            .where(Message.id == message_id)
            .values(system_event=changed)
            .execution_options(synchronize_session=False)
        )
        merged.note({message_id}, "body")


async def _move_mentions(
    db: AsyncSession,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    keep: list[uuid.UUID],
    merged: Merged,
) -> None:
    """`<@A>` in bodies and `mentioned_user_ids` name the target. Not an edit: no edited_at, no
    revision (the old bodies of edits keep their tokens; only their author reads them)."""
    rows = await db.execute(
        select(Message.id, Message.body, Message.mentioned_user_ids).where(
            Message.mentioned_user_ids.contains([source_id]), _channel_outside(keep)
        )
    )
    token, replacement = f"<@{source_id}>", f"<@{target_id}>"
    for message_id, body, mentioned in rows.all():
        people = list(dict.fromkeys(target_id if uid == source_id else uid for uid in mentioned))
        await db.execute(
            update(Message)
            .where(Message.id == message_id)
            .values(body=body.replace(token, replacement), mentioned_user_ids=people)
            .execution_options(synchronize_session=False)
        )
        merged.note({message_id}, "body")


async def _move_rows(
    db: AsyncSession,
    model: Any,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    keep: list[uuid.UUID],
    same: tuple[str, ...],
) -> tuple[set[uuid.UUID], int]:
    """The source's rows of `model` (reactions, acks, poll votes or comments) become the
    target's; the source's go where the target has a row for the same message (and the same
    `same` columns: a reaction's emoji). A poll the target answered keeps only the target's
    answers, so a single-choice poll never ends up with two. Returns the messages that changed
    and how many rows moved."""
    scope = _message_outside(model.message_id, keep)
    dropped = await db.execute(
        delete(model)
        .where(model.user_id == source_id, scope, _target_has(model, target_id, same))
        .returning(model.message_id)
        .execution_options(synchronize_session=False)
    )
    changed: set[uuid.UUID] = set(dropped.scalars().all())
    moved = await db.execute(
        update(model)
        .where(model.user_id == source_id, scope)
        .values(user_id=target_id)
        .returning(model.message_id)
        .execution_options(synchronize_session=False)
    )
    moved_ids: list[uuid.UUID] = list(moved.scalars().all())
    return changed | set(moved_ids), len(moved_ids)


async def announce_in_tx(db: AsyncSession, changes: dict[uuid.UUID, str]) -> int:
    """message.updated for each live message that changed, in the order of the channels and
    their seqs (the channel row locks are taken in one order). Returns how many were sent."""
    if not changes:
        return 0
    rows = await db.execute(
        select(Message.id)
        .where(Message.id.in_(list(changes)), Message.deleted_at.is_(None))
        .order_by(Message.channel_id, Message.seq)
    )
    sent = 0
    for message_id in rows.scalars().all():
        out = await messages.announce_change_by_id_in_tx(db, message_id, changes[message_id])
        sent += out is not None
    return sent
