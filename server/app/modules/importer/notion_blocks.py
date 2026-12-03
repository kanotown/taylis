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
- images and files of the page: what the file hook writes (``![](attachment:…)``); a file kept
  elsewhere (an outside link) is a link to it, as are bookmarks, embeds and link previews;
- sub-pages and databases: a link line ``[title](page:…)`` where Notion has them (the hook knows
  the Taylis page); synced blocks are copied, columns are one after another;
- inline: ``**bold**``, ``*italic*``, ``~~strike~~``, `` `code` ``, links, ``$inline math$``;
  people through the person hook (``<@uuid>`` or ``@name``); links to pages and databases
  through the page hook (the Notion URL stays when the page is not synced). Underline and colours
  have no Markdown and go.

What has no place in the Docs (WIKI.md §6.5: buttons, AI blocks, a table of contents, breadcrumbs,
meeting notes, templates, blocks the API does not support) is counted, not written.
"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

from app.modules.importer.notion_export import MAX_CONTAINER_DEPTH, label_text

NOTION_PAGE_URL = re.compile(
    r"^(?:https?://(?:www\.)?notion\.(?:so|site)/|/)(?:[^\s?#]*?-)?(?P<id>[0-9a-f]{32})(?:[?#].*)?$",
    re.I,
)
LIST_TYPES = ("bulleted_list_item", "numbered_list_item", "to_do")
FILE_TYPES = ("image", "file", "pdf", "video", "audio")
UNSUPPORTED_NAMES = {
    "table_of_contents": "目次",
    "breadcrumb": "パンくずリスト",
    "template": "テンプレートボタン",
    "button": "ボタン",
    "meeting_notes": "会議メモ（AI）",
    "transcription": "会議メモ（AI）",
    "ai_block": "AI ブロック",
    "unsupported": "API で読めないブロック",
}


def compact(value: str) -> str:
    return value.replace("-", "").lower()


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


@dataclass
class Rendered:
    body: str
    unsupported: Counter[str] = field(default_factory=Counter)
    unresolved: list[str] = field(default_factory=list)  # links to Notion pages not synced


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


def _wrap(text: str, marker: str) -> str:
    """`text` between `marker`s, with its surrounding white space left outside."""
    if not text.strip():
        return text
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()) :]
    return f"{lead}{marker}{text.strip()}{marker}{trail}"


class _Renderer:
    def __init__(self, hooks: Hooks) -> None:
        self.hooks = hooks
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

    def _segment(self, item: dict[str, Any]) -> tuple[str, tuple[Any, ...], bool]:
        """(Markdown, its form, already a whole token) of one rich-text item."""
        kind = item.get("type")
        plain = str(item.get("plain_text", ""))
        notes = item.get("annotations") if isinstance(item.get("annotations"), dict) else {}
        assert isinstance(notes, dict)
        form = (
            bool(notes.get("bold")),
            bool(notes.get("italic")),
            bool(notes.get("strikethrough")),
            bool(notes.get("code")),
        )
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
        return text, form, form[3]

    def inline(self, items: Any) -> str:
        """A rich-text array as Markdown (line breaks kept as \\n)."""
        if not isinstance(items, list):
            return ""
        runs: list[tuple[str, tuple[Any, ...]]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            text, form, whole = self._segment(item)
            if runs and not whole and runs[-1][1] == form and not form[3]:
                runs[-1] = (runs[-1][0] + text, form)
            else:
                runs.append((text, form))
        pieces = []
        for text, (bold, italic, strike, _) in runs:
            if strike:
                text = _wrap(text, "~~")
            if italic:
                text = _wrap(text, "*")
            if bold:
                text = _wrap(text, "**")
            pieces.append(text)
        return "".join(pieces)

    def one_line(self, items: Any) -> str:
        return " ".join(self.inline(items).split("\n")).strip()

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
            lines.extend(chunk)
            previous = kind
        return lines

    def _children(self, block: Block, depth: int, flat: bool) -> list[str]:
        return self.blocks(block.children, depth, flat)

    @staticmethod
    def _indent(lines: list[str], prefix: str = "    ") -> list[str]:
        return [f"{prefix}{line}" if line else "" for line in lines]

    def _item(self, marker: str, block: Block, depth: int) -> list[str]:
        text = self.inline(block.value.get("rich_text")).split("\n")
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
        return [f"> {line}" if line else ">" for line in lines]

    def _callout(self, block: Block, depth: int, flat: bool) -> list[str]:
        icon = block.value.get("icon")
        emoji = ""
        if isinstance(icon, dict) and icon.get("type") == "emoji":
            emoji = str(icon.get("emoji", "")).strip()
        text = self.inline(block.value.get("rich_text"))
        if flat or depth >= MAX_CONTAINER_DEPTH:
            self.out.unsupported["コールアウト（入れ子）→ 引用"] += 1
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
        return [f"::: callout {emoji}".rstrip(), *inner, ":::"]

    def _toggle(self, summary: str, block: Block, depth: int, flat: bool) -> list[str]:
        if flat or depth >= MAX_CONTAINER_DEPTH:
            self.out.unsupported["トグル（入れ子）→ 箇条書き"] += 1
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

        out = ["| " + " | ".join(cells(rows[0])) + " |", "|" + " --- |" * width]
        out += ["| " + " | ".join(cells(r)) + " |" for r in rows[1:]]
        return out

    def _code(self, block: Block) -> list[str]:
        text = plain_text(block.value.get("rich_text"))
        language = str(block.value.get("language", "")).strip().lower()
        language = "" if language in ("plain text", "plaintext") else re.sub(r"\s+", "-", language)
        fence = _fence(text)
        return [f"{fence}{language}", *text.split("\n"), fence]

    def _file(self, block: Block) -> list[str]:
        value = block.value
        caption = self.one_line(value.get("caption"))
        line = self.hooks.file(block) if value.get("type") == "file" else None
        if line is not None:
            return [line]
        url = ""
        if value.get("type") == "external":
            url = str((value.get("external") or {}).get("url", ""))
        name = str(value.get("name", "")).strip()
        label = label_text(caption or name or url)
        if url.startswith(("http://", "https://")):
            return [f"[{label or url}]({url})"]
        if value.get("type") == "file":
            return [label or "ファイル"]  # a file that could not be fetched (reported)
        return []

    def _link_block(self, block: Block) -> list[str]:
        url = str(block.value.get("url", "")).strip()
        if not url:
            return []
        caption = self.one_line(block.value.get("caption"))
        linked = self._page_url(url, caption or url)
        if linked is not None:
            return [linked]
        return [f"[{label_text(caption) or url}]({url})"]

    def _page_line(self, notion_id: str, title: str) -> list[str]:
        label = label_text(title) or "無題"
        linked = self.hooks.page_link(notion_id, label)
        if linked is not None:
            return [linked]
        self.out.unresolved.append(f"https://www.notion.so/{notion_id}")
        return [label]

    def block(self, block: Block, depth: int, flat: bool, number: int) -> list[str]:
        kind = block.type
        value = block.value
        if kind == "paragraph":
            text = self.inline(value.get("rich_text"))
            lines = text.split("\n") if text.strip() else []
            children = self._children(block, depth, flat)
            return [*lines, *([""] if lines and children else []), *children]
        if kind in ("heading_1", "heading_2", "heading_3", "heading_4"):
            level = int(kind[-1])
            text = self.one_line(value.get("rich_text"))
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
            return self._toggle(self.one_line(value.get("rich_text")), block, depth, flat)
        if kind == "callout":
            return self._callout(block, depth, flat)
        if kind == "quote":
            quoted = self.inline(value.get("rich_text")).split("\n")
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
            return self._page_line(block.id, str(value.get("title", "")))
        if kind == "link_to_page":
            target = value.get(str(value.get("type", "")))
            if isinstance(target, str):
                return self._page_line(compact(target), "")
            return []
        if kind in ("synced_block", "column_list", "column"):
            return self._children(block, depth, flat)
        name = UNSUPPORTED_NAMES.get(kind, f"{kind}（API で読めないブロック）")
        self.out.unsupported[name] += 1
        return []


def render(blocks: list[Block], hooks: Hooks) -> Rendered:
    """A page's blocks as the Docs' Markdown."""
    renderer = _Renderer(hooks)
    lines = renderer.blocks(blocks, 0, False)
    text = "\n".join(lines)
    text = re.sub(r"\n{4,}", "\n\n\n", text).strip("\n")
    renderer.out.body = text + "\n" if text else ""
    return renderer.out


def inline_text(items: Any, hooks: Hooks) -> str:
    """A rich-text value (a row's text property) as one-line Markdown."""
    return _Renderer(hooks).one_line(items)


def notion_id_of_url(url: str) -> str | None:
    m = NOTION_PAGE_URL.match(url.strip())
    return m["id"].lower() if m else None


def file_name(url: str, fallback: str) -> str:
    """The name a Notion file link ends with (before its signature)."""
    path = urlsplit(url).path
    name = path.rsplit("/", 1)[-1] if path else ""
    return name or fallback


Linker = Callable[[str, str], str | None]
