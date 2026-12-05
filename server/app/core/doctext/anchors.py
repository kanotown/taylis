"""M226 (docs/WIKI.md §34.3-8, §34.11): where a page comment points, kept outside the body.

An anchor names lines of the body (0-based, `line_start`..`line_end` inclusive; lines as every
client numbers them: the body split at \\r\\n, \\r and \\n) and the words the person selected as a
reader saw them (`quote`, at most 500 characters, mentions as @names), with up to 64 characters
before and after them in the same block (`prefix`, `suffix`). None of it is in the body: the
dialect does not change, and exports, the AI and search never see a comment.

Texts are compared loosely (`loose`, apps/shared/comment-anchors.json): workspace emoji names
(`:name:`) dropped, then each character NFKC-normalised on its own and lower-cased, and only
letters and digits kept. A reader's selection and a line's Markdown then compare alike whatever
the marks (`**`, a backtick, `==`, `|`), spaces and line breaks; `visible_line` first drops what a
reader never sees as text (a task's marker, a container's keyword, a list's number or box, a
link's target, a mention's id: its @name instead).

Moving the anchors of open threads to a new head (`reanchor`; the server only, in the transaction
that makes the head):

1. the old lines are aligned with the new ones (merge.line_map: the three-way merge's alignment,
   not quadratic on long bodies);
2. an anchor whose lines were all kept, in a row, moves with them (its text is the same);
3. otherwise its lines became the stretch between the nearest kept lines around them: the quote
   is looked for there (± 2 lines), then in the whole body, where it must be found once (or once
   with its prefix and suffix around it); found → those lines, else `orphaned` (kept, its lines
   left where the stretch was);
4. an orphaned anchor comes back where its quote is found once in the whole body (a restored
   version, an undo);
5. an anchor whose quote was not found in its own lines when it was made (`by: lines`: a reading
   the server could not follow, or no letters at all) follows its lines alone: the kept ones, else
   the stretch that replaced them, else orphaned.

Clients only draw (WIKI.md §34.11): the block that holds `line_start`, the quote looked for in its
text (`locate` in the clients), else the whole block. Pure functions, no I/O.
"""

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from app.core.doctext import blocks, dates, markers, merge

MAX_QUOTE = 500
MAX_CONTEXT = 64
# Lines around the stretch an anchor's lines became that its quote is looked for in.
WINDOW = 2
# More hits than this in the whole body: too common to tell where it went.
MAX_HITS = 200
# Aligning the old lines with the new (off the event loop, in the transaction of the new head): more
# than a merge's 0.2 s, so a busy server does not fall back to the quotes alone on long bodies.
BUDGET_SECONDS = 1.0

State = Literal["ok", "orphaned"]
By = Literal["text", "lines"]

_LINES = re.compile(r"\r\n|\r|\n")
# A workspace (or standard) emoji written by name: drawn as a picture, never read as text.
EMOJI_NAME = re.compile(r":[a-z0-9][a-z0-9_+-]{1,31}:")
_ASCII_OTHER = re.compile(r"[^0-9a-z]+")
_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_MENTION = re.compile(rf"<@(group:)?({_UUID})>")
_MENTION_ALL = re.compile(r"<!(channel|here)>")
_CODE_FENCE = re.compile(r"^[ \t]*(?:```[A-Za-z0-9_+#.-]*|~~~|\$\$)[ \t]*$")
# What starts a line and is not read as its text: quotes, a heading's #s, a list's mark or
# number and a task's box.
_PREFIX = re.compile(
    r"^(?:[ \t]*>[ \t]?)*[ \t]*"
    r"(?:#{1,4}[ \t]+|(?:[-*•+]|\d{1,3}\.)[ \t]+(?:\[[ xX]\](?:[ \t]+|$))?)?"
)
# A link or an image: its label (an image's caption) is what a reader sees, never the target.
_LINK = re.compile(r"!?\[([^\[\]\n]*)\]\([^)\s]*\)")
# M230: a background colour's name after its `==` (`=={red}text==`).
_BACKGROUND_NAME = re.compile(rf"==\{{(?:{blocks.COLOR_NAMES})\}}(?=\S)")


def split_lines(body: str) -> list[str]:
    """The body's lines as the clients number them (markdown.ts, pageMarkdown.ts)."""
    return _LINES.split(body)


def loose(text: str) -> str:
    """Only the letters and digits of `text`, each NFKC-normalised on its own and lower-cased,
    without emoji names (apps/shared/comment-anchors.json `loose`)."""
    text = EMOJI_NAME.sub("", text)
    if text.isascii():
        return _ASCII_OTHER.sub("", text.lower())
    out: list[str] = []
    for ch in text:
        folded = ch.lower() if ch.isascii() else unicodedata.normalize("NFKC", ch).lower()
        out.extend(c for c in folded if unicodedata.category(c)[0] in "LN")
    return "".join(out)


def squash(text: str) -> str:
    """Runs of white space (line breaks too) as one space, trimmed: a quote as it is shown."""
    return " ".join(text.split())


def visible_line(line: str, names: Mapping[str, str] | None = None) -> str:
    """What a reader sees of one line as text (apps/shared/comment-anchors.json
    `visible_line`). `names`: display names by user or group id (lower case), for mentions."""
    if "<!--task:" in line:
        line = markers.MARKER.sub("", line)
    if _CODE_FENCE.match(line) or blocks.CLOSE.match(line) or blocks.TOC_LINE.match(line):
        return ""
    opener = blocks.OPENER.match(line)
    if opener is not None:
        return blocks._opener_rest(opener.group(1), opener.group(2) or "")
    line = _PREFIX.sub("", line, count=1)
    if "](" in line:
        line = _LINK.sub(r"\1", line)
    if "<@" in line:
        known = names or {}
        line = _MENTION.sub(lambda m: "@" + known.get(m.group(2).lower(), ""), line)
    if "<!" in line:
        line = _MENTION_ALL.sub(lambda m: "@" + m.group(1), line)
    if "{" in line:
        # M230: a text colour's `{name}` / `{/}` and a background's name (never the reader's words).
        line = _BACKGROUND_NAME.sub("==", blocks._without_colors(line))
    # M233: a date chip as its reading (what the phones quote; `2026-12-04`, `2026-12-04 15:00`).
    return dates.readable_line(line)


@dataclass(frozen=True)
class Anchor:
    line_start: int
    line_end: int
    quote: str
    prefix: str = ""
    suffix: str = ""
    state: State = "ok"
    # text: the quote was found in its lines when it was made (moves are checked against it);
    # lines: it was not (or has no letters), and the anchor follows its lines alone.
    by: By = "text"


class _Loose:
    """The loose text of a body's lines in one string, and where each line starts in it."""

    def __init__(self, lines: Sequence[str], names: Mapping[str, str] | None) -> None:
        self.starts = [0]
        parts: list[str] = []
        for line in lines:
            part = loose(visible_line(line, names))
            parts.append(part)
            self.starts.append(self.starts[-1] + len(part))
        self.text = "".join(parts)
        self.count = len(lines)

    def span(self, first: int, last: int) -> tuple[int, int]:
        first = min(max(first, 0), self.count - 1)
        last = min(max(last, first), self.count - 1)
        return self.starts[first], self.starts[last + 1]

    def find(self, q: str, lo: int, hi: int) -> list[int]:
        hits: list[int] = []
        at = self.text.find(q, lo, hi)
        while at >= 0 and len(hits) <= MAX_HITS:
            hits.append(at)
            at = self.text.find(q, at + 1, hi)
        return hits

    def line_at(self, offset: int) -> int:
        return min(bisect_right(self.starts, offset) - 1, self.count - 1)

    def lines_of(self, offset: int, length: int) -> tuple[int, int]:
        return self.line_at(offset), self.line_at(offset + max(length, 1) - 1)


def _fits(text: str, at: int, size: int, before: str, after: str) -> bool:
    return (not before or text[:at].endswith(before)) and (
        not after or text.startswith(after, at + size)
    )


def _fitting(text: _Loose, hits: list[int], q: str, anchor: Anchor) -> list[int]:
    """The hits with the anchor's prefix right before and its suffix right after (all of them
    when it has neither)."""
    before, after = loose(anchor.prefix), loose(anchor.suffix)
    if not before and not after:
        return hits
    return [h for h in hits if _fits(text.text, h, len(q), before, after)]


def _near(text: _Loose, q: str, anchor: Anchor, first: int, last: int) -> int | None:
    """The quote in lines first..last: the hit nearest to `first` of those in their context,
    else of all (the words around it were edited)."""
    lo, hi = text.span(first, last)
    hits = text.find(q, lo, hi)[:MAX_HITS]
    fitting = _fitting(text, hits, q, anchor)
    return min(fitting or hits, key=lambda h: (abs(h - lo), h)) if hits else None


def _once(text: _Loose, q: str, anchor: Anchor) -> int | None:
    """The quote where the whole body has it once: the only hit in its context, else the only
    hit; else none (nobody can tell which)."""
    hits = text.find(q, 0, len(text.text))
    if not hits or len(hits) > MAX_HITS:
        return None
    if anchor.prefix or anchor.suffix:
        fitting = _fitting(text, hits, q, anchor)
        if len(fitting) == 1:
            return fitting[0]
    return hits[0] if len(hits) == 1 else None


def _found(text: _Loose, at: int, q: str, anchor: Anchor, by: By = "text") -> Anchor:
    first, last = text.lines_of(at, len(q))
    return replace(anchor, line_start=first, line_end=last, state="ok", by=by)


def _search(text: _Loose, q: str, anchor: Anchor, first: int, last: int) -> int | None:
    """Where the quote is: in lines first..last in its context; else once in the whole body in
    its context; else in those lines out of it; else once in the whole body."""
    lo, hi = text.span(first, last)
    hits = text.find(q, lo, hi)[:MAX_HITS]
    if anchor.prefix or anchor.suffix:
        fitting = _fitting(text, hits, q, anchor)
        if fitting:
            return min(fitting, key=lambda h: (abs(h - lo), h))
        once = _once(text, q, anchor)
        if once is not None:
            return once
    elif hits:
        return min(hits, key=lambda h: (abs(h - lo), h))
    if hits:
        return min(hits, key=lambda h: (abs(h - lo), h))
    return _once(text, q, anchor)


def place(
    lines: Sequence[str],
    *,
    line_start: int,
    line_end: int,
    quote: str,
    prefix: str = "",
    suffix: str = "",
    names: Mapping[str, str] | None = None,
) -> Anchor:
    """A new anchor on these lines (a client's view of them): the lines narrowed to where the
    quote is in them (± 2 lines, else once in the body); `by: lines` when it is in none."""
    count = len(lines)
    first = min(max(line_start, 0), count - 1)
    last = min(max(line_end, first), count - 1)
    anchor = Anchor(
        line_start=first,
        line_end=last,
        quote=squash(quote)[:MAX_QUOTE],
        prefix=squash(prefix)[-MAX_CONTEXT:],
        suffix=squash(suffix)[:MAX_CONTEXT],
        by="lines",
    )
    q = loose(anchor.quote)
    if not q:
        return anchor
    text = _Loose(lines, names)
    at = _near(text, q, anchor, first, last)
    if at is None:
        at = _search(text, q, anchor, first - WINDOW, last + WINDOW)
    return anchor if at is None else _found(text, at, q, anchor)


def reanchor(
    anchors: Sequence[Anchor],
    old_body: str,
    new_body: str,
    *,
    names: Mapping[str, str] | None = None,
    budget_seconds: float = BUDGET_SECONDS,
) -> list[Anchor]:
    """The anchors (made on `old_body`) moved to `new_body` (the module's rules 1-5)."""
    if old_body == new_body or not anchors:
        return list(anchors)
    old_lines, new_lines = split_lines(old_body), split_lines(new_body)
    mapping = merge.line_map(old_lines, new_lines, budget_seconds=budget_seconds)
    kept = sorted(mapping) if mapping is not None else []
    loaded: list[_Loose] = []

    def text() -> _Loose:
        if not loaded:
            loaded.append(_Loose(new_lines, names))
        return loaded[0]

    count = len(new_lines)

    def clamp(line: int) -> int:
        return min(max(line, 0), count - 1)

    def lost(anchor: Anchor, line: int) -> Anchor:
        line = clamp(line)
        return replace(anchor, line_start=line, line_end=line, state="orphaned")

    out: list[Anchor] = []
    for anchor in anchors:
        q = loose(anchor.quote) if anchor.by == "text" else ""
        if anchor.state == "orphaned" or mapping is None:
            at = _once(text(), q, anchor) if q else None
            if at is not None:
                out.append(_found(text(), at, q, anchor))
            elif anchor.state == "orphaned" or q:
                out.append(lost(anchor, anchor.line_start))
            else:
                out.append(
                    replace(
                        anchor,
                        line_start=clamp(anchor.line_start),
                        line_end=max(clamp(anchor.line_start), clamp(anchor.line_end)),
                    )
                )
            continue
        first = min(max(anchor.line_start, 0), len(old_lines) - 1)
        last = min(max(anchor.line_end, first), len(old_lines) - 1)
        moved = [mapping.get(i) for i in range(first, last + 1)]
        top = moved[0]
        if top is not None and moved == list(range(top, top + len(moved))):
            out.append(replace(anchor, line_start=top, line_end=top + len(moved) - 1))
            continue
        # The stretch the lines became: between the nearest kept lines around them.
        below = bisect_left(kept, first) - 1
        lo = mapping[kept[below]] + 1 if below >= 0 else 0
        above = bisect_right(kept, last)
        hi = mapping[kept[above]] - 1 if above < len(kept) else count - 1
        if q:
            at = _search(text(), q, anchor, lo - WINDOW, hi + WINDOW)
            out.append(_found(text(), at, q, anchor) if at is not None else lost(anchor, lo))
            continue
        inside = [line for line in moved if line is not None]
        if inside:
            out.append(replace(anchor, line_start=min(inside), line_end=max(inside)))
        elif lo <= hi:
            out.append(replace(anchor, line_start=clamp(lo), line_end=clamp(hi)))
        else:
            out.append(lost(anchor, lo))
    return out


def relocate(anchor: Anchor, body: str, *, names: Mapping[str, str] | None = None) -> Anchor:
    """An anchor whose lines are of a version no longer kept (a thread reopened after its
    version was thinned or erased), put on `body`: its quote near its old lines, else once in
    the body, else orphaned; one that follows its lines keeps them (within the body)."""
    lines = split_lines(body)
    count = len(lines)
    first = min(max(anchor.line_start, 0), count - 1)
    q = loose(anchor.quote) if anchor.by == "text" else ""
    if not q:
        return replace(
            anchor, line_start=first, line_end=min(max(anchor.line_end, first), count - 1)
        )
    text = _Loose(lines, names)
    at = _search(text, q, anchor, anchor.line_start - WINDOW, anchor.line_end + WINDOW)
    if at is not None:
        return _found(text, at, q, anchor)
    return replace(anchor, line_start=first, line_end=first, state="orphaned")
