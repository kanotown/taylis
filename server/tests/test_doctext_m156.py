"""M156 (docs/WIKI.md §32, apps/shared/canvas_markdown.json `m156`): the dialect's new signs on
the server. The plain-text readings (search snippets, mention excerpts, the AI's reading of a page)
and the search indexes (migration 0143) keep the content and leave out a callout's colour word, a
toggle heading's #s, `[[toc]]`, an image's fragment and a highlight's `==`; a gallery's cover still
finds an image with a fragment; the zip import writes Notion's background colours as highlights."""

from typing import Any

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext.blocks import reading_text
from app.modules.importer.notion_export import convert_markdown
from app.modules.wiki.databases import _FIRST_IMAGE
from tests.helpers import make_user
from tests.wiki_helpers import API, Actor, create_page

IMG = "0190a2b4-0000-7000-8000-000000000001"


def test_reading_text_leaves_out_the_signs() -> None:
    body = (
        "::: callout 💡 tone=blue\n中身 tone=red\n:::\n"
        "::: callout tone=purple\nx\n:::\n"
        "::: toggle ## 開く見出し\n[[toc]]\n:::\n"
        "::: toggle #### 四つ\n:::\n"
        f"![図](attachment:{IMG}#w=60&align=center)\n"
        "==重要== と `==code==` と a == b\n"
        "```\n[[toc]]\n==x==\n```"
    )
    assert reading_text(body) == (
        "💡\n中身 tone=red\nx\n開く見出し\n#### 四つ\n"
        f"![図](attachment:{IMG})\n"
        "重要 と `==code==` と a == b\n"
        "```\n[[toc]]\n==x==\n```"
    )
    # Nothing to take out: the same string.
    plain = "ただの本文 https://example.com/a"
    assert reading_text(plain) is plain


def test_first_image_of_a_row_with_a_fragment() -> None:
    import re

    assert re.search(_FIRST_IMAGE, f"前\n![](attachment:{IMG}#w=50)") is not None
    assert re.search(_FIRST_IMAGE, f"![x](attachment:{IMG})")[1] == IMG  # type: ignore[index]


async def test_postgres_reads_the_first_image_with_a_fragment(db: AsyncSession) -> None:
    found = await db.execute(
        text("SELECT (regexp_match(:body, :pattern))[1]"),
        {"body": f"前\n![図](attachment:{IMG}#w=50&align=center)\n後", "pattern": _FIRST_IMAGE},
    )
    assert found.scalar_one() == IMG


async def test_search_finds_the_content_not_the_signs(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    body = (
        "::: callout 💡 tone=blue\nnote giraffe\n:::\n\n"
        "::: toggle ## 開く見出し\nzebra\n:::\n\n[[toc]]\n\n"
        f"![](attachment:{IMG}#w=60&align=center)\n\n"
        "==重要な締め切り== です\n"
    )
    page = await create_page(client, title="手順書", body=body)
    for q in ("giraffe", "開く見出し", "zebra", "締め切り"):
        found = (await client.get(f"{API}/search/pages", params={"q": q})).json()
        assert [h["page"]["id"] for h in found["hits"]] == [page["id"]], q
        snippet: Any = found["hits"][0]["snippet"]
        assert "tone=" not in snippet and "==" not in snippet and "[[toc]]" not in snippet, q
    for q in ("tone", "toc", "align", "center"):
        found = (await client.get(f"{API}/search/pages", params={"q": q})).json()
        assert found["hits"] == [], q


async def test_canvas_search_leaves_out_the_signs_too(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    created = await client.post(f"{API}/channels", json={"name": "lab"})
    body = "::: callout ⚠️ tone=red\n注意 zebra\n:::\n[[toc]]\n==giraffe==\n"
    response = await client.post(
        f"{API}/channels/{created.json()['id']}/canvases",
        json={"client_save_id": "3f1c1b5e-6a1b-4d8e-9a33-0b5d8f0c1a2c", "title": "C", "body": body},
    )
    assert response.status_code == 201, response.text
    for q in ("zebra", "giraffe"):
        found = (await client.get(f"{API}/search/canvases", params={"q": q})).json()
        assert len(found["hits"]) == 1, q
    for q in ("tone", "toc"):
        found = (await client.get(f"{API}/search/canvases", params={"q": q})).json()
        assert found["hits"] == [], q


def test_zip_import_writes_background_colours_as_highlights() -> None:
    # M230 (WIKI.md §34.26): with their colours, and text colours as `{red}…{/}` (M156 wrote the
    # yellow marker for every background and dropped text colours).
    out = convert_markdown(
        'a <mark class="highlight-yellow_background">重要</mark> b '
        '<mark class="highlight-red">赤い文字</mark> '
        '<mark class="highlight-blue_background"> x=1 </mark>',
        link_fn=lambda _link, _text: None,
        bare_fn=str,
        mention_fn=str,
    )
    assert out.body == "a =={yellow}重要== b {red}赤い文字{/}  x=1 \n"
