"""「お気に入り」 of the Docs (M157, docs/WIKI.md §33): one person's starred pages in their order.

A favorite is the person's own (wiki_favorites); it names a page, never shows it: GET lists only the
live pages they can read now, so a page unshared or put in the trash leaves the list (and comes
back when it is readable again). Starring needs read access (404 page_not_found otherwise, as
everywhere). Each change writes wiki.favorites.updated to that person only (their other devices
read the list again).
"""

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import bad_request
from app.events.outbox import write_outbox
from app.modules.users.models import User
from app.modules.wiki import access, ordering
from app.modules.wiki import repository as repo
from app.modules.wiki import service as pages
from app.modules.wiki.events import WIKI_FAVORITES_UPDATED
from app.modules.wiki.models import WikiFavorite, WikiPage
from app.modules.wiki.schemas import FavoriteIn, FavoritesOut, WikiFavoritesUpdatedData


async def list_favorites(db: AsyncSession, actor: User) -> FavoritesOut:
    """My starred pages in my order: the live ones I can read."""
    stmt = (
        repo.visible_pages(actor)
        .join(
            WikiFavorite,
            (WikiFavorite.page_id == WikiPage.id) & (WikiFavorite.user_id == actor.id),
        )
        .where(WikiPage.deleted_at.is_(None))
        .order_by(WikiFavorite.position, WikiFavorite.page_id)
    )
    rows = [(p, int(r), bool(pv)) for p, r, pv in (await db.execute(stmt)).all()]
    hidden = await pages._hidden_parents(db, actor, [p for p, _, _ in rows])
    return FavoritesOut(pages=pages._items(rows, hidden))


async def _mine(db: AsyncSession, actor: User) -> list[WikiFavorite]:
    """Every favorite of mine (readable or not: they all bound the gaps), in order, locked."""
    stmt = (
        select(WikiFavorite)
        .where(WikiFavorite.user_id == actor.id)
        .order_by(WikiFavorite.position, WikiFavorite.page_id)
        .with_for_update()
    )
    return list((await db.execute(stmt)).scalars().all())


def _place(rows: list[WikiFavorite], page_id: uuid.UUID, data: FavoriteIn) -> str:
    """The key that puts the page just before / after a neighbour of mine (or at the end)."""
    others = [r for r in rows if r.page_id != page_id]
    neighbour = data.before_id or data.after_id
    if neighbour is None:
        return ordering.key_between(others[-1].position if others else None, None)
    ids = [r.page_id for r in others]
    if neighbour not in ids:
        raise bad_request("invalid_page_position", "before_id / after_id is not a favorite of mine")
    index = ids.index(neighbour)
    if data.before_id is not None:
        low = others[index - 1].position if index > 0 else None
        high: str | None = others[index].position
    else:
        low = others[index].position
        high = others[index + 1].position if index + 1 < len(others) else None
    if low is not None and high is not None and not low < high:
        high = None  # two keys alike (written at once): place after
    return ordering.key_between(low, high)


async def _emit(db: AsyncSession, actor: User, page_id: uuid.UUID, favorite: bool) -> None:
    await write_outbox(
        db,
        event_type=WIKI_FAVORITES_UPDATED,
        audience_type="user",
        audience_id=actor.id,
        payload=WikiFavoritesUpdatedData(page_id=page_id, favorite=favorite).model_dump(
            mode="json"
        ),
    )


async def set_favorite(
    db: AsyncSession, actor: User, page_id: uuid.UUID, data: FavoriteIn
) -> tuple[FavoritesOut, bool]:
    """(my list, whether it was starred now). Star a page I can read (at the end), or move a
    starred one before / after another of mine."""
    await access.require_level(db, actor, page_id, "view")
    rows = await _mine(db, actor)
    current = next((r for r in rows if r.page_id == page_id), None)
    if current is not None and data.before_id is None and data.after_id is None:
        out = await list_favorites(db, actor)
        await db.commit()
        return out, False
    position = _place(rows, page_id, data)
    if current is None:
        db.add(WikiFavorite(user_id=actor.id, page_id=page_id, position=position))
    else:
        current.position = position
    await db.flush()
    await _emit(db, actor, page_id, True)
    out = await list_favorites(db, actor)
    await db.commit()
    return out, current is None


async def remove_favorite(db: AsyncSession, actor: User, page_id: uuid.UUID) -> FavoritesOut:
    """Take a page I can read out of my favorites (nothing happens when it was not there)."""
    await access.require_level(db, actor, page_id, "view")
    result = await db.execute(
        delete(WikiFavorite)
        .where(WikiFavorite.user_id == actor.id, WikiFavorite.page_id == page_id)
        .returning(WikiFavorite.page_id)
    )
    if result.first() is not None:
        await _emit(db, actor, page_id, False)
    out = await list_favorites(db, actor)
    await db.commit()
    return out
