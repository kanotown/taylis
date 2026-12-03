"""「AI に聞く」 (docs/AI.md §13): the words of a question, and the numbered messages sent with it.

The messages are found by the search (app/modules/search: the same scope rules, indexes and
limits as the search box); this module only turns the question into words, adds each hit's
context (its thread's parent, the message before and after it) and numbers what is sent.
M202 (§17): the wiki pages and drive files the search finds too, as pieces of their text
numbered after the messages.
"""

import bisect
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext import blocks as doc_blocks
from app.modules.ai import prompts
from app.modules.ai import repository as repo
from app.modules.channels.schemas import ChannelOut
from app.modules.drive import service as drive
from app.modules.drive.schemas import DriveSearchHitOut
from app.modules.messages.models import Message
from app.modules.search import service as search
from app.modules.search.repository import TextWindow
from app.modules.search.snippet import ELLIPSIS, around, make_snippet
from app.modules.users.models import User
from app.modules.wiki import access as wiki_access
from app.modules.wiki import service as wiki
from app.modules.wiki.models import WikiPage

MAX_TERMS = 8
# Words a question is made of rather than about (kanji / katakana runs and English).
_STOP_JA = {
    "方法",
    "内容",
    "最近",
    "以前",
    "今回",
    "前回",
    "場合",
    "質問",
    "回答",
    "具体的",
    "一体",
    "全部",
    "結局",
    "本当",
    "何時",
    "何人",
    "何回",
    "何処",
}
_STOP_EN = {
    "a",
    "an",
    "and",
    "are",
    "about",
    "as",
    "at",
    "be",
    "by",
    "can",
    "could",
    "did",
    "do",
    "does",
    "for",
    "from",
    "has",
    "have",
    "how",
    "in",
    "is",
    "it",
    "me",
    "my",
    "of",
    "on",
    "or",
    "our",
    "please",
    "so",
    "tell",
    "that",
    "the",
    "there",
    "this",
    "to",
    "was",
    "we",
    "were",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "will",
    "with",
    "would",
    "you",
}
# Inside an English word or a version (v0.1.18, gpt-6, file_name), between letters or digits.
_JOINERS = {".", "-", "_"}


def _kind(ch: str) -> str:
    code = ord(ch)
    if ch in "\u3005\u3006\u30f6" or 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF:
        return "kanji"
    if 0x30A1 <= code <= 0x30FF:  # katakana and the long vowel mark
        return "katakana"
    if 0x3041 <= code <= 0x309F:
        return "hiragana"
    if ch.isalnum():
        return "latin"
    return "other"


def _runs(text: str) -> list[tuple[str, str]]:
    """(kind, run) of the same kind of characters, in order; separators dropped."""
    out: list[tuple[str, str]] = []
    kind, run = "", ""
    for i, ch in enumerate(text):
        k = _kind(ch)
        if (
            k == "other"
            and ch in _JOINERS
            and kind == "latin"
            and i + 1 < len(text)
            and _kind(text[i + 1]) == "latin"
        ):
            k = "latin"
        if k == kind:
            run += ch
            continue
        if run and kind != "other":
            out.append((kind, run))
        kind, run = k, ch
    if run and kind != "other":
        out.append((kind, run))
    return out


def question_terms(question: str) -> list[str]:
    """docs/AI.md §13.2: the search words of a question (its modifiers already removed). Runs of
    kanji, katakana or letters and digits of two characters or more; hiragana (particles,
    endings) and common question words are dropped. At most MAX_TERMS, in order."""
    text = unicodedata.normalize("NFKC", question)
    terms: list[str] = []
    stopped: list[str] = []
    singles: list[str] = []
    for kind, run in _runs(text):
        if kind == "hiragana":
            continue
        if len(run) < 2:
            if kind == "kanji":
                singles.append(run)
            continue
        word = run.lower() if kind == "latin" else run
        if word in _STOP_JA or word in _STOP_EN:
            stopped.append(word)
            continue
        terms.append(word)
    chosen = terms or stopped or singles
    return list(dict.fromkeys(chosen))[:MAX_TERMS]


def groonga_query(terms: list[str]) -> str:
    """Any of the words (Groonga query syntax): the more of them a message has, the higher it
    ranks. Each word quoted, so none is read as an operator."""
    quoted = []
    for term in terms:
        escaped = term.replace("\\", "\\\\").replace('"', '\\"')
        quoted.append(f'"{escaped}"')
    return " OR ".join(quoted)


def channel_label(channel: ChannelOut | None) -> str:
    if channel is None:
        return "会話"
    if channel.type == "dm":
        return "ダイレクトメッセージ"
    if channel.type == "group_dm":
        return "グループ DM"
    return f"#{channel.name}"


@dataclass
class Gathered:
    """What is sent: blocks of numbered lines, and the sources by number (the messages', then
    the pages' and files')."""

    blocks: list[list[str]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    doc_sources: list[dict[str, Any]] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.sources and not self.doc_sources

    @property
    def next_number(self) -> int:
        return len(self.sources) + len(self.doc_sources) + 1


# --- pages and files (docs/AI.md §17.1) ---------------------------------------------------------

DOCS_ROOT = "ドキュメント"
DRIVE_ROOT = "ドライブ"
UNTITLED = "無題"
HIDDEN_CRUMB = "…"


@dataclass(frozen=True)
class DocPiece:
    """A page or a file to send, not numbered yet: 「ドキュメント / 親 / 題名（日付 更新）」 and a
    piece of its text, and its doc source (AiDocSourceOut's fields without `n`, and `private`)."""

    header: str
    text: str
    source: dict[str, Any]

    def line(self, n: int) -> str:
        return f"[{n}] {self.header}" + (f":\n{self.text}" if self.text else "")

    @property
    def size(self) -> int:
        return len(self.line(0)) + 8


def _day(moment: datetime, tz_offset_minutes: int) -> str:
    return moment.astimezone(timezone(timedelta(minutes=tz_offset_minutes))).strftime("%Y-%m-%d")


def _piece(text: str, start: int, end: int, length: int) -> str:
    """A cut piece of a text, with "…" where the text goes on."""
    body = text.strip()
    if not body:
        return ""
    return f"{ELLIPSIS if start > 0 else ''}{body}{ELLIPSIS if end < length else ''}"


async def _page_piece(
    db: AsyncSession,
    actor: User,
    page: WikiPage,
    *,
    private: bool,
    keywords: list[str],
    tz_offset_minutes: int,
) -> DocPiece:
    """A page: its place in the tree (an ancestor the asker cannot read is 「…」), and up to
    ASK_DOC_TEXT_CHARS of its properties and body (task markers and container lines out, the
    Markdown kept) from just before the first word found."""
    crumbs = await wiki.crumbs(db, actor, page)
    above = [(c.title or UNTITLED) if c.readable else HIDDEN_CRUMB for c in crumbs]
    path = " / ".join([DOCS_ROOT, *above])
    title = page.title or UNTITLED
    full = "\n".join(t for t in (page.props_text, doc_blocks.reading_text(page.body)) if t)
    start, end = around(
        full, keywords, before=prompts.ASK_DOC_BEFORE, width=prompts.ASK_DOC_TEXT_CHARS
    )
    day = _day(page.updated_at, tz_offset_minutes)
    return DocPiece(
        header=f"{path} / {title}（{day} 更新）",
        text=_piece(full[start:end], start, end, len(full)),
        source={
            "kind": "page",
            "title": title,
            "path": path,
            "page_id": str(page.id),
            "file_id": None,
            "location_id": None,
            "page_number": None,
            "updated_at": page.updated_at.isoformat(),
            "excerpt": make_snippet(full, keywords),
            "private": private,
        },
    )


def _file_piece(
    hit: DriveSearchHitOut,
    window: TextWindow | None,
    *,
    private: bool,
    keywords: list[str],
    tz_offset_minutes: int,
) -> DocPiece:
    """A file: its drive and folders, and up to ASK_DOC_TEXT_CHARS of the text read from it
    (docs/DRIVE.md §29) from just before the first word found, with the page that is on (a PDF
    page, a slide or a sheet); only its name and place when no text was read from it."""
    item = hit.item
    names = [crumb.name for crumb in hit.path]
    if hit.location_kind == "channel" and names:
        names[0] = f"#{names[0]}"
    path = " / ".join([DRIVE_ROOT, *names])
    changed = item.content_modified_at or item.updated_at
    notes = [f"{_day(changed, tz_offset_minutes)} 更新"]
    text = ""
    page_number: int | None = None
    if window is not None:
        end = window.start + len(window.text)
        text = _piece(window.text, window.start, end, window.length)
        if window.page_starts:
            at = window.found if window.found is not None else window.start
            number = max(1, bisect.bisect_right(window.page_starts, at))
            if window.page_unit == "slide":
                notes.append(f"スライド {number}")
            elif window.page_unit == "sheet":
                notes.append(f"シート {number}")
            else:
                notes.append(f"p.{number}")
                page_number = number
    return DocPiece(
        header=f"{path} / {item.name}（{'、'.join(notes)}）",
        text=text,
        source={
            "kind": "file",
            "title": item.name,
            "path": path,
            "page_id": None,
            "file_id": str(item.id),
            "location_id": str(item.location_id),
            "page_number": page_number,
            "updated_at": changed.isoformat(),
            "excerpt": make_snippet(window.text, keywords) if window is not None else "",
            "private": private,
        },
    )


async def doc_pieces(
    db: AsyncSession,
    actor: User,
    found: search.TopDocs,
    *,
    tz_offset_minutes: int,
) -> list[DocPiece]:
    """The pages, then the files, most relevant first. Made at once, as plain values: a later
    search may roll the transaction back, and expire the rows with it."""
    keywords = found.keywords
    out = [
        await _page_piece(
            db,
            actor,
            page,
            private=page.id not in found.open_pages,
            keywords=keywords,
            tz_offset_minutes=tz_offset_minutes,
        )
        for page in found.pages
    ]
    out.extend(
        _file_piece(
            hit,
            found.windows.get(hit.item.id),
            private=hit.item.location_id not in found.open_locations,
            keywords=keywords,
            tz_offset_minutes=tz_offset_minutes,
        )
        for hit in found.files
    )
    return out


async def private_docs(db: AsyncSession, sources: Sequence[dict[str, Any]]) -> bool:
    """Whether a run sends a private page or file (docs/AI.md §17.1): one that was private when
    it was sent, or is now (its access narrowed, the file moved to a private drive, or gone)."""
    if any(s.get("private") for s in sources):
        return True
    page_ids = {uuid.UUID(str(s["page_id"])) for s in sources if s.get("kind") == "page"}
    file_ids = {uuid.UUID(str(s["file_id"])) for s in sources if s.get("kind") == "file"}
    if page_ids and len(await wiki_access.open_to_everyone(db, page_ids)) < len(page_ids):
        return True
    return bool(file_ids) and len(await drive.open_item_ids(db, file_ids)) < len(file_ids)


async def _block(db: AsyncSession, hit: Message) -> list[Message]:
    """A hit with its context, oldest first: its thread's parent (for a reply), and the
    messages just before and after it in its stream."""
    rows: dict[uuid.UUID, Message] = {hit.id: hit}
    if hit.parent_id is not None:
        parent = await repo.live_message(db, hit.parent_id)
        if parent is not None:
            rows[parent.id] = parent
    prev, nxt = await repo.neighbours(db, hit)
    for row in (prev, nxt):
        if row is not None:
            rows[row.id] = row
    return sorted(rows.values(), key=lambda m: m.seq)


async def gather(
    db: AsyncSession,
    hits: list[Message],
    *,
    keywords: list[str],
    channels: dict[uuid.UUID, ChannelOut],
    tz_offset_minutes: int,
    visible: set[uuid.UUID] | None,
    docs: Sequence[DocPiece] = (),
) -> Gathered:
    """docs/AI.md §13.2 3-4: each hit (most relevant first) with its context as a block;
    numbers [1]..[n] in the order sent, a message only once; each message clipped to
    ASK_LINE_CHARS, and a block that would pass ASK_CHARS in all left out. §17.1: then the pages
    and files, numbered on, within ASK_DOC_CHARS together (one that would pass it is left out);
    the messages have what they leave of ASK_CHARS."""
    sent_docs: list[DocPiece] = []
    doc_chars = 0
    for doc in docs:
        if doc_chars + doc.size > prompts.ASK_DOC_CHARS:
            continue
        sent_docs.append(doc)
        doc_chars += doc.size
    limit = prompts.ASK_CHARS - doc_chars
    blocks = [await _block(db, hit) for hit in hits]
    unique: dict[uuid.UUID, Message] = {}
    for block in blocks:
        for m in block:
            unique.setdefault(m.id, m)
    rows = list(unique.values())
    parts = await prompts.render_parts(
        db, rows, tz_offset_minutes=tz_offset_minutes, visible=visible
    )
    rendered = {m.id: p for m, p in zip(rows, parts, strict=True)}
    out = Gathered()
    numbered: set[uuid.UUID] = set()
    used = 0
    for block in blocks:
        fresh = [m for m in block if m.id not in numbered]
        if not fresh:
            continue
        lines: list[tuple[Message, str, str]] = []
        for m in fresh:
            part = rendered[m.id]
            body = part.body
            if len(body) > prompts.ASK_LINE_CHARS:
                body = body[: prompts.ASK_LINE_CHARS - 1] + "…"
            reply = "↳ " if m.parent_id is not None else ""
            where = channel_label(channels.get(m.channel_id))
            lines.append((m, body, f"{where} / {reply}{part.sender} ({part.when}): {body}"))
        size = sum(len(line) + 8 for _, _, line in lines)
        if used + size > limit:
            continue
        used += size
        block_lines: list[str] = []
        for m, body, line in lines:
            n = out.next_number
            numbered.add(m.id)
            block_lines.append(f"[{n}] {line}")
            out.sources.append(
                {
                    "n": n,
                    "message_id": str(m.id),
                    "channel_id": str(m.channel_id),
                    "parent_id": str(m.parent_id) if m.parent_id else None,
                    "sender_id": str(m.sender_id),
                    "created_at": m.created_at.isoformat(),
                    "excerpt": make_snippet(body, keywords),
                }
            )
        out.blocks.append(block_lines)
    for doc in sent_docs:
        n = out.next_number
        out.blocks.append([doc.line(n)])
        out.doc_sources.append({"n": n, **doc.source})
    return out
