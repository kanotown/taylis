"""M230 (docs/WIKI.md §34.26, apps/shared/inline-format.json `color`): text colours `{red}…{/}` and
background colours `=={red}…==` on the server. The plain-text readings (search snippets, mention
excerpts, the AI's and MCP's reading of a page) keep the words and leave out the colours' signs; the
search indexes (migration 0151) do not take a colour's name for a word; Notion's colours become the
dialect's (the API sync: a run's colour, a block's colour on its text; the zip import: the export's
`<mark class="highlight-…">`), and the converter's version makes every synced page read again."""

import json
from pathlib import Path
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext.anchors import visible_line
from app.core.doctext.blocks import BODY_SQL, reading_text
from app.modules.importer.notion_blocks import Block, comment_text, inline_text, render
from app.modules.importer.notion_export import convert_markdown
from app.modules.importer.notion_sync import CONVERTER
from tests.helpers import make_user
from tests.notion_fake import block, file_block, para, rt
from tests.wiki_helpers import API, Actor, create_page

SHARED = json.loads(
    (Path(__file__).parents[2] / "apps" / "shared" / "inline-format.json").read_text("utf-8")
)
TARO = "11111111-2222-3333-4444-555555555555"


class Hooks:
    def inline_database(self, notion_id: str) -> bool:
        return False

    def page_link(self, notion_id: str, label: str) -> str | None:
        return None

    def person(self, user: dict[str, Any], plain: str) -> str:
        return "<@taro-uuid>" if user["id"] == TARO else plain

    def file(self, b: Block) -> str | None:
        return None


def md(raw: list[dict[str, Any]]) -> tuple[str, dict[str, int]]:
    rendered = render([Block(item, []) for item in raw], Hooks())
    return rendered.body, dict(rendered.dropped)


# --- readings ---------------------------------------------------------------------------------


def test_reading_text_follows_the_shared_cases() -> None:
    cases = [c for c in SHARED["color"]["cases"] if "reading" in c]
    assert len(cases) >= 15
    for case in cases:
        assert reading_text(case["line"]) == case["reading"], case["name"]


def test_reading_text_keeps_code_and_fenced_code() -> None:
    body = "{red}`x{/}`{/} と ``{blue}a{/}``\n```\n{red}x{/}\n```\n=={green}背景==\n"
    assert reading_text(body) == "`x{/}` と ``{blue}a{/}``\n```\n{red}x{/}\n```\n背景\n"
    plain = "{ただの波括弧} と {x}"
    assert reading_text(plain) == plain


def test_visible_line_leaves_out_the_colours() -> None:
    assert visible_line("- これは{red}**重要**{/}で=={blue}背景==") == "これは**重要**で==背景=="


# --- the search indexes --------------------------------------------------------------------------


async def test_postgres_drops_the_colours_signs(db: AsyncSession) -> None:
    found = await db.execute(
        text("SELECT regexp_replace(:body, :pattern, '', 'gn')"),
        {"body": "{red}赤{/} と =={blue}青== と {teal}x{/}", "pattern": BODY_SQL},
    )
    assert found.scalar_one() == "赤 と ==青== と {teal}x"


async def test_search_finds_the_words_not_the_colours(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    body = "注意：{red}**giraffe** の締め切り{/}\n\n=={blue}zebra crossing==\n"
    page = await create_page(client, title="手順書", body=body)
    for q in ("giraffe", "zebra", "締め切り"):
        found = (await client.get(f"{API}/search/pages", params={"q": q})).json()
        assert [h["page"]["id"] for h in found["hits"]] == [page["id"]], q
        snippet: Any = found["hits"][0]["snippet"]
        assert "{red}" not in snippet and "{/}" not in snippet and "{blue}" not in snippet, q
    for q in ("red", "blue"):
        found = (await client.get(f"{API}/search/pages", params={"q": q})).json()
        assert found["hits"] == [], q


# --- Notion's API -------------------------------------------------------------------------------


def test_text_colours_over_runs_with_their_marks_links_and_people() -> None:
    person = {
        "type": "mention",
        "mention": {"type": "user", "user": {"object": "user", "id": TARO}},
        "annotations": {"color": "blue"},
        "plain_text": "@Taro",
        "href": None,
    }
    body, dropped = md(
        [
            para(
                rt("注意："),
                rt("重要", bold=True, color="red"),
                rt("な点", color="red"),
                rt(" と "),
                rt("資料", href="https://example.com/a", color="blue"),
                person,
            ),
            para(rt("一行目\n二行目 ", color="green")),
            para(rt("{red}は文字", color="purple"), rt(" {/}")),
        ]
    )
    assert body == (
        "注意：{red}**重要**な点{/} と {blue}[資料](https://example.com/a)<@taro-uuid>{/}\n\n"
        "{green}一行目{/}\n{green}二行目{/} \n\n"
        "{purple}\\{red}は文字{/} \\{/}\n"
    )
    assert dropped == {}


def test_background_colours_and_what_cannot_hold_one() -> None:
    body, dropped = md(
        [
            para(
                rt("黄", color="yellow_background"),
                rt(" "),
                rt("赤", color="red_background"),
                rt(" "),
                rt("太字", bold=True, color="blue_background"),
                rt(" "),
                rt("a=b", color="gray_background"),
            )
        ]
    )
    assert body == "=={yellow}黄== =={red}赤== **太字** a=b\n"
    assert dropped == {"background:blue": 1, "background:gray": 1}


def test_a_blocks_colour_is_on_its_texts_default_items() -> None:
    body, dropped = md(
        [
            block("paragraph", rich_text=[rt("全部"), rt("緑", color="green")], color="red"),
            block("heading_2", rich_text=[rt("見出し")], color="orange"),
            block("bulleted_list_item", rich_text=[rt("項目")], color="pink_background"),
            block("quote", rich_text=[rt("引用", bold=True)], color="brown_background"),
            block("toggle", rich_text=[rt("開く")], color="gray"),
            block("callout", rich_text=[rt("箱")], icon=None, color="red_background"),
        ]
    )
    assert body == (
        "{red}全部{/}{green}緑{/}\n\n## {orange}見出し{/}\n\n- =={pink}項目==\n\n> **引用**\n\n"
        "::: toggle {gray}開く{/}\n:::\n\n::: callout tone=red\n箱\n:::\n"
    )
    # A block's colour is written now; a background on bold text cannot be a highlight.
    assert dropped == {"background:brown": 1}


def test_a_date_chip_keeps_its_colour() -> None:
    chip = {
        "type": "mention",
        "mention": {"type": "date", "date": {"start": "2026-12-04", "end": None}},
        "annotations": {"color": "red", "bold": True},
        "plain_text": "2026-12-04",
        "href": None,
    }
    body, _ = md([para(rt("締切 "), chip)])
    assert body == "締切 {red}<@date:2026-12-04>{/}\n"


def test_comments_text_properties_and_captions_have_no_colours() -> None:
    items = [rt("赤", color="red"), rt("背景", color="blue_background")]
    assert comment_text(items, Hooks()) == "赤背景"
    assert inline_text(items, Hooks(), colors=False) == "赤背景"
    assert inline_text(items, Hooks()) == "{red}赤{/}=={blue}背景=="
    image = file_block("image", "https://files.example/x.png", caption="図")
    image["image"]["caption"] = [rt("図", color="red")]
    image["image"]["type"] = "external"
    image["image"]["external"] = {"url": "https://files.example/x.png"}
    body, _ = md([image])
    assert body == "[図](https://files.example/x.png)\n"


def test_the_converter_version_reads_every_page_again() -> None:
    assert CONVERTER == "6"


# --- the zip import -----------------------------------------------------------------------------


def test_zip_import_writes_colours() -> None:
    out = convert_markdown(
        'a <span class="highlight-red">赤い {/} 文字</span> と '
        '<mark class="highlight-purple_background">紫</mark> と '
        '<mark class="highlight-default">既定</mark> と <mark class="highlight-teal">x</mark>',
        link_fn=lambda _link, _text: None,
        bare_fn=str,
        mention_fn=str,
    )
    assert out.body == "a {red}赤い \\{/} 文字{/} と =={purple}紫== と 既定 と x\n"
