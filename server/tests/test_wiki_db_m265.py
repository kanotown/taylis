"""M265 (docs/WIKI.md §34.27): a gallery card's picture can be the drive file a url property
links to (`<server>/d/<id>`): an image, or a file with a thumbnail (a PDF's first page), shown
only to a reader who can read that file.
"""

import io
import uuid
from collections.abc import Callable

from fastapi import FastAPI
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.attachments.models import Attachment
from app.modules.users.models import User
from app.modules.wiki.databases import drive_link_id
from tests.drive_helpers import drive_settings, location, upload, workspace_root
from tests.helpers import make_user
from tests.wiki_helpers import API, add_row, create_database, prop_id, query, schema, set_cells


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (5, 6, 7)).save(out, format="PNG")
    return out.getvalue()


def test_a_drive_link_is_its_path_ending_in_d_and_an_id() -> None:
    item = uuid.uuid4()
    for value in (
        f"https://taylis.example.com/d/{item}",
        f"https://taylis.example.com/d/{str(item).upper()}/",
        f"http://localhost:9444/d/{item}?x=1#y",
        f"https://example.com/sub/d/{item}",
        f"/d/{item}",
    ):
        assert drive_link_id(value) == item, value
    others: tuple[object, ...] = (
        None,
        42,
        f"https://example.com/p/{item}",
        f"https://example.com/d/{item}/more",
        f"https://example.com/d/{item}x",
        f"https://example.com/?next=/d/{item}",
        f"d/{item}",
        f"ftp://example.com/d/{item}",
    )
    for other in others:
        assert drive_link_id(other) is None, other


async def test_a_gallery_shows_the_drive_file_a_url_cell_links_to(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    drive_settings(app)
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    lab = await workspace_root(client)
    mine = str((await location(client, "me"))["root_id"])
    poster = await upload(client, lab, "poster.png", _png())
    paper = await upload(client, lab, "thesis.pdf", b"%PDF-1.4 x")
    bare = await upload(client, lab, "notes.pdf", b"%PDF-1.4 y")
    private = await upload(client, mine, "draft.png", _png())
    gone = await upload(client, lab, "old.png", _png())
    trashed = await client.post(f"{API}/drive/items/trash", json={"item_ids": [gone["id"]]})
    assert trashed.status_code == 200, trashed.text
    # The PDF's first page as its thumbnail (the preview loop's work).
    pdf_attachment = uuid.UUID(paper["file"]["attachment_id"])
    await db.execute(
        update(Attachment)
        .where(Attachment.id == pdf_attachment)
        .values(thumbnail_key="thumbs/thesis.webp", width=300, height=420)
    )
    await db.commit()

    database = await create_database(client)
    await schema(
        client,
        database,
        {"op": "add", "name": "Poster", "type": "url"},
        {"op": "add", "name": "Note", "type": "text"},
    )
    url = prop_id(database, "Poster")
    base = "https://taylis.example.com"
    rows = {}
    for title, link in (
        ("image", f"{base}/d/{poster['id']}"),
        ("pdf", f"{base}/d/{paper['id']}/"),
        ("no thumbnail", f"{base}/d/{bare['id']}"),
        ("my drive", f"{base}/d/{private['id']}"),
        ("trashed", f"{base}/d/{gone['id']}"),
        ("elsewhere", "https://example.com/paper.pdf"),
        ("made up", f"{base}/d/{uuid.uuid4()}"),
    ):
        row = await add_row(client, database, title)
        await set_cells(client, row["id"], {url: link})
        rows[title] = row["id"]

    def covers(out: dict[str, object]) -> dict[str, object]:
        by_id = {r["id"]: r["cover"] for r in out["rows"]}  # type: ignore[attr-defined]
        return {title: by_id[row_id] for title, row_id in rows.items()}

    found = covers(await query(client, database, covers=True, cover="link", cover_prop_id=url))
    image = found["image"]
    assert isinstance(image, dict)
    assert image["attachment_id"] == poster["file"]["attachment_id"]
    assert image["width"] == poster["file"]["width"]
    assert found["pdf"] == {
        "attachment_id": str(pdf_attachment),
        "thumbnail": True,
        "width": 300,
        "height": 420,
        "offset": 0,  # a document's first page shows its top (the title)
    }
    assert image["offset"] == 50
    assert found["my drive"] is not None
    for title in ("no thumbnail", "trashed", "elsewhere", "made up"):
        assert found[title] is None, title

    # A saved gallery view; a phone asks with `covers` alone and gets the same pictures.
    response = await client.put(
        f"{API}/wiki/databases/{database['page_id']}/views/gallery",
        json={"type": "gallery", "cover": "link", "cover_prop_id": url},
    )
    assert response.status_code == 200, response.text
    saved = next(v for v in response.json()["views"] if v["id"] == "gallery")
    assert saved["cover"] == "link" and saved["cover_prop_id"] == url

    # Bob reads the database and the lab drive, not Alice's My Drive: no picture of that one.
    as_user(bob)
    seen = covers(await query(client, database, view_id="gallery", covers=True))
    assert seen["image"] == found["image"] and seen["pdf"] == found["pdf"]
    assert seen["my drive"] is None
    thumb = await client.get(f"{API}/attachments/{image['attachment_id']}/content")
    assert thumb.status_code == 200
    as_user(alice)

    # A link cover needs a url property.
    for bad in ({"cover": "link", "cover_prop_id": prop_id(database, "Note")}, {"cover": "link"}):
        refused = await client.put(
            f"{API}/wiki/databases/{database['page_id']}/views/gallery2",
            json={"type": "gallery", **bad},
        )
        assert refused.status_code == 400, refused.text
    # The url property turned into text: the gallery goes back to the body's first image.
    await schema(client, database, {"op": "retype", "id": url, "type": "text"})
    views = (await client.get(f"{API}/wiki/databases/{database['page_id']}")).json()["views"]
    gallery = next(v for v in views if v["id"] == "gallery")
    assert gallery["cover"] == "body" and gallery["cover_prop_id"] is None
