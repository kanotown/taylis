"""M212 (docs/NOTION_SYNC.md N7, N11): Notion's blocks as the Docs' Markdown, and the API reader
(rate limit, Retry-After, errors, the token kept out of everything). No network: MockTransport."""

import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.modules.importer.notion_api import (
    NOTION_VERSION,
    FileNotFetched,
    FileTooLarge,
    NotionClient,
    NotionForbidden,
    NotionNotFound,
    NotionUnauthorized,
    NotionUnavailable,
)
from app.modules.importer.notion_blocks import Block, comment_text, render
from app.modules.importer.notion_comments import commentable
from tests.notion_fake import (
    TOKEN,
    block,
    file_block,
    mention_page,
    mention_user,
    para,
    rt,
)

KNOWN_PAGE = "a" * 32
OTHER_PAGE = "b" * 32
TAYLIS_PAGE = "0190a2b4-0000-7000-8000-00000000000a"
TARO = "11111111-2222-3333-4444-555555555555"


class Hooks:
    def __init__(self) -> None:
        self.files: dict[str, str] = {}
        self.inline: set[str] = set()

    def inline_database(self, notion_id: str) -> bool:
        return notion_id in self.inline

    def page_link(self, notion_id: str, label: str) -> str | None:
        if notion_id == KNOWN_PAGE:
            return f"[{label}](page:{TAYLIS_PAGE})"
        return None

    def person(self, user: dict[str, Any], plain: str) -> str:
        return "<@taro-uuid>" if user["id"] == TARO else plain

    def file(self, b: Block) -> str | None:
        return self.files.get(b.id)


def tree(raw: list[dict[str, Any]]) -> list[Block]:
    out = []
    for item in raw:
        kids = item.pop("_children", None)
        out.append(Block(item, tree(kids) if kids else []))
    return out


def md(raw: list[dict[str, Any]], hooks: Hooks | None = None) -> str:
    rendered = render(tree(raw), hooks or Hooks())
    # M227: the block → lines map follows every body these tests make (empty only on a mismatch)
    assert rendered.lines or not rendered.body.strip()
    return rendered.body


def test_headings_paragraphs_and_inline_forms() -> None:
    body = md(
        [
            block("heading_1", rich_text=[rt("One")]),
            block("heading_2", rich_text=[rt("Two")]),
            block("heading_3", rich_text=[rt("Three")]),
            para(
                rt("Plain "),
                rt("bold", bold=True),
                rt(" "),
                rt("it ", italic=True),
                rt("gone", strikethrough=True),
                rt(" "),
                rt("x = `y`", code=True),
                rt(" "),
                rt("site", href="https://example.com"),
                rt(" and "),
                {"type": "equation", "equation": {"expression": "E=mc^2"}, "plain_text": "E=mc^2"},
            ),
            para(rt("under", underline=True, color="red")),
            para(rt("line one\nline two")),
            para(),  # an empty paragraph is a gap, nothing else
        ]
    )
    assert body == (
        "# One\n\n## Two\n\n### Three\n\n"
        "Plain **bold** *it* ~~gone~~ `` x = `y` `` [site](https://example.com) and $E=mc^2$\n\n"
        "{red}under{/}\n\nline one\nline two\n"  # M230: a text colour
    )


def test_adjacent_runs_of_the_same_form_merge() -> None:
    assert md([para(rt("Hel", bold=True), rt("lo", bold=True), rt(" world"))]) == (
        "**Hello** world\n"
    )


def test_mentions_and_links_between_pages() -> None:
    body = md(
        [
            para(
                mention_user(TARO, "Taro"),
                rt(" and "),
                mention_user("99999999-2222-3333-4444-555555555555", "Guest"),
                rt(" see "),
                mention_page(KNOWN_PAGE, "Guide"),
                rt(" or "),
                mention_page(OTHER_PAGE, "Elsewhere"),
                rt(" and "),
                rt("this", href=f"https://www.notion.so/Guide-{KNOWN_PAGE}"),
                rt(" "),
                rt("rel", href=f"/{KNOWN_PAGE}"),
                rt(" "),
                {
                    "type": "mention",
                    "mention": {"type": "date", "date": {"start": "2026-10-07"}},
                    "plain_text": "2026-10-07",
                },
            )
        ]
    )
    assert body == (
        f"<@taro-uuid> and @Guest see [Guide](page:{TAYLIS_PAGE}) or Elsewhere and "
        f"[this](page:{TAYLIS_PAGE}) [rel](page:{TAYLIS_PAGE}) <@date:2026-10-07>\n"
    )


def test_lists_to_dos_and_their_children() -> None:
    body = md(
        [
            block(
                "bulleted_list_item",
                rich_text=[rt("a")],
                children=[block("bulleted_list_item", rich_text=[rt("a.1")])],
            ),
            block("bulleted_list_item", rich_text=[rt("b")]),
            block("numbered_list_item", rich_text=[rt("first")]),
            block("numbered_list_item", rich_text=[rt("second")]),
            para("between"),
            block("numbered_list_item", rich_text=[rt("again one")]),
            block("to_do", rich_text=[rt("open")], checked=False),
            block(
                "to_do",
                rich_text=[rt("done")],
                checked=True,
                children=[block("to_do", rich_text=[rt("inner")], checked=False)],
            ),
            block("to_do", rich_text=[], checked=False),
        ]
    )
    assert body == (
        "- a\n    - a.1\n- b\n1. first\n2. second\n\nbetween\n\n1. again one\n"
        "- [ ] open\n- [x] done\n    - [ ] inner\n- [ ] \n"
    )


def test_callouts_toggles_and_their_depth() -> None:
    body = md(
        [
            block(
                "callout",
                rich_text=[rt("Remember "), rt("this", bold=True)],
                icon={"type": "emoji", "emoji": "💡"},
                children=[
                    block(
                        "toggle",
                        rich_text=[rt("More")],
                        children=[
                            para("hidden"),
                            # a third container: a quote, as the zip import writes it
                            block(
                                "callout",
                                rich_text=[rt("deep")],
                                icon={"type": "emoji", "emoji": "⚠️"},
                            ),
                        ],
                    )
                ],
            ),
            block("callout", rich_text=[rt("No icon")], icon=None),
            # a toggle in a list item cannot open a ::: line: a list item with its content
            block(
                "bulleted_list_item",
                rich_text=[rt("item")],
                children=[block("toggle", rich_text=[rt("T")], children=[para("in")])],
            ),
        ]
    )
    assert body == (
        "::: callout 💡\nRemember **this**\n\n::: toggle More\nhidden\n\n> ⚠️ deep\n:::\n:::\n\n"
        "::: callout\nNo icon\n:::\n\n"
        "- item\n    - T\n        in\n"
    )


def test_quotes_code_equations_tables_dividers() -> None:
    body = md(
        [
            block("quote", rich_text=[rt("said\nonce")]),
            block("code", rich_text=[rt("print('```')")], language="python"),
            block("code", rich_text=[rt("plain")], language="plain text"),
            block("equation", expression="a^2 + b^2"),
            block("divider"),
            block(
                "table",
                table_width=2,
                has_column_header=True,
                children=[
                    block("table_row", cells=[[rt("Name")], [rt("Note")]]),
                    block("table_row", cells=[[rt("a|b")], [rt("x\ny", bold=True)]]),
                    block("table_row", cells=[[rt("short")]]),
                ],
            ),
        ]
    )
    assert body == (
        "> said\n> once\n\n````python\nprint('```')\n````\n\n```\nplain\n```\n\n"
        "$$\na^2 + b^2\n$$\n\n---\n\n"
        "| Name | Note |\n| --- | --- |\n| a\\|b | **x y** |\n| short |  |\n"
    )


def test_files_bookmarks_embeds_and_sub_pages() -> None:
    hooks = Hooks()
    image = file_block("image", "https://files.example/a/photo.png?sig=1", caption="Fig")
    hooks.files[image["id"].replace("-", "")] = "![Fig](attachment:att-1)"
    missing = file_block("pdf", "https://files.example/b/paper.pdf?sig=1", name="paper.pdf")
    body = md(
        [
            image,
            missing,  # could not be fetched: its name (reported by the sync)
            block(
                "image", type="external", external={"url": "https://img.example/x.png"}, caption=[]
            ),
            block(
                "file", type="external", external={"url": "https://e.example/f.zip"}, name="f.zip"
            ),
            block("bookmark", url="https://example.com/read", caption=[rt("Read")]),
            block("embed", url="https://youtube.example/v", caption=[]),
            block("link_preview", url=f"https://www.notion.so/x-{KNOWN_PAGE}"),
            block("child_page", id=KNOWN_PAGE, title="Guide"),
            block("child_database", id=OTHER_PAGE, title="Papers"),
            block("link_to_page", type="page_id", page_id=KNOWN_PAGE),
        ],
        hooks,
    )
    assert body == (
        "![Fig](attachment:att-1)\n\npaper.pdf\n\n[https://img.example/x.png](https://img.example/x.png)\n\n"
        "[f.zip](https://e.example/f.zip)\n\nhttps://example.com/read\n\nRead\n\n"
        "https://youtube.example/v\n\n"  # M220: an embed is a URL line (a card)
        f"[https://www.notion.so/x-{KNOWN_PAGE}](page:{TAYLIS_PAGE})\n\n"
        f"[Guide](page:{TAYLIS_PAGE})\n\nPapers\n\n[無題](page:{TAYLIS_PAGE})\n"
    )


def test_synced_blocks_columns_and_what_is_left_out() -> None:
    rendered = render(
        tree(
            [
                block("synced_block", synced_from=None, children=[para("shared text")]),
                block(
                    "column_list",
                    children=[
                        block("column", children=[para("left")]),
                        block("column", children=[para("right")]),
                    ],
                ),
                block("table_of_contents", color="default"),
                block("button"),
                block("meeting_notes"),
                block("unsupported"),
            ]
        ),
        Hooks(),
    )
    # M156: the table of contents is the Docs' own `[[toc]]`.
    assert rendered.body == "shared text\n\nleft\n\nright\n\n[[toc]]\n"
    assert "目次" not in rendered.unsupported
    assert rendered.unsupported["ボタン"] == 1
    assert rendered.unsupported["会議メモ（AI）"] == 1
    assert rendered.unsupported["API で読めないブロック"] == 1


def test_unresolved_links_are_reported() -> None:
    rendered = render(
        tree(
            [
                para(mention_page(OTHER_PAGE, "Elsewhere")),
                block("child_page", id=OTHER_PAGE, title="X"),
            ]
        ),
        Hooks(),
    )
    assert rendered.unresolved == [f"https://www.notion.so/{OTHER_PAGE}"] * 2


# --- the reader ----------------------------------------------------------------------------------


class Clock:
    """A clock that moves only when the client sleeps."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def client_with(handler: Any, clock: Clock) -> NotionClient:
    return NotionClient(
        TOKEN, transport=httpx.MockTransport(handler), sleep=clock.sleep, clock=clock
    )


async def test_requests_are_spaced_and_carry_the_pinned_version() -> None:
    clock = Clock()
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"object": "user", "id": "x"})

    async with client_with(handler, clock) as client:
        for _ in range(7):
            await client.me()
    assert len(seen) == 7 and client.requests == 7
    assert seen[0].headers["notion-version"] == NOTION_VERSION == "2026-03-11"
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"
    # 3 a second on average: 6 waits of 1/3 s after the first request
    assert sum(clock.slept) == pytest.approx(2.0)


async def test_a_429_waits_its_retry_after_and_server_errors_are_tried_again() -> None:
    clock = Clock()
    answers = [429, 503, 200]

    def handler(request: httpx.Request) -> httpx.Response:
        status = answers.pop(0)
        if status == 429:
            return httpx.Response(429, json={"code": "rate_limited"}, headers={"Retry-After": "7"})
        if status == 503:
            return httpx.Response(503, json={"code": "service_unavailable"})
        return httpx.Response(200, json={"results": [{"id": "p"}], "has_more": False})

    async with client_with(handler, clock) as client:
        assert await client.search() == [{"id": "p"}]
    assert 7.0 in clock.slept or sum(clock.slept) >= 7.0
    assert client.waited_for_rate_limit == 7.0
    assert client.requests == 3


async def test_errors_by_status_and_the_token_never_shows(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    clock = Clock()
    status = [401]

    def handler(request: httpx.Request) -> httpx.Response:
        if status[0] == 0:
            raise httpx.ConnectError(f"refused {request.headers}", request=request)
        return httpx.Response(status[0], json={"code": "x_code", "message": f"bad {TOKEN}"})

    async with client_with(handler, clock) as client:
        with pytest.raises(NotionUnauthorized) as unauthorized:
            await client.me()
        status[0] = 403
        with pytest.raises(NotionForbidden):
            await client.users()
        status[0] = 404
        with pytest.raises(NotionNotFound):
            await client.page("a" * 32)
        status[0] = 0
        with pytest.raises(NotionUnavailable) as down:
            await client.me()
        with pytest.raises(Exception, match="invalid_id"):
            await client.page("../../users")
    for text in [caplog.text, str(unauthorized.value), str(down.value), repr(client)]:
        assert TOKEN not in text and TOKEN[4:20] not in text
    assert unauthorized.value.code == "x_code"


async def test_files_come_without_the_token_and_within_the_limit(tmp_path: Path) -> None:
    clock = Clock()

    def handler(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        if request.url.path.endswith("big.bin"):
            return httpx.Response(200, content=b"x" * 5000)
        if request.url.path.endswith("gone.bin"):
            return httpx.Response(403)
        return httpx.Response(200, content=b"hello")

    async with client_with(handler, clock) as client:
        size = await client.download("https://files.example/a/ok.txt?sig=1", tmp_path / "a", 1000)
        assert size == 5 and (tmp_path / "a").read_bytes() == b"hello"
        with pytest.raises(FileTooLarge):
            await client.download("https://files.example/a/big.bin", tmp_path / "b", 1000)
        with pytest.raises(FileNotFetched, match="http_403"):
            await client.download("https://files.example/a/gone.bin", tmp_path / "c", 1000)
        for refused in (
            "http://files.example/a/ok.txt",
            "https://127.0.0.1/a",
            "file:///etc/passwd",
        ):
            with pytest.raises(FileNotFetched, match="link_not_allowed"):
                await client.download(refused, tmp_path / "d", 1000)


def test_m156_colours_toggle_headings_bookmarks_highlights() -> None:
    """M156 (docs/WIKI.md §32): what the Docs' dialect now holds of Notion's blocks."""
    rendered = render(
        tree(
            [
                block(
                    "callout",
                    rich_text=[rt("Blue")],
                    icon={"type": "emoji", "emoji": "💡"},
                    color="blue_background",
                ),
                block("callout", rich_text=[rt("Red text")], icon=None, color="red"),
                # gray is the colour every new callout has: none (the icon decides)
                block("callout", rich_text=[rt("Plain")], icon=None, color="gray_background"),
                block(
                    "heading_2",
                    rich_text=[rt("Details")],
                    is_toggleable=True,
                    children=[para("inside"), block("table_of_contents", color="default")],
                ),
                block("heading_3", rich_text=[rt("Open")], is_toggleable=False),
                block(
                    "bulleted_list_item",
                    rich_text=[rt("item")],
                    children=[
                        block(
                            "heading_1",
                            rich_text=[rt("In a list")],
                            is_toggleable=True,
                            children=[para("x")],
                        ),
                        block("table_of_contents", color="default"),
                    ],
                ),
                block("bookmark", url="https://example.com/paper", caption=[]),
                block("bookmark", url="https://example.com/end.", caption=[]),
                block("link_preview", url="https://github.com/org/repo/pull/1"),
                para(
                    rt("a "),
                    rt("marked", color="yellow_background"),
                    rt(" and "),
                    rt("bold marked", bold=True, color="yellow_background"),
                    rt(" and "),
                    rt("a=b", color="blue_background"),
                    rt(" and "),
                    rt("red text", color="red"),
                ),
            ]
        ),
        Hooks(),
    )
    assert rendered.body == (
        "::: callout 💡 tone=blue\nBlue\n:::\n\n::: callout tone=red\nRed text\n:::\n\n"
        "::: callout\nPlain\n:::\n\n"
        "::: toggle ## Details\ninside\n\n[[toc]]\n:::\n\n### Open\n\n"
        "- item\n    # In a list\n\n    x\n\n"
        "https://example.com/paper\n\n[https://example.com/end.](https://example.com/end.)\n\n"
        "https://github.com/org/repo/pull/1\n\n"
        "a =={yellow}marked== and **bold marked** and a=b and {red}red text{/}\n"
    )
    assert rendered.unsupported["目次（リストの中）"] == 1
    # M220: what the Docs could not hold is counted (M230: a text colour no longer)
    assert rendered.dropped == {
        "background:yellow": 1,  # on bold text: no highlight
        "background:blue": 1,  # holds "=": no highlight
        "toc_in_list": 1,
        "nested_toggle": 1,  # the toggle heading in a list item
    }


def date_mention(start: str, end: str | None = None) -> dict[str, Any]:
    return {
        "type": "mention",
        "mention": {"type": "date", "date": {"start": start, "end": end, "time_zone": None}},
        "annotations": {},
        "plain_text": start,
        "href": None,
    }


def test_m220_inline_databases_embeds_dates_and_what_is_counted() -> None:
    """M220 (docs/WIKI.md §34.3-1): what the converter now maps, and what it counts."""
    hooks = Hooks()
    hooks.inline.add(KNOWN_PAGE)
    rendered = render(
        tree(
            [
                block("child_database", id=KNOWN_PAGE, title="Papers"),
                block(
                    "bulleted_list_item",
                    rich_text=[rt("in a list")],
                    children=[block("child_database", id=KNOWN_PAGE, title="Papers")],
                ),
                block("child_database", id=OTHER_PAGE, title="Elsewhere"),
                block("embed", url="https://www.youtube.com/watch?v=x", caption=[rt("Talk")]),
                block(
                    "embed",
                    url="https://maps.example/p",
                    caption=[rt("https://maps.example/p")],
                ),
                block("embed", url="https://slides.example/end.", caption=[]),
                block(
                    "video", type="external", external={"url": "https://youtu.be/abc"}, caption=[]
                ),
                block(
                    "image",
                    type="external",
                    external={"url": "https://img.example/x.png"},
                    caption=[],
                ),
                para(
                    rt("Due "),
                    date_mention("2026-12-03"),
                    rt(", call "),
                    date_mention("2026-12-03T06:00:00.000Z"),
                    rt(", trip "),
                    date_mention("2026-12-24", "2026-12-26"),
                    rt(" "),
                    {
                        "type": "mention",
                        "mention": {"type": "template_mention", "template_mention": {}},
                        "annotations": {},
                        "plain_text": "@Today",
                        "href": None,
                    },
                ),
                block("paragraph", rich_text=[rt("red block")], color="red"),
                block("heading_2", rich_text=[rt("Tinted")], color="blue_background"),
                block("callout", rich_text=[rt("toned")], icon=None, color="green_background"),
                block(
                    "column_list",
                    children=[
                        block("column", children=[para(rt("a", underline=True))]),
                        block("column", children=[para("b")]),
                    ],
                ),
                block("synced_block", synced_from=None, children=[para("copied")]),
                block("breadcrumb"),
                block("ai_block"),
                block("some_new_block"),
            ]
        ),
        hooks,
    )
    assert rendered.body == (
        f"![Papers](page:{TAYLIS_PAGE})\n\n- in a list\n    [Papers](page:{TAYLIS_PAGE})\n\n"
        "Elsewhere\n\nhttps://www.youtube.com/watch?v=x\n\nTalk\n\nhttps://maps.example/p\n\n"
        "[https://slides.example/end.](https://slides.example/end.)\n\nhttps://youtu.be/abc\n\n"
        "[https://img.example/x.png](https://img.example/x.png)\n\n"
        "Due <@date:2026-12-03>, call <@date:2026-12-03T15:00+09:00>, trip <@date:2026-12-24> "
        "@Today\n\n"
        "{red}red block{/}\n\n## =={blue}Tinted==\n\n::: callout tone=green\ntoned\n:::\n\n"
        "a\n\nb\n\ncopied\n"
    )
    assert rendered.dropped == {
        "unresolved_link": 1,
        "embed:youtube.com": 1,
        "embed:maps.example": 1,
        "embed:slides.example": 1,
        "embed:youtu.be": 1,
        "external_file:image": 1,
        "date_range": 1,
        "template_mention": 1,
        "columns": 1,
        "underline": 1,
        "synced_block": 1,
        "block:breadcrumb": 1,
        "block:ai_block": 1,
        "block:some_new_block": 1,
    }


def test_m222_a_linked_database_is_an_embed_of_the_page_view() -> None:
    linked, form, database = "c" * 32, "d" * 32, "0190a2b4-0000-7000-8000-00000000000d"

    class Linked(Hooks):
        def linked_database(self, notion_id: str) -> tuple[str, str | None] | None:
            return {linked: (database, "n0123"), form: (database, None)}.get(notion_id)

    body = md(
        [
            block("child_database", id=linked, title="Drafts [mine]"),
            block("child_database", id=form, title="Ask"),
            block(
                "bulleted_list_item",
                rich_text=[rt("in a list")],
                children=[block("child_database", id=linked, title="Drafts")],
            ),
            block("child_database", id=OTHER_PAGE, title="Elsewhere"),
        ],
        Linked(),
    )
    lines = body.split("\n")
    assert f"![Drafts \uff3bmine\uff3d](page:{database}#view=n0123)" in lines
    assert f"[Ask](page:{database})" in lines  # a view the Docs do not make: the link
    assert f"    [Drafts](page:{database})" in lines  # no embed in a list item
    assert "Elsewhere" in lines  # not a linked database the sync knows


# --- M227: which lines each block became (comments on blocks), a comment's text ----------------


def _ids(n: int) -> list[str]:
    return [f"{k:032x}" for k in range(0x227000, 0x227000 + n)]


def test_m227_each_block_knows_its_lines() -> None:
    ids = _ids(21)
    heading, gap, item, inside, nxt, toggle, hidden, quote, deeper, callout = ids[:10]
    ctoggle, deep, table, row1, row2, button, columns, column, in_column, synced = ids[10:20]
    copied = ids[20]
    raw = [
        block("heading_2", id=heading, rich_text=[rt("Plan")]),
        block("paragraph", id=gap, rich_text=[rt("one\n\n\n\nfour")]),
        block(
            "bulleted_list_item",
            [block("paragraph", id=inside, rich_text=[rt("inside")])],
            id=item,
            rich_text=[rt("item")],
        ),
        block("bulleted_list_item", id=nxt, rich_text=[rt("next")]),
        block(
            "toggle",
            [block("paragraph", id=hidden, rich_text=[rt("hidden")])],
            id=toggle,
            rich_text=[rt("More")],
        ),
        block(
            "quote",
            [block("paragraph", id=deeper, rich_text=[rt("deeper")])],
            id=quote,
            rich_text=[rt("said")],
        ),
        block(
            "callout",
            [
                block(
                    "toggle",
                    [block("callout", id=deep, rich_text=[rt("deep")])],
                    id=ctoggle,
                    rich_text=[rt("t")],
                )
            ],
            id=callout,
            rich_text=[rt("note")],
            icon={"type": "emoji", "emoji": "💡"},
        ),
        block(
            "table",
            [
                block("table_row", id=row1, cells=[[rt("a")], [rt("b")]]),
                block("table_row", id=row2, cells=[[rt("c")], [rt("d")]]),
            ],
            id=table,
            table_width=2,
        ),
        block("button", id=button),
        block(
            "column_list",
            [
                block(
                    "column",
                    [block("paragraph", id=in_column, rich_text=[rt("in column")])],
                    id=column,
                )
            ],
            id=columns,
        ),
        block(
            "synced_block",
            [block("paragraph", id=copied, rich_text=[rt("shared words")])],
            id=synced,
            synced_from=None,
        ),
    ]
    rendered = render(tree(raw), Hooks())
    lines = rendered.body.split("\n")

    def text(bid: str) -> list[str]:
        first, last = rendered.lines[bid]
        return lines[first : last + 1]

    assert text(heading) == ["## Plan"]
    assert text(gap) == ["one", "", "", "four"]  # three empty lines are two in the body
    assert text(item) == ["- item", "    inside"] and text(inside) == ["    inside"]
    assert text(nxt) == ["- next"]
    assert text(toggle) == ["::: toggle More", "hidden", ":::"] and text(hidden) == ["hidden"]
    assert text(quote) == ["> said", ">", "> deeper"] and text(deeper) == ["> deeper"]
    assert text(callout)[0] == "::: callout 💡" and text(callout)[-1] == ":::"
    assert text(ctoggle)[0] == "::: toggle t" and text(deep) == ["> deep"]  # too deep: a quote
    assert text(table) == ["| a | b |", "| --- | --- |", "| c | d |"]
    assert text(row1) == ["| a | b |"] and text(row2) == ["| c | d |"]
    assert button not in rendered.lines  # wrote nothing
    assert text(columns) == text(column) == text(in_column) == ["in column"]
    assert text(synced) == text(copied) == ["shared words"]
    # every line of the body that is not empty belongs to a block
    owned = {n for first, last in rendered.lines.values() for n in range(first, last + 1)}
    assert all(n in owned for n, line in enumerate(lines) if line)


def test_m227_a_comment_is_in_the_message_dialect() -> None:
    text = comment_text(
        [
            rt("Hi "),
            rt("bold", bold=True),
            rt(" marked", color="yellow_background"),
            rt(" red", color="red"),
            rt(" "),
            mention_user(TARO, "Taro"),
            rt(" and "),
            mention_page(OTHER_PAGE, "Elsewhere"),
            rt("\nnext line "),
            rt("code", code=True),
        ],
        Hooks(),
    )
    assert text == "Hi **bold** marked red <@taro-uuid> and Elsewhere\nnext line `code`"


def test_m227_the_blocks_whose_comments_are_asked() -> None:
    a, b, c, d, e, f, g, h, own = _ids(9)
    blocks = tree(
        [
            block("paragraph", id=a, rich_text=[rt("x")]),
            block("child_page", id=b, title="Sub"),
            block(
                "column_list",
                [block("column", [block("paragraph", id=d, rich_text=[rt("y")])], id=c)],
                id=e,
            ),
            block(
                "synced_block",
                [block("paragraph", id=f, rich_text=[rt("copy")])],
                id=g,
                synced_from={"block_id": own},
            ),
            block(
                "synced_block",
                [block("paragraph", id=h, rich_text=[rt("own")])],
                id=own,
                synced_from=None,
            ),
        ]
    )
    assert commentable(blocks) == [a, d, h]
