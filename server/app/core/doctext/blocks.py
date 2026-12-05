"""M149 (docs/WIKI.md §22.5, CANVAS.md §4.2): the container lines of the canvas dialect.

A callout is the lines from ``::: callout [icon]`` to a line ``:::``, a toggle from
``::: toggle [title]`` to ``:::`` (the syntax: the ``containers`` section of
apps/shared/canvas_markdown.json). What a reader sees of them is their content: the icon or the
title and the lines inside, never the ``:::`` lines. The search indexes (CONTAINER_SQL) and the
plain-text readings of a body (search snippets, mention excerpts) drop them; the Markdown export
keeps them (it is an export of the dialect).

M156 (WIKI.md §32, canvas_markdown.json `m156`): a callout's colour word
(``::: callout 💡 tone=blue``), a toggle heading's ``#``s (``::: toggle ## 見出し``), the table of
contents line ``[[toc]]``, an image's fragment (``![図](attachment:<id>#w=60&align=center)``) and
the highlight marks (``==text==``) are signs too: the readings of a body and the search indexes drop
them (the highlighted text stays).

M233 (WIKI.md §34.24, inline-format.json `date_mention`): a date mention (``<@date:2026-12-04>``,
``<@date:2026-12-04T15:00+09:00>``) reads as ``2026-12-04`` / ``2026-12-04 15:00`` (dates.py); the
search indexes keep its date and time without ``<@date:``, the offset and ``>``.

M230 (WIKI.md §34.26, inline-format.json `color`): a text colour ``{red}text{/}`` reads as its text
and a background colour ``=={red}text==`` as ``text`` (the colour's name is never a word of the
reading); the search indexes drop every ``{name}`` and ``{/}`` (migration 0151), so "red" does not
find a page for its red text.

Pure functions, no imports from the modules (as markers.py).
"""

import re

from app.core.doctext import dates, markers

# The opener `::: callout 💡` / `::: toggle 見出し` (lower case; the rest of the line is the icon
# or the title) and the close `:::` (canvas_markdown.json `containers`).
OPENER = re.compile(r"^:::[ \t]*(callout|toggle)(?:[ \t]+(.*?))?[ \t]*$")
CLOSE = re.compile(r"^:::[ \t]*$")
_FENCE = re.compile(r"^\s*(```|~~~)")

# The same for PostgreSQL's regexp_replace with the flags 'gn' (newline-sensitive: ^ and $ match
# at every line): an opener's keyword (the icon / title after it stays: it is content) and a
# close line (left empty). Used with MARKER_SQL in one pattern (BODY_SQL) by the search indexes
# canvases_search_idx and wiki_pages_search_idx (migration 0109); unlike the Python reading it
# does not know fenced code (a `:::` line in code is not found by a search, which is fine).
# A capturing group on purpose: in `(?:callout` SQLAlchemy's text() reads `:callout` as a bind
# parameter (the migration runs through op.execute, the tests EXPLAIN through text()).
# M156 (migration 0143): also a callout opener's colour word, a toggle heading's #s, a `[[toc]]`
# line and an image's fragment after its id (lookbehinds keep them to their lines). The highlight's
# `==` need not go: PGroonga's tokenizer reads the text between them as words of its own.
# M233 (migration 0148): a date mention's `<@date:`, its offset and its `>` (the date and the time
# stay, so "2026-12-04" finds it and "date" does not). Capturing groups again for text().
# M230 (migration 0151): a colour's `{name}` (a text colour's opener, a background's name after its
# `==`) and a text colour's closer `{/}`, wherever they are (a pair is not looked for: a stray one
# is no word either).
COLOR_NAMES = "gray|brown|orange|yellow|green|blue|purple|pink|red"
COLOR_SQL = rf"\{{({COLOR_NAMES})\}}|\{{/\}}"
CONTAINER_SQL = (
    r"^:::[ \t]*(callout|toggle)(?=[ \t]|$)|^:::[ \t]*$"
    r"|(?<=^:::[ \t]*callout[^\n]*)[ \t]+tone=[a-z]+(?=[ \t]*$)"
    r"|(?<=^:::[ \t]*toggle)[ \t]+#{1,3}(?=[ \t])"
    r"|^\[\[toc\]\][ \t]*$"
    r"|(?<=\(attachment:[0-9a-fA-F-]{36})#[^)\s]*(?=\))"
    r"|<@date:(?=[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2})?>)"
    r"|(?<=<@date:[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2})[+-][0-9]{2}:[0-9]{2}(?=>)"
    r"|(?<=<@date:[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2})?)>"
    f"|{COLOR_SQL}"
)
# The task markers and the dialect's signs in one pattern (flags 'gn').
BODY_SQL = f"{markers.MARKER_SQL}|{CONTAINER_SQL}"

# M156: the same signs for the Python readings (canvas_markdown.json `m156`, inline-format.json
# `highlight`).
TONE_WORD = re.compile(r"(?:^|[ \t]+)tone=[a-z]+$")
TOGGLE_HEADING = re.compile(r"^#{1,3}[ \t]+(?=\S)")
TOC_LINE = re.compile(r"^\[\[toc\]\][ \t]*$")
IMAGE_FRAGMENT = re.compile(r"(\(attachment:[0-9a-fA-F-]{36})#[^)\s]*(?=\))")
HIGHLIGHT = re.compile(r"==(?![\s=])((?:\\.|[^=\n\\])*?(?:\\.|[^\s=\\]))==")
CODE_SPAN = re.compile(r"((`+)(?:(?!\2).)+?\2)")
# M230 (inline-format.json `color`): a text colour's span (the shared unrolled pattern; a backslash
# right before its `{` makes it text, a `==` a background's name) and a background's name at the
# start of a highlight's text.
COLOR_SPAN = re.compile(
    rf"(?<!\\)(?<!==)\{{(?:{COLOR_NAMES})\}}(?!\{{/\}})"
    rf"[^\\\n{{]*(?:(?:\\.|\{{(?!(?:{COLOR_NAMES}|/)\}}))[^\\\n{{]*)*\{{/\}}"
)
COLOR_OPENER = re.compile(rf"\{{(?:{COLOR_NAMES})\}}")
BACKGROUND_NAME = re.compile(rf"\{{(?:{COLOR_NAMES})\}}(?=\S)")


def _without_colors(line: str) -> str:
    """M230: a line without its text colours' `{name}` and `{/}` (code spans are never read for
    them; a span may hold one)."""
    masked = CODE_SPAN.sub(lambda m: "\0" * len(m[0]), line)
    cut: list[tuple[int, int]] = []
    for m in COLOR_SPAN.finditer(masked):
        opener = COLOR_OPENER.match(masked, m.start())
        assert opener is not None
        cut.append((m.start(), opener.end()))
        cut.append((m.end() - 3, m.end()))
    if not cut:
        return line
    out: list[str] = []
    last = 0
    for start, end in cut:
        out.append(line[last:start])
        last = end
    out.append(line[last:])
    return "".join(out)


def _highlight_text(m: re.Match[str]) -> str:
    """A highlight's text (M230: a background's `{name}` left out)."""
    named = BACKGROUND_NAME.match(m[1])
    return m[1][named.end() :] if named else m[1]


def _inline_signs(line: str) -> str:
    """M156: a line without its images' fragments and its highlights' `==` (code spans kept).
    M233: its date mentions as their readings. M230: its colours' signs."""
    if "{" in line:
        line = _without_colors(line)
    if "==" not in line and "attachment:" not in line and "<@date:" not in line:
        return line
    parts = CODE_SPAN.split(line)
    out: list[str] = []
    k = 0
    while k < len(parts):
        if k % 3 == 0:
            piece = IMAGE_FRAGMENT.sub(r"\1", parts[k])
            if "<@date:" in piece:
                piece = dates.DATE_MENTION.sub(lambda m: dates.reading(m[1]) or m[0], piece)
            out.append(HIGHLIGHT.sub(_highlight_text, piece) if "==" in piece else piece)
            k += 1
        else:
            out.append(parts[k])
            k += 2
    return "".join(out)


def _opener_rest(kind: str, rest: str) -> str:
    """M156: what a reader sees of an opener's rest: a callout's icon without its colour word, a
    toggle heading's title without its #s."""
    rest = rest.strip()
    if kind == "callout":
        return TONE_WORD.sub("", rest).strip()
    return TOGGLE_HEADING.sub("", rest)


def strip_container_markers(text: str) -> str:
    """The text without the container lines: an opener becomes its icon or title (or goes when
    it has none), a close goes. M156: without a `[[toc]]` line, a callout's colour word, a toggle
    heading's #s, an image's fragment and a highlight's `==`. M233: date mentions as their
    readings. M230: text colours as their text, a background's name left out. Lines in fenced
    code are kept as they are."""
    if (
        ":::" not in text
        and "[[toc]]" not in text
        and "==" not in text
        and "attachment:" not in text
        and "<@date:" not in text
        and "{" not in text
    ):
        return text
    out: list[str] = []
    fence: str | None = None
    for line in text.split("\n"):
        m = _FENCE.match(line)
        if fence is not None:
            if m and m.group(1) == fence:
                fence = None
            out.append(line)
            continue
        if m:
            fence = m.group(1)
            out.append(line)
            continue
        opener = OPENER.match(line)
        if opener is not None:
            rest = _opener_rest(opener.group(1), opener.group(2) or "")
            if rest:
                out.append(_inline_signs(rest))
            continue
        if CLOSE.match(line) or TOC_LINE.match(line):
            continue
        out.append(_inline_signs(line))
    return "\n".join(out)


def reading_text(body: str) -> str:
    """A body as a reader sees it in plain text: without task markers and container lines."""
    return strip_container_markers(markers.strip(body))
