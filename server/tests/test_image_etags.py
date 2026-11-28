"""M193: the images the server makes from a file (a thumbnail or poster, a document's first page,
an album's display image) carry a strong ETag, the hash of their bytes, and answer If-None-Match
with a 304. They can be made again under the same URL, so the ETag follows the bytes and the
caching stays short (never `immutable`)."""

import io
import uuid
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient, Response
from PIL import Image
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.attachments import service as attachments
from app.modules.attachments.blobstore import MemoryBlobStore
from app.modules.attachments.models import Attachment
from app.modules.users.models import User
from tests.helpers import make_user

API = "/api/v1"


def picture(color: tuple[int, int, int], fmt: str = "PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(out, format=fmt)
    return out.getvalue()


async def upload(client: AsyncClient, data: bytes) -> Any:
    got = await client.post(f"{API}/attachments", files={"file": ("photo.png", data, "image/png")})
    assert got.status_code == 201, got.text
    return got.json()


def assert_not_modified(got: Response, etag: str, cache: str) -> None:
    assert got.status_code == 304
    assert got.content == b""
    assert got.headers["etag"] == etag
    assert got.headers["cache-control"] == cache


async def test_thumbnail_etag_follows_the_bytes(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    as_user(await make_user(db, "alice"))
    meta = await upload(client, picture((200, 100, 50)))
    url = f"{API}/attachments/{meta['id']}/thumbnail"

    first = await client.get(url)
    assert first.status_code == 200 and first.headers["content-type"] == "image/jpeg"
    etag = first.headers["etag"]
    assert etag == attachments.bytes_etag(first.content)
    assert first.headers["cache-control"] == "private, max-age=3600"  # never immutable
    assert first.headers["content-length"] == str(len(first.content))

    # Asked again with what the client keeps: 304, no bytes; a weak or listed tag matches too.
    assert_not_modified(
        await client.get(url, headers={"If-None-Match": etag}), etag, "private, max-age=3600"
    )
    weak = await client.get(url, headers={"If-None-Match": f'"other", W/{etag}'})
    assert weak.status_code == 304
    other = await client.get(url, headers={"If-None-Match": '"something-else"'})
    assert other.status_code == 200 and other.content == first.content

    # Made again under the same key (`app.cli rebuild-thumbnails`): the old tag gets the new bytes.
    blobs: MemoryBlobStore = app.state.blobs
    rebuilt = picture((10, 20, 30), "WEBP")
    await blobs.put(attachments.thumbnail_key(uuid.UUID(meta["id"])), rebuilt, "image/webp")
    again = await client.get(url, headers={"If-None-Match": etag})
    assert again.status_code == 200 and again.content == rebuilt
    assert again.headers["content-type"] == "image/webp"
    assert again.headers["etag"] == attachments.bytes_etag(rebuilt) != etag


async def test_preview_thumbnail_etag(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    as_user(await make_user(db, "alice"))
    meta = await upload(client, picture((1, 2, 3)))
    attachment_id = uuid.UUID(meta["id"])
    url = f"{API}/attachments/{attachment_id}/preview/thumbnail"
    assert (await client.get(url)).status_code == 404  # no preview: no tag either

    page = picture((240, 240, 240), "WEBP")
    key = f"attachments/{attachment_id}.preview.1.webp"
    await app.state.blobs.put(key, page, "image/webp")
    await db.execute(
        update(Attachment)
        .where(Attachment.id == attachment_id)
        .values(preview_status="ready", preview_thumb_key=key)
    )
    await db.commit()

    got = await client.get(url)
    assert got.status_code == 200 and got.content == page
    assert got.headers["content-type"] == "image/webp"
    assert got.headers["etag"] == attachments.bytes_etag(page)
    assert_not_modified(
        await client.get(url, headers={"If-None-Match": got.headers["etag"]}),
        got.headers["etag"],
        "private, max-age=3600",
    )


async def test_display_etag_for_the_display_image_and_the_original(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    as_user(await make_user(db, "alice"))
    original = picture((50, 60, 70))
    meta = await upload(client, original)
    attachment_id = uuid.UUID(meta["id"])
    url = f"{API}/attachments/{attachment_id}/display"

    # No display image yet: the original, whose bytes never change: its id is its tag.
    plain = await client.get(url)
    assert plain.status_code == 200 and plain.content == original
    assert plain.headers["etag"] == f'"{attachment_id}"'
    assert plain.headers["cache-control"] == "private, max-age=3600"
    assert_not_modified(
        await client.get(url, headers={"If-None-Match": f'"{attachment_id}"'}),
        f'"{attachment_id}"',
        "private, max-age=3600",
    )

    # The display image made later under the same URL: the original's tag no longer matches.
    shown = picture((90, 90, 90), "WEBP")
    key = attachments.display_key(attachment_id)
    await app.state.blobs.put(key, shown, "image/webp")
    await db.execute(
        update(Attachment).where(Attachment.id == attachment_id).values(display_key=key)
    )
    await db.commit()
    got = await client.get(url, headers={"If-None-Match": f'"{attachment_id}"'})
    assert got.status_code == 200 and got.content == shown
    assert got.headers["content-type"] == "image/webp"
    assert got.headers["cache-control"] == "private, max-age=86400"
    assert got.headers["etag"] == attachments.bytes_etag(shown)
    assert_not_modified(
        await client.get(url, headers={"If-None-Match": got.headers["etag"]}),
        got.headers["etag"],
        "private, max-age=86400",
    )


async def test_others_still_cannot_read_and_a_tag_reveals_nothing(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    """The access check comes first: someone who cannot read the file gets its usual refusal,
    never a 304 that would confirm what the picture is."""
    as_user(await make_user(db, "alice"))
    meta = await upload(client, picture((5, 5, 5)))
    etag = (await client.get(f"{API}/attachments/{meta['id']}/thumbnail")).headers["etag"]
    as_user(await make_user(db, "bob"))
    denied = await client.get(
        f"{API}/attachments/{meta['id']}/thumbnail", headers={"If-None-Match": etag}
    )
    assert denied.status_code == 403


def test_etag_matching() -> None:
    assert attachments.etag_matches('"a"', '"a"')
    assert attachments.etag_matches('W/"a"', '"a"')
    assert attachments.etag_matches('"b", "a"', '"a"')
    assert attachments.etag_matches("*", '"a"')
    assert not attachments.etag_matches(None, '"a"')
    assert not attachments.etag_matches('"b"', '"a"')
