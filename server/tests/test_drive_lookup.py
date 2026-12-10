"""2026-12-10 (docs/DRIVE.md §13.4): a folder or file by its names, for the browser's
`/drive/<place>/a/b/c` address."""

import unicodedata
from collections.abc import Callable
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.users.models import User
from tests.drive_helpers import act_as, drive_settings, folder, location, upload
from tests.helpers import make_user

API = "/api/v1"


@pytest.fixture
def as_user(app: FastAPI) -> Callable[[User], None]:
    return act_as(app)


async def _locations(client: AsyncClient) -> dict[str, dict[str, object]]:
    listed = (await client.get(f"{API}/drive/locations")).json()["locations"]
    return {str(loc["kind"]): loc for loc in listed}


async def test_a_path_of_names_finds_its_folder_or_file(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    drive_settings(app)
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    lab = (await _locations(client))["workspace"]
    root = str(lab["root_id"])
    papers = await folder(client, root, "Papers")
    year = await folder(client, papers, "2026 年度")
    report = await upload(client, year, "報告.pdf", b"%PDF-1.4 x")

    def lookup(path: str, location_id: object = lab["id"]) -> str:
        return f"{API}/drive/locations/{location_id}/lookup?path={quote(path)}"

    found = await client.get(lookup("Papers/2026 年度"))
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["item"]["id"] == year and body["item"]["kind"] == "folder"
    assert [crumb["name"] for crumb in body["path"]][1:] == ["Papers"]
    # Names compare as they clash: case and the Mac's NFD do not matter; slashes around do not.
    nfd = unicodedata.normalize("NFD", "報告.pdf")
    file = await client.get(lookup(f"/papers/2026 年度/{nfd}/"))
    assert file.status_code == 200 and file.json()["item"]["id"] == report["id"]
    # The empty path is the root.
    top = await client.get(lookup(""))
    assert top.status_code == 200 and top.json()["item"]["id"] == root
    # Missing, under a file, or in the trash: not found.
    for missing in ("Papers/2025", "Papers/2026 年度/報告.pdf/x", "Nothing"):
        refused = await client.get(lookup(missing))
        assert refused.status_code == 404, missing
        assert refused.json()["error"]["code"] == "drive_item_not_found"
    trashed = await client.post(f"{API}/drive/items/trash", json={"item_ids": [papers]})
    assert trashed.status_code == 200
    assert (await client.get(lookup("Papers"))).status_code == 404
    # A name that cannot be one is refused as such.
    assert (await client.get(lookup("a/../b"))).status_code == 422

    # Someone else's マイドライブ is not mine to look into.
    mine = await location(client, "me")
    await folder(client, str(mine["root_id"]), "private")
    assert (await client.get(lookup("private", mine["id"]))).status_code == 200
    as_user(bob)
    refused = await client.get(lookup("private", mine["id"]))
    assert refused.status_code in (403, 404)
