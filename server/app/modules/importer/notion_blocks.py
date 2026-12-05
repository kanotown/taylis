"""Notion API blocks as the Docs' Markdown (M212, docs/NOTION_SYNC.md N7).

Pure functions: the sync (notion_sync.py) reads the blocks of a page (children included) and hands
them here with three hooks — a link to another Notion page or database, a person, a file the page
holds — and gets the body back. The forms are the zip import's (notion_export.convert_markdown, M125
and M149), so a page looks the same whichever way it came in:

- headings ``#`` to ``####``, paragraphs, ``- `` and ``1. `` lists, ``- [ ]`` / ``- [x]`` to-dos
  (children four spaces in, as Notion's export writes them), quotes ``> ``, fenced code, ``$$``
  equations, Markdown tables (the first row is the header), ``---`` dividers;
- callouts ``::: callout <icon>`` … ``:::`` and toggles ``::: toggle <summary>`` … ``:::``, two deep
  at most; deeper, or inside a list item or a quote (where a ``:::`` line cannot start), a callout
  is a quote ``> <icon> text`` and a toggle a list item with its content one level down;
- M156 (docs/WIKI.md §32): a callout's colour is its ``tone=`` (``tone=blue`` after the icon;
  the background and the text colours alike, ``default`` none), a toggleable heading of level 1 to
  3 a toggle heading ``::: toggle ## 見出し`` (where a container may open; else, as before, the
  heading and its content after it), a bookmark or a link preview its URL alone on its line (the
  Docs draw it as a card; its caption on a line of its own after it), a table of contents
  ``[[toc]]``, and text with a background colour and no other form ``==text==``;
- images and files of the page: what the file hook writes (``![<caption>](attachment:…)``); a file
  kept elsewhere (an outside link) is a link to it, as are embeds;
- sub-pages and databases: a link line ``[title](page:…)`` where Notion has them (the hook knows
  the Taylis page); synced blocks are copied, columns are one after another;
- inline: ``**bold**``, ``*italic*``, ``~~strike~~``, `` `code` ``, links, ``$inline math$``;
  people through the person hook (``<@uuid>`` or ``@name``); links to pages and databases
  through the page hook (the Notion URL stays when the page is not synced). Underline has no
  Markdown and goes (M156: a background colour is a highlight, see above);
- M230 (docs/WIKI.md §34.26): a text colour (``annotations.color`` ``red``) is ``{red}…{/}``
  over its run, marks, links, mentions and chips inside, on each line; a background colour
  (``red_background``) ``=={red}text==`` on plain text (on text with marks, a link or a mention
  it cannot be one and is counted); a block's own colour (a paragraph's, a heading's, a list
  item's, a quote's, a toggle's) is the colour of its text's items of the default colour; braces
  typed as text that would read as a colour are written ``\\{``. A comment (the message dialect)
  and a text property (plain text) get no colours.

What has no place in the Docs (WIKI.md §6.5: buttons, AI blocks, breadcrumbs, meeting notes,
templates, blocks the API does not support) is counted, not written.

M222 (docs/WIKI.md §34.3-3): a linked database (a ``child_database`` that shows another database
through its own views, the hook says which) is the embed of that database with the page's own view
``![title](page:<database>#view=<id>)``.

M220 (docs/WIKI.md §34.3-1): an inline database (``child_database`` whose database Notion shows
inline, the hook says which) is the Docs' database embed ``![title](page:…)`` (a line of its own,
WIKI.md §26.1; in a list item or a quote, where an embed cannot be, the link line as before); an
embed, and a video kept elsewhere, is its URL alone on its line like a bookmark (a card in the
Docs; M223 plays the allowed ones); a date mention is readable text (``2026-12-03``,
``2026-12-03 15:00`` in the lab's zone, a range ``… → …``). M233 (docs/WIKI.md §34.24): in a page
a date mention is the Docs' date chip ``<@date:2026-12-03>`` / ``<@date:2026-12-03T15:00+09:00>``
(the time in the lab's zone; a range keeps its start and is counted ``date_range``; a chip holds
no bold or italic); a comment (the message dialect) keeps the readable text. And every form
the Docs cannot hold is counted by a short code in `Rendered.dropped` (the run's report,
NOTION_SYNC.md §4.9): background colours on text that cannot be ``==…==`` (``background:<colour>``;
M230: text colours, other background colours and block colours are written now — before, they
were ``text_color:<colour>``, ``background:<colour>`` and ``block_color:<colour>`` /
``block_background:<colour>``, which only a comment's rich text still counts), underline, columns,
synced blocks, embeds by host (``embed:<host>``; M223: not an allowed provider's URL on its line,
which the Docs now show as its click-to-load embed, app/core/embeds.py), files kept elsewhere
(``external_file:<kind>``),
date ranges and template mentions, the blocks left out (``block:<type>``), containers nested past
what the Docs hold, a table of contents in a list, links to pages the sync does not have.

M227 (docs/WIKI.md §34.3-8, NOTION_SYNC.md §4.12): `Rendered.lines` says which lines of the body
each block became (its children's included), so a Notion comment on a block becomes a comment on
those lines; `comment_text` writes a comment's rich text in the message dialect (no highlight).
"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from typing import Any, Protocol
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from app.core.doctext import dates
from app.core.embeds import embed_for
from app.modules.importer.notion_export import MAX_CONTAINER_DEPTH, label_text

NOTION_PAGE_URL = re.compile(
    r"^(?:https?://(?:www\.)?notion\.(?:so|site)/|/)(?:[^\s?#]*?-)?(?P<id>[0-9a-f]{32})(?:[?#].*)?$",
    re.I,
)
LIST_TYPES = ("bulleted_list_item", "numbered_list_item", "to_do")
FILE_TYPES = ("image", "file", "pdf", "video", "audio")
UNSUPPORTED_NAMES = {
    "breadcrumb": "パンくずリスト",
    "template": "テンプレートボタン",
    "button": "ボタン",
    "meeting_notes": "会議メモ（AI）",
    "transcription": "会議メモ（AI）",
    "ai_block": "AI ブロック",
    "unsupported": "API で読めないブロック",
}


LAB_ZONE = ZoneInfo("Asia/Tokyo")
# M220: video blocks kept elsewhere are their URL line (a card) like embeds.
LINE_FILE_TYPES = ("video",)


# M156: the colours a callout may have (apps/shared/canvas_markdown.json `m156.tones`).
CALLOUT_TONES = ("gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red")
# A URL the Docs read whole as a bare URL (inline-format.json): no space, `<`, `>` or full-width
# mark in it, no closing mark at its end, its own parentheses and brackets balanced.
_BARE_URL = re.compile(r"https?://[^\s<>\u3000-\u303f\uff00-\uffef]+")


def compact(value: str) -> str:
    return value.replace("-", "").lower()


def tone_of(color: Any) -> str | None:
    """M156: a Notion colour (``blue``, ``blue_background``) as a callout's tone; None for the
    default, for gray (Notion's own callout colour, every new callout has it: the icon decides as
    before) and anything else."""
    name = str(color or "").removesuffix("_background")
    return name if name in CALLOUT_TONES and name != "gray" else None


def host_of(url: str) -> str:
    """M220: the host an embed comes from, for the report (``youtube.com``; "?" when none)."""
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        host = ""
    host = host.lower().removeprefix("www.").removeprefix("m.")
    return host[:60] or "?"


def date_text(value: Any, zone: tzinfo = LAB_ZONE) -> str | None:
    """M220: a date mention as readable text: ``2026-12-03``, with a time ``2026-12-03 15:00``
    (in `zone`), a range ``start → end``. None when it is not a date."""
    if not isinstance(value, dict) or not isinstance(value.get("start"), str):
        return None

    def one(raw: str) -> str | None:
        if "T" not in raw:
            return raw[:10] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw[:10]) else None
        try:
            at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        if at.tzinfo is None:
            at = at.replace(tzinfo=zone)
        return at.astimezone(zone).strftime("%Y-%m-%d %H:%M")

    start = one(value["start"])
    if start is None:
        return None
    end = one(value["end"]) if isinstance(value.get("end"), str) and value["end"] else None
    return f"{start} → {end}" if end else start


def date_value(value: Any, zone: tzinfo = LAB_ZONE) -> tuple[str, bool] | None:
    """M233: a date mention as the value of a Docs date chip (``<@date:value>``): its day, or with
    a time the instant in `zone` to the minute (a time without an offset — Notion's `time_zone` —
    is in that zone, else in `zone`); and whether it was a range (its end is dropped). None when
    it is not a date."""
    if not isinstance(value, dict) or not isinstance(value.get("start"), str):
        return None
    raw = value["start"]
    if "T" not in raw:
        day = raw[:10]
        if dates.parse(day) is None or len(raw) != 10:
            return None
        parsed: str = day
    else:
        try:
            at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        if at.tzinfo is None:
            named = value.get("time_zone")
            try:
                at = at.replace(
                    tzinfo=ZoneInfo(named) if isinstance(named, str) and named else zone
                )
            except (KeyError, ValueError):
                at = at.replace(tzinfo=zone)
        at = at.astimezone(zone).replace(second=0, microsecond=0)
        parsed = dates.format_value(at.date(), at)
        if dates.parse(parsed) is None:
            return None
    return parsed, bool(value.get("end"))


def bare_url(url: str) -> bool:
    """M156: whether `url` on a line of its own reads back as that URL (a bookmark)."""
    return (
        _BARE_URL.fullmatch(url) is not None
        and url[-1] not in ".,:;!?'\"…"
        and url.count(")") <= url.count("(")
        and url.count("]") <= url.count("[")
    )


@dataclass
class Block:
    """A block and its children (read by the sync)."""

    data: dict[str, Any]
    children: list["Block"] = field(default_factory=list)

    @property
    def type(self) -> str:
        kind = self.data.get("type")
        return kind if isinstance(kind, str) else "unsupported"

    @property
    def id(self) -> str:
        return compact(str(self.data.get("id", "")))

    @property
    def value(self) -> dict[str, Any]:
        value = self.data.get(self.type)
        return value if isinstance(value, dict) else {}


class Hooks(Protocol):
    def page_link(self, notion_id: str, label: str) -> str | None:
        """``[label](page:…)`` for a synced page or database (by its compact id), else None."""
        ...

    def person(self, user: dict[str, Any], plain: str) -> str:
        """A mentioned person: ``<@uuid>`` or the name as text."""
        ...

    def file(self, block: Block) -> str | None:
        """The line of a file the page holds (an attachment), or None (not fetched)."""
        ...

    def inline_database(self, notion_id: str) -> bool:
        """M220: whether Notion shows this child database inline in the page (an embed)."""
        ...

    # M222, optional (read with getattr): ``linked_database(notion_id) -> (database, view | None)
    # | None`` — a linked database (Notion's linked view of another database, held by this page):
    # the Taylis database it shows and the page-only view's id (None: the database's link).


@dataclass
class Rendered:
    body: str
    unsupported: Counter[str] = field(default_factory=Counter)
    unresolved: list[str] = field(default_factory=list)  # links to Notion pages not synced
    # M220: what the Docs cannot hold, by a short code (the run's `dropped` report).
    dropped: Counter[str] = field(default_factory=Counter)
    # M227: the lines of `body` (0-based, first and last) each block became, by its compact id;
    # a block that wrote nothing has none.
    lines: dict[str, tuple[int, int]] = field(default_factory=dict)


class _Line(str):
    """M227: a line of the body and the blocks it belongs to (the innermost first)."""

    owners: tuple[str, ...] = ()


def _owned(line: str, owners: tuple[str, ...]) -> str:
    if not owners:
        return line
    out = _Line(line)
    out.owners = owners
    return out


def _owners(line: str) -> tuple[str, ...]:
    return line.owners if isinstance(line, _Line) else ()


def _spans(lines: list[str], body: str) -> dict[str, tuple[int, int]]:
    """Where each block's lines are in `body`, which `render` made of `lines` (joined, runs of
    three or more empty lines made two, empty lines at both ends dropped): the same steps on the
    lines, keeping who owns each. Empty when they do not give `body` (never expected)."""
    physical: list[tuple[str, tuple[str, ...]]] = []
    for line in lines:
        owners = _owners(line)
        physical.extend((part, owners) for part in str(line).split("\n"))
    kept: list[tuple[str, tuple[str, ...]]] = []
    run: list[tuple[str, tuple[str, ...]]] = []
    for part, owners in physical:
        if part == "":
            run.append((part, owners))
            continue
        if kept:  # a run between two lines: three or more are two; none before the first line
            kept.extend(run if len(run) < 3 else run[:2])
        run = []
        kept.append((part, owners))
    text = "\n".join(part for part, _ in kept)
    if text + ("\n" if text else "") != body:
        return {}
    spans: dict[str, tuple[int, int]] = {}
    for n, (_, owners) in enumerate(kept):
        for owner in owners:
            first, _last = spans.get(owner, (n, n))
            spans[owner] = (first, n)
    return spans


def plain_text(items: Any) -> str:
    """The text of a rich-text array, without any form."""
    if not isinstance(items, list):
        return ""
    return "".join(str(i.get("plain_text", "")) for i in items if isinstance(i, dict))


def _fence(text: str, char: str = "`") -> str:
    longest = max((len(m) for m in re.findall(re.escape(char) + "+", text)), default=0)
    return char * max(3, longest + 1)


def _code_span(text: str) -> str:
    longest = max((len(m) for m in re.findall("`+", text)), default=0)
    ticks = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"


def _wrap(text: str, marker: str, closer: str | None = None) -> str:
    """`text` between `marker`s (M230: or `marker` and `closer`), with its surrounding white space
    left outside."""
    if not text.strip():
        return text
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()) :]
    return f"{lead}{marker}{text.strip()}{marker if closer is None else closer}{trail}"


# M230: the `{` a text would open or close a colour with (written `\{`, a literal brace).
COLOR_BRACE = re.compile(r"\{(?=(?:" + "|".join(CALLOUT_TONES) + r"|/)\})")


def colour_of(value: Any) -> tuple[str, str]:
    """M230: a Notion colour (``red``, ``red_background``, ``default``) as (text colour,
    background colour), each one of the nine or ""."""
    name = str(value or "")
    if name.endswith("_background"):
        base = name.removesuffix("_background")
        return ("", base) if base in CALLOUT_TONES else ("", "")
    return (name, "") if name in CALLOUT_TONES else ("", "")


def _paint(text: str, colour: str) -> str:
    """M230: `text` in a text colour, `{red}…{/}` on each of its lines (a span is one line), the
    white space at each line's ends outside it; a line that ends in a backslash (it would escape
    the closer) stays without."""
    out = []
    for line in text.split("\n"):
        core = line.strip()
        if not core or core.endswith("\\"):
            out.append(line)
            continue
        lead = line[: len(line) - len(line.lstrip())]
        out.append(f"{lead}{{{colour}}}{core}{{/}}{line[len(line.rstrip()) :]}")
    return "\n".join(out)


class _Renderer:
    def __init__(
        self, hooks: Hooks, zone: tzinfo = LAB_ZONE, *, highlight: bool = True, colors: bool = True
    ) -> None:
        self.hooks = hooks
        self.zone = zone
        self.highlight = highlight  # M227: a comment (the message dialect) has no ==highlight==
        # M230: colours `{red}…{/}` / `=={red}…==` (the canvas dialect; not in a comment, nor in a
        # text property, which the Docs show as plain text).
        self.colors = colors and highlight
        self.out = Rendered("")

    # ---- inline ------------------------------------------------------------------------------

    def _page_url(self, url: str, label: str) -> str | None:
        m = NOTION_PAGE_URL.match(url.strip())
        if m is None:
            return None
        linked = self.hooks.page_link(m["id"].lower(), label)
        if linked is None:
            self.out.unresolved.append(url)
        return linked

    def _segment(
        self, item: dict[str, Any], tint: str | None = None
    ) -> tuple[str, tuple[Any, ...], bool]:
        """(Markdown, its form, already a whole token) of one rich-text item. M230: the form ends
        with the item's background and text colour ("" for none; an item of the default colour
        takes its block's, `tint`)."""
        kind = item.get("type")
        plain = str(item.get("plain_text", ""))
        notes = item.get("annotations") if isinstance(item.get("annotations"), dict) else {}
        assert isinstance(notes, dict)
        color = str(notes.get("color") or "")
        if color in ("", "default") and tint:
            color = tint
        text_colour, background = colour_of(color)
        if not self.colors:
            if text_colour and plain.strip():
                self.out.dropped[f"text_color:{text_colour}"] += 1
            text_colour = ""
        form = (
            bool(notes.get("bold")),
            bool(notes.get("italic")),
            bool(notes.get("strikethrough")),
            bool(notes.get("code")),
            background,
            text_colour,
        )
        # M220: what the Docs cannot hold (a background colour is counted with its run, inline()).
        if notes.get("underline") and plain.strip():
            self.out.dropped["underline"] += 1
        if kind == "mention":
            mention = item.get("mention") if isinstance(item.get("mention"), dict) else {}
            assert isinstance(mention, dict)
            what = mention.get("type")
            if what == "user" and isinstance(mention.get("user"), dict):
                return self.hooks.person(mention["user"], plain), form, True
            if what in ("page", "database") and isinstance(mention.get(what), dict):
                nid = compact(str(mention[what].get("id", "")))
                label = plain.strip() or "…"
                linked = self.hooks.page_link(nid, label)
                if linked is None:
                    self.out.unresolved.append(f"https://www.notion.so/{nid}")
                    return label, form, False
                return linked, form, True
            if what in ("link_preview", "link_mention"):
                url = str((mention.get(what) or {}).get("url", "")) or plain
                return f"[{label_text(plain) or url}]({url})", form, True
            if what == "date":
                # M233: a page's date chip (a range keeps its start; no emphasis on a chip). A
                # comment is in the message dialect, which has no chips: readable text (M220).
                chip = date_value(mention.get("date"), self.zone) if self.highlight else None
                if chip is None:
                    return date_text(mention.get("date"), self.zone) or plain, form, False
                value, ranged = chip
                if ranged:
                    self.out.dropped["date_range"] += 1
                # M230: a chip keeps its text colour (`{red}<@date:…>{/}` is still a chip).
                return dates.mention(value), (False, False, False, False, "", form[5]), True
            if what == "template_mention":
                self.out.dropped["template_mention"] += 1
            return plain, form, False
        if kind == "equation":
            expression = str((item.get("equation") or {}).get("expression", plain))
            return f"${expression.strip()}$", form, True
        text = plain
        if kind == "text" and isinstance(item.get("text"), dict):
            text = str(item["text"].get("content", plain))
        link = item.get("href") or ((item.get("text") or {}).get("link") or {}).get("url")
        if form[3]:
            text = _code_span(text)
        if isinstance(link, str) and link:
            label = text if form[3] else label_text(text) or link
            linked = self._page_url(link, label_text(text) or "…")
            if linked is not None:
                return linked, form, True
            return f"[{label}]({link})", form, True
        if self.colors and not form[3] and "{" in text:
            text = COLOR_BRACE.sub(r"\\{", text)  # M230: braces typed as text stay text
        return text, form, form[3]

    def inline(self, items: Any, tint: str | None = None) -> str:
        """A rich-text array as Markdown (line breaks kept as \\n). M230: `tint`, the block's own
        colour (``red``, ``red_background``), on the items of the default colour."""
        if not isinstance(items, list):
            return ""
        runs: list[tuple[str, tuple[Any, ...], bool]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            text, form, whole = self._segment(item, tint)
            if runs and not whole and not runs[-1][2] and runs[-1][1] == form and not form[3]:
                runs[-1] = (runs[-1][0] + text, form, False)
            else:
                runs.append((text, form, whole))
        pieces: list[tuple[str, str]] = []
        for text, (bold, italic, strike, code, background, colour), whole in runs:
            # M156: a background colour on plain text is a highlight; with another form, on a
            # link or a mention, or holding `=` or a line break it cannot be one (counted, M220).
            # M230: with its colour, `=={red}text==` (M156 wrote the yellow `==text==` for all).
            if background and text.strip():
                plain = not (bold or italic or strike or code or whole)
                if plain and self.colors and "=" not in text and "\n" not in text.strip():
                    text = _wrap(text, f"=={{{background}}}", "==")
                else:
                    self.out.dropped[f"background:{background}"] += 1
            if strike:
                text = _wrap(text, "~~")
            if italic:
                text = _wrap(text, "*")
            if bold:
                text = _wrap(text, "**")
            pieces.append((text, colour))
        # M230: a text colour over each run of one colour (its marks, links, mentions, chips
        # inside it), `{red}…{/}` on each of its lines.
        out: list[str] = []
        k = 0
        while k < len(pieces):
            colour = pieces[k][1]
            end = k + 1
            while end < len(pieces) and pieces[end][1] == colour:
                end += 1
            text = "".join(text for text, _ in pieces[k:end])
            out.append(_paint(text, colour) if colour else text)
            k = end
        return "".join(out)

    def one_line(self, items: Any, tint: str | None = None) -> str:
        return " ".join(self.inline(items, tint).split("\n")).strip()

    def plain_line(self, items: Any) -> str:
        """M230: a caption or a label (an image's alt, a link's label): no colours in it."""
        keep = self.colors
        self.colors = False
        try:
            return self.one_line(items)
        finally:
            self.colors = keep

    # ---- blocks ------------------------------------------------------------------------------

    def blocks(self, blocks: list[Block], depth: int, flat: bool) -> list[str]:
        """Lines of a run of sibling blocks. `depth`: containers around; `flat`: in a list item
        or a quote (no container can open there)."""
        lines: list[str] = []
        previous: str | None = None
        number = 0
        for block in blocks:
            kind = block.type
            number = number + 1 if kind == "numbered_list_item" else 0
            chunk = self.block(block, depth, flat, number)
            if not chunk:
                continue
            listed = kind in LIST_TYPES
            if lines and not (listed and previous in LIST_TYPES):
                lines.append("")
            # M227: each line knows the blocks it is part of (Rendered.lines).
            lines.extend(_owned(line, (*_owners(line), block.id)) for line in chunk)
            previous = kind
        return lines

    def _children(self, block: Block, depth: int, flat: bool) -> list[str]:
        return self.blocks(block.children, depth, flat)

    @staticmethod
    def _indent(lines: list[str], prefix: str = "    ") -> list[str]:
        return [_owned(f"{prefix}{line}" if line else "", _owners(line)) for line in lines]

    def _item(self, marker: str, block: Block, depth: int) -> list[str]:
        text = self.inline(block.value.get("rich_text"), self._tint(block)).split("\n")
        lines = [
            f"{marker}{text[0]}".rstrip() if text[0] else marker.rstrip(),
            *self._indent(text[1:]),
        ]
        if marker.startswith("- [") and not text[0]:
            lines[0] = marker  # an empty to-do keeps its box ("- [ ] ")
        children = self._children(block, depth, True)
        if children:
            lines.extend(self._indent(children))
        return lines

    def _quoted(self, lines: list[str]) -> list[str]:
        return [_owned(f"> {line}" if line else ">", _owners(line)) for line in lines]

    def _callout(self, block: Block, depth: int, flat: bool) -> list[str]:
        icon = block.value.get("icon")
        emoji = ""
        if isinstance(icon, dict) and icon.get("type") == "emoji":
            emoji = str(icon.get("emoji", "")).strip()
        text = self.inline(block.value.get("rich_text"))
        if flat or depth >= MAX_CONTAINER_DEPTH:
            self.out.unsupported["コールアウト（入れ子）→ 引用"] += 1
            self.out.dropped["nested_callout"] += 1
            inner = [
                *text.split("\n"),
                *(["", *c] if (c := self._children(block, depth, True)) else []),
            ]
            if emoji:
                inner[0] = f"{emoji} {inner[0]}".rstrip()
            return self._quoted(inner)
        inner = text.split("\n") if text.strip() else []
        children = self._children(block, depth + 1, False)
        if children:
            inner = [*inner, "", *children] if inner else children
        tone = tone_of(block.value.get("color"))
        opener = " ".join(
            part for part in ("::: callout", emoji, f"tone={tone}" if tone else "") if part
        )
        return [opener, *inner, ":::"]

    def _toggle(self, summary: str, block: Block, depth: int, flat: bool) -> list[str]:
        if flat or depth >= MAX_CONTAINER_DEPTH:
            self.out.unsupported["トグル（入れ子）→ 箇条書き"] += 1
            self.out.dropped["nested_toggle"] += 1
            return [f"- {summary or '…'}", *self._indent(self._children(block, depth, True))]
        return [f"::: toggle {summary}".rstrip(), *self._children(block, depth + 1, False), ":::"]

    def _table(self, block: Block) -> list[str]:
        rows = [c for c in block.children if c.type == "table_row"]
        if not rows:
            return []
        width = max(len(r.value.get("cells") or []) for r in rows) or 1

        def cells(row: Block) -> list[str]:
            raw = list(row.value.get("cells") or [])
            raw += [[]] * (width - len(raw))
            return [self.one_line(c).replace("|", "\\|") for c in raw]

        out = [_owned("| " + " | ".join(cells(rows[0])) + " |", (rows[0].id,))]
        out.append("|" + " --- |" * width)
        out += [_owned("| " + " | ".join(cells(r)) + " |", (r.id,)) for r in rows[1:]]
        return out

    def _code(self, block: Block) -> list[str]:
        text = plain_text(block.value.get("rich_text"))
        language = str(block.value.get("language", "")).strip().lower()
        language = "" if language in ("plain text", "plaintext") else re.sub(r"\s+", "-", language)
        fence = _fence(text)
        return [f"{fence}{language}", *text.split("\n"), fence]

    def _file(self, block: Block) -> list[str]:
        value = block.value
        caption = self.plain_line(value.get("caption"))
        line = self.hooks.file(block) if value.get("type") == "file" else None
        if line is not None:
            return [line]
        url = ""
        if value.get("type") == "external":
            url = str((value.get("external") or {}).get("url", ""))
        name = str(value.get("name", "")).strip()
        label = label_text(caption or name or url)
        if url.startswith(("http://", "https://")):
            if block.type in LINE_FILE_TYPES and bare_url(url):
                # M220: a video kept elsewhere (YouTube, …) is its URL line, like an embed (M223:
                # an allowed provider's plays in the Docs: not dropped).
                if embed_for(url) is None:
                    self.out.dropped[f"embed:{host_of(url)}"] += 1
                return [url, *(["", caption] if caption and caption != url else [])]
            self.out.dropped[f"external_file:{block.type}"] += 1
            return [f"[{label or url}]({url})"]
        if value.get("type") == "file":
            return [label or "ファイル"]  # a file that could not be fetched (reported)
        return []

    def _link_block(self, block: Block) -> list[str]:
        url = str(block.value.get("url", "")).strip()
        if not url:
            return []
        caption = self.plain_line(block.value.get("caption"))
        linked = self._page_url(url, caption or url)
        if linked is not None:
            return [linked]
        if block.type == "embed" and not (bare_url(url) and embed_for(url)):
            # M220: counted by host; M223: an allowed provider's URL on its line is its embed in
            # the Docs (click to load), so not dropped.
            self.out.dropped[f"embed:{host_of(url)}"] += 1
        if bare_url(url):
            # M156: a bookmark is its URL alone on its line (a card in the Docs), its caption
            # after; M220: an embed and a link preview the same.
            return [url, *(["", caption] if caption and caption != url else [])]
        return [f"[{label_text(caption) or url}]({url})"]

    def _linked(self, notion_id: str) -> tuple[str, str | None] | None:
        # M222: a hook written before M222 (the zip import's tests) has no linked databases.
        find = getattr(self.hooks, "linked_database", None)
        return find(notion_id) if find is not None else None

    def _page_line(self, notion_id: str, title: str, *, embed: bool = False) -> list[str]:
        label = label_text(title) or "無題"
        linked = self.hooks.page_link(notion_id, label)
        if linked is not None:
            # M220: an inline database is the Docs' embed (WIKI.md §26.1) where one can be.
            return [f"!{linked}" if embed and linked.startswith("[") else linked]
        self.out.unresolved.append(f"https://www.notion.so/{notion_id}")
        return [label]

    def _tint(self, block: Block) -> str | None:
        """M230: a block's own colour (a paragraph's, a heading's, a list item's, a quote's, a
        toggle's; a callout's is its tone=) for the items of its text in the default colour: a
        text colour over them, a background as their highlight (a run that cannot be one is
        counted ``background:<colour>``). Before M230 it was counted ``block_color:<colour>`` /
        ``block_background:<colour>`` and dropped."""
        color = block.value.get("color")
        if block.type == "callout" or not isinstance(color, str) or colour_of(color) == ("", ""):
            return None
        if not self.colors:
            name = color.removesuffix("_background")
            kind = "block_background" if color.endswith("_background") else "block_color"
            self.out.dropped[f"{kind}:{name}"] += 1
            return None
        return color

    def block(self, block: Block, depth: int, flat: bool, number: int) -> list[str]:
        kind = block.type
        value = block.value
        if kind == "paragraph":
            text = self.inline(value.get("rich_text"), self._tint(block))
            lines = text.split("\n") if text.strip() else []
            children = self._children(block, depth, flat)
            return [*lines, *([""] if lines and children else []), *children]
        if kind in ("heading_1", "heading_2", "heading_3", "heading_4"):
            level = int(kind[-1])
            text = self.one_line(value.get("rich_text"), self._tint(block))
            if (
                value.get("is_toggleable")
                and level <= 3
                and not flat
                and depth < MAX_CONTAINER_DEPTH
            ):
                # M156: a toggle heading, its content inside it.
                opener = f"::: toggle {'#' * level} {text}" if text else "::: toggle"
                return [opener, *self._children(block, depth + 1, False), ":::"]
            if value.get("is_toggleable"):
                self.out.dropped["nested_toggle"] += 1  # a heading and its content, open
            lines = [f"{'#' * level} {text}"] if text else []
            children = self._children(block, depth, flat)  # a toggle heading's content
            return [*lines, *([""] if lines and children else []), *children]
        if kind == "bulleted_list_item":
            return self._item("- ", block, depth)
        if kind == "numbered_list_item":
            return self._item(f"{max(number, 1)}. ", block, depth)
        if kind == "to_do":
            return self._item("- [x] " if value.get("checked") else "- [ ] ", block, depth)
        if kind == "toggle":
            return self._toggle(
                self.one_line(value.get("rich_text"), self._tint(block)), block, depth, flat
            )
        if kind == "callout":
            return self._callout(block, depth, flat)
        if kind == "quote":
            quoted = self.inline(value.get("rich_text"), self._tint(block)).split("\n")
            children = self._children(block, depth, True)
            return self._quoted([*quoted, *(["", *children] if children else [])])
        if kind == "code":
            return self._code(block)
        if kind == "equation":
            expression = str(value.get("expression", "")).strip()
            return ["$$", *expression.split("\n"), "$$"] if expression else []
        if kind == "divider":
            return ["---"]
        if kind == "table":
            return self._table(block)
        if kind in FILE_TYPES:
            return self._file(block)
        if kind in ("bookmark", "embed", "link_preview"):
            return self._link_block(block)
        if kind == "child_page":
            return self._page_line(block.id, str(value.get("title", "")))
        if kind == "child_database":
            linked = self._linked(block.id)
            if linked is not None:
                # M222: a linked view shows another database: its embed with the page's own view
                # (WIKI.md §34.3-3); in a list item or a quote, or a view the Docs do not make,
                # the database's link.
                database, page_view = linked
                label = label_text(str(value.get("title", ""))) or "無題"
                if flat or page_view is None:
                    return [f"[{label}](page:{database})"]
                return [f"![{label}](page:{database}#view={page_view})"]
            inline = not flat and self.hooks.inline_database(block.id)
            return self._page_line(block.id, str(value.get("title", "")), embed=inline)
        if kind == "link_to_page":
            target = value.get(str(value.get("type", "")))
            if isinstance(target, str):
                return self._page_line(compact(target), "")
            return []
        if kind in ("synced_block", "column_list", "column"):
            # M220: copied and stacked (WIKI.md §34.6 U4 decides on columns from these counts).
            if kind == "column_list":
                self.out.dropped["columns"] += 1
            elif kind == "synced_block":
                self.out.dropped["synced_block"] += 1
            return self._children(block, depth, flat)
        if kind == "table_of_contents":
            # M156: the Docs' own table of contents (a line of its own; in a list item it would be
            # text, so there it goes as before).
            if flat:
                self.out.unsupported["目次（リストの中）"] += 1
                self.out.dropped["toc_in_list"] += 1
                return []
            return ["[[toc]]"]
        name = UNSUPPORTED_NAMES.get(kind, f"{kind}（API で読めないブロック）")
        self.out.unsupported[name] += 1
        self.out.dropped[f"block:{kind[:40]}"] += 1
        return []


def render(blocks: list[Block], hooks: Hooks, zone: tzinfo = LAB_ZONE) -> Rendered:
    """A page's blocks as the Docs' Markdown."""
    renderer = _Renderer(hooks, zone)
    lines = renderer.blocks(blocks, 0, False)
    text = "\n".join(lines)
    text = re.sub(r"\n{4,}", "\n\n\n", text).strip("\n")
    renderer.out.body = text + "\n" if text else ""
    renderer.out.lines = _spans(lines, renderer.out.body)
    if renderer.out.unresolved:
        renderer.out.dropped["unresolved_link"] += len(renderer.out.unresolved)
    return renderer.out


def inline_text(items: Any, hooks: Hooks, zone: tzinfo = LAB_ZONE, *, colors: bool = True) -> str:
    """A rich-text value (a row's text property, a database's description) as one-line Markdown.
    M230: `colors` False for a text property (the Docs show its value as plain text)."""
    return _Renderer(hooks, zone, colors=colors).one_line(items)


def comment_text(items: Any, hooks: Hooks, zone: tzinfo = LAB_ZONE) -> str:
    """M227: a Notion comment's rich text in the message dialect a page comment is written in
    (WIKI.md §34.11): its line breaks, bold, italic, strike, code, links and math as they are,
    people through the hook; no ``==highlight==`` (messages have none), no colours."""
    return _Renderer(hooks, zone, highlight=False).inline(items).strip()


def notion_id_of_url(url: str) -> str | None:
    m = NOTION_PAGE_URL.match(url.strip())
    return m["id"].lower() if m else None


def file_name(url: str, fallback: str) -> str:
    """The name a Notion file link ends with (before its signature)."""
    path = urlsplit(url).path
    name = path.rsplit("/", 1)[-1] if path else ""
    return name or fallback


Linker = Callable[[str, str], str | None]
