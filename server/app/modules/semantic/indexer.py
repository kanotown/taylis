"""The indexing loop (docs/SEMANTIC_SEARCH.md §1 D7・D8, §4.6), started by the app's lifespan only
when SEMANTIC_SEARCH_ENABLED: gets the model ready, loads the stored vectors into the in-memory
index, then keeps message_embeddings and the index in step with the messages.

Each round embeds at most BATCH messages:
1. the changes since the last round, found through the sync's own sequence (a channel's last_seq
   moved past what the loop has seen: its messages with a newer updated_seq were posted, edited or
   deleted). Deleted messages lose their rows and vectors;
2. then the backlog, walked newest first from where the last round stopped: live messages without
   a current row (none, another model's, or made from an older version of the body).

The model runs in a thread (asyncio.to_thread), never on the event loop. Reads and writes are two
short transactions around it, so no connection waits on the model."""

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import numpy as np
from sqlalchemy import Select, and_, delete, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.channels.models import Channel
from app.modules.messages.models import Message
from app.modules.semantic import fetch
from app.modules.semantic import text as message_text
from app.modules.semantic.catalog import ModelSpec
from app.modules.semantic.embedder import Embedder, OnnxEmbedder
from app.modules.semantic.index import InMemoryVectorIndex, VectorIndex, quantize
from app.modules.semantic.models import MessageEmbedding
from app.modules.semantic.runtime import SemanticRuntime

log = logging.getLogger("app.semantic")

# Messages embedded per round (one or a few runs of the model).
BATCH = 32
# Messages looked at per round in the backlog (most of them are already done after a restart).
PAGE = 500
# Changed messages read per channel per round.
CHANGES_PER_CHANNEL = 500
# Between rounds when there is nothing to do; between attempts when the model cannot be got ready.
IDLE_SECONDS = 5.0
RETRY_SECONDS = 600.0
# How often the status's counts are taken again (two COUNTs over the messages).
COUNT_INTERVAL = 60.0
# Vectors loaded at start per step (each converted off the event loop).
LOAD_CHUNK = 5000

Verdict = Literal["drop", "embed", "current"]
Sessions = async_sessionmaker[AsyncSession]


@dataclass(frozen=True)
class Meta:
    """A message as the loop decides about it (no body)."""

    id: uuid.UUID
    channel_id: uuid.UUID
    type: str
    created_at: datetime
    edited_at: datetime | None
    deleted_at: datetime | None
    updated_seq: int
    row_model: str | None  # its message_embeddings row's model, None without a row
    row_updated_at: datetime | None


def verdict(meta: Meta, model: str) -> Verdict:
    """drop: deleted (or not a person's message) and still has a row; embed: live without a
    current row; current: nothing to do."""
    if meta.deleted_at is not None or meta.type != "user":
        return "drop" if meta.row_model is not None else "current"
    version = meta.edited_at or meta.created_at
    if (
        meta.row_model == model
        and meta.row_updated_at is not None
        and meta.row_updated_at >= version
    ):
        return "current"
    return "embed"


def _meta_query() -> Select[*tuple[Any, ...]]:
    return select(
        Message.id,
        Message.channel_id,
        Message.type,
        Message.created_at,
        Message.edited_at,
        Message.deleted_at,
        Message.updated_seq,
        MessageEmbedding.model,
        MessageEmbedding.updated_at,
    ).outerjoin(MessageEmbedding, MessageEmbedding.message_id == Message.id)


def _metas(rows: Any) -> list[Meta]:
    return [Meta(*row) for row in rows]


@dataclass
class Plan:
    """What one round will do, and how far it moves the loop's progress once written."""

    embed: dict[uuid.UUID, Meta]
    drop: set[uuid.UUID]
    seen: dict[uuid.UUID, int]
    cursor: tuple[datetime, uuid.UUID] | None
    backlog_done: bool
    # Messages looked at (0: nothing to do, the loop may rest).
    looked_at: int = 0


async def _changes(db: AsyncSession, runtime: SemanticRuntime, plan: Plan, model: str) -> None:
    progress = runtime.progress
    channels = (await db.execute(select(Channel.id, Channel.last_seq))).all()
    if progress.seen is None:
        # The first round: from now on. What came before is the backlog's.
        plan.seen = {channel_id: last_seq for channel_id, last_seq in channels}
        return
    for channel_id, last_seq in channels:
        since = progress.seen.get(channel_id, 0)
        if last_seq <= since:
            continue
        if len(plan.embed) >= BATCH:
            break
        metas = _metas(
            await db.execute(
                _meta_query()
                .where(Message.channel_id == channel_id, Message.updated_seq > since)
                .order_by(Message.updated_seq, Message.id)
                .limit(CHANGES_PER_CHANNEL)
            )
        )
        high = since
        stopped = False
        for meta in metas:
            plan.looked_at += 1
            decided = verdict(meta, model)
            if decided == "embed" and meta.id not in plan.embed:
                if len(plan.embed) >= BATCH:
                    # A thread reply and its parent share an updated_seq: take this one again.
                    high = min(high, meta.updated_seq - 1)
                    stopped = True
                    break
                plan.embed[meta.id] = meta
            elif decided == "drop":
                plan.drop.add(meta.id)
            high = meta.updated_seq
        if not stopped:
            if len(metas) < CHANGES_PER_CHANNEL:
                # Everything up to the seq read above is committed (seq and rows go together).
                high = max(high, last_seq)
            elif metas:
                high = metas[-1].updated_seq - 1
        plan.seen[channel_id] = max(high, since)


async def _backlog(db: AsyncSession, runtime: SemanticRuntime, plan: Plan, model: str) -> None:
    progress = runtime.progress
    stmt = _meta_query().where(Message.deleted_at.is_(None))
    if progress.cursor is not None:
        at, last_id = progress.cursor
        stmt = stmt.where(
            Message.created_at <= at, or_(Message.created_at < at, Message.id < last_id)
        )
    metas = _metas(
        await db.execute(stmt.order_by(Message.created_at.desc(), Message.id.desc()).limit(PAGE))
    )
    for meta in metas:
        decided = verdict(meta, model)
        if decided == "embed" and meta.id not in plan.embed:
            if len(plan.embed) >= BATCH:
                return
            plan.embed[meta.id] = meta
        elif decided == "drop":
            plan.drop.add(meta.id)
        plan.looked_at += 1
        plan.cursor = (meta.created_at, meta.id)
    plan.backlog_done = len(metas) < PAGE


@dataclass(frozen=True)
class Rendered:
    message_id: uuid.UUID
    channel_id: uuid.UUID
    version: datetime
    text: str


async def _bodies(db: AsyncSession, plan: Plan) -> list[Rendered]:
    """The bodies to embed, read again with their version (an edit or a deletion since the
    first read is taken into account: a deleted one is dropped instead)."""
    if not plan.embed:
        return []
    rows = (
        await db.execute(
            select(
                Message.id,
                Message.channel_id,
                Message.body,
                Message.created_at,
                Message.edited_at,
                Message.deleted_at,
                Message.type,
            ).where(Message.id.in_(list(plan.embed)))
        )
    ).all()
    # In the plan's order: the newest first.
    order = {message_id: i for i, message_id in enumerate(plan.embed)}
    live = []
    for row in sorted(rows, key=lambda r: order[r.id]):
        if row.deleted_at is not None or row.type != "user":
            if plan.embed[row.id].row_model is not None:
                plan.drop.add(row.id)
            continue
        live.append(row)
    names = await message_text.mention_names(db, [row.body for row in live])
    return [
        Rendered(
            message_id=row.id,
            channel_id=row.channel_id,
            version=row.edited_at or row.created_at,
            text=message_text.render(row.body, names),
        )
        for row in live
    ]


async def _write(
    sessions: Sessions, rows: list[dict[str, Any]], drop: set[uuid.UUID]
) -> set[uuid.UUID]:
    """Writes the round's rows and removes the dropped ones in one transaction. Returns the ids
    whose message no longer exists (deleted for good between the read and the write)."""
    async with sessions() as db:
        try:
            await _write_in(db, rows, drop)
            await db.commit()
            return set()
        except IntegrityError:
            await db.rollback()
        ids = [r["message_id"] for r in rows]
        existing = set((await db.execute(select(Message.id).where(Message.id.in_(ids)))).scalars())
        await _write_in(db, [r for r in rows if r["message_id"] in existing], drop)
        await db.commit()
        return set(ids) - existing


async def _write_in(db: AsyncSession, rows: list[dict[str, Any]], drop: set[uuid.UUID]) -> None:
    if drop:
        await db.execute(delete(MessageEmbedding).where(MessageEmbedding.message_id.in_(drop)))
    if rows:
        stmt = insert(MessageEmbedding).values(rows)
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=[MessageEmbedding.message_id],
                set_={
                    "model": stmt.excluded.model,
                    "vec": stmt.excluded.vec,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
        )


async def step(sessions: Sessions, runtime: SemanticRuntime) -> int:
    """One round. Returns how many messages it looked at (0: nothing to do)."""
    embedder, index = runtime.embedder, runtime.index
    if embedder is None or index is None:
        return 0
    model = embedder.model
    progress = runtime.progress
    plan = Plan(
        embed={},
        drop=set(),
        seen={},
        cursor=progress.cursor,
        backlog_done=progress.backlog_done,
    )
    async with sessions() as db:
        await _changes(db, runtime, plan, model)
        if not progress.backlog_done and len(plan.embed) < BATCH:
            await _backlog(db, runtime, plan, model)
        rendered = await _bodies(db, plan)

    long = [r for r in rendered if len(r.text) >= message_text.MIN_CHARS]
    vectors = (
        quantize(await asyncio.to_thread(embedder.embed_passages, [r.text for r in long]))
        if long
        else np.zeros((0, embedder.dim), dtype=np.int8)
    )
    by_id = {r.message_id: vectors[i] for i, r in enumerate(long)}
    rows = [
        {
            "message_id": r.message_id,
            "model": model,
            "vec": by_id[r.message_id].tobytes() if r.message_id in by_id else None,
            "updated_at": r.version,
        }
        for r in rendered
    ]
    drop = plan.drop - {r.message_id for r in rendered}
    gone = await _write(sessions, rows, drop) if rows or drop else set()

    index.upsert(
        (r.message_id, r.channel_id, by_id[r.message_id]) for r in long if r.message_id not in gone
    )
    index.remove([*drop, *gone, *(r.message_id for r in rendered if r.message_id not in by_id)])
    if progress.seen is None:
        progress.seen = plan.seen
    else:
        progress.seen.update(plan.seen)
    if plan.backlog_done and not progress.backlog_done:
        log.info("semantic search: the backlog is done")
    progress.cursor, progress.backlog_done = plan.cursor, plan.backlog_done
    return plan.looked_at + len(plan.drop)


async def load_index(sessions: Sessions, model: str, dim: int) -> VectorIndex:
    """The stored vectors of `model` for live messages, in a new in-memory index. Rows of messages
    deleted while the server was off are removed first (the change feed did not see them)."""
    index = InMemoryVectorIndex(dim)
    async with sessions() as db:
        await db.execute(
            text(
                "DELETE FROM message_embeddings e USING messages m WHERE m.id = e.message_id "
                "AND (m.deleted_at IS NOT NULL OR m.type <> 'user')"
            )
        )
        await db.commit()
        result = await db.stream(
            select(MessageEmbedding.message_id, Message.channel_id, MessageEmbedding.vec)
            .join(Message, Message.id == MessageEmbedding.message_id)
            .where(MessageEmbedding.model == model, MessageEmbedding.vec.is_not(None))
            .execution_options(yield_per=LOAD_CHUNK)
        )
        async for part in result.partitions(LOAD_CHUNK):

            def add(rows: Any = part) -> None:
                index.upsert(
                    (message_id, channel_id, np.frombuffer(vec, dtype=np.int8))
                    for message_id, channel_id, vec in rows
                    if len(vec) == dim
                )

            await asyncio.to_thread(add)
    return index


async def refresh_counts(sessions: Sessions, runtime: SemanticRuntime) -> None:
    """The status's numbers: live messages of people, and those with a current row."""
    model = runtime.embedder.model if runtime.embedder is not None else runtime.model_id
    live = and_(Message.deleted_at.is_(None), Message.type == "user")
    async with sessions() as db:
        total = (await db.execute(select(func.count()).select_from(Message).where(live))).scalar()
        indexed = (
            await db.execute(
                select(func.count())
                .select_from(MessageEmbedding)
                .join(Message, Message.id == MessageEmbedding.message_id)
                .where(
                    live,
                    MessageEmbedding.model == model,
                    MessageEmbedding.updated_at
                    >= func.coalesce(Message.edited_at, Message.created_at),
                )
            )
        ).scalar()
    runtime.counts.total = int(total or 0)
    runtime.counts.indexed = int(indexed or 0)
    runtime.counts.at = time.monotonic()


def prepare_model(runtime: SemanticRuntime, spec: ModelSpec) -> Embedder:
    """Blocking: the model's files checked (downloaded when missing), then loaded."""
    fetched = fetch.ensure_model(spec, runtime.model_dir)
    if fetched:
        log.info("semantic search: downloaded %s", ", ".join(fetched))
    return OnnxEmbedder(spec, fetch.model_dir(runtime.model_dir, spec), threads=runtime.threads)


async def _rest(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


async def run(
    sessions: Sessions,
    runtime: SemanticRuntime,
    stop: asyncio.Event,
    *,
    prepare: Callable[[SemanticRuntime, ModelSpec], Embedder] = prepare_model,
) -> None:
    spec = runtime.spec
    if spec is None:
        runtime.error = "unknown_model"
        log.error(
            "semantic search: SEMANTIC_MODEL %r is not a known model (app/modules/semantic/"
            "catalog.py); semantic search stays off",
            runtime.model_id,
        )
        return
    try:
        await refresh_counts(sessions, runtime)
    except Exception:
        log.exception("semantic search: could not count the messages")
    embedder: Embedder | None = None
    while not stop.is_set() and embedder is None:
        try:
            embedder = await asyncio.to_thread(prepare, runtime, spec)
        except Exception as exc:
            runtime.error = "model_unavailable"
            log.warning(
                "semantic search: the model %s is not ready (%s); trying again in %.0f s",
                spec.id,
                exc,
                RETRY_SECONDS,
            )
            await _rest(stop, RETRY_SECONDS)
    index: VectorIndex | None = None
    while not stop.is_set() and embedder is not None and index is None:
        try:
            index = await load_index(sessions, embedder.model, embedder.dim)
        except Exception:
            runtime.error = "index_unavailable"
            log.exception("semantic search: could not load the vectors")
            await _rest(stop, IDLE_SECONDS)
    if stop.is_set() or embedder is None or index is None:
        return
    runtime.embedder, runtime.index = embedder, index
    runtime.error = None
    log.info(
        "semantic search ready: %s, %d vectors, %d threads",
        spec.id,
        len(runtime.index or ()),
        runtime.threads,
    )
    while not stop.is_set():
        looked_at = 0
        try:
            looked_at = await step(sessions, runtime)
            at = runtime.counts.at
            if at is None or time.monotonic() - at >= COUNT_INTERVAL:
                await refresh_counts(sessions, runtime)
        except Exception:
            log.exception("semantic indexing failed")
        if looked_at:
            await asyncio.sleep(0)
            continue
        await _rest(stop, IDLE_SECONDS)
