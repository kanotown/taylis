"""M233 (docs/WIKI.md §34.24, CANVAS.md §4.2): date mentions in the canvas dialect.

``<@date:2026-12-04>`` is a date, ``<@date:2026-12-04T15:00+09:00>`` a date with a time (hours and
minutes and the offset it was written in). The syntax and the cases the clients share:
apps/shared/inline-format.json ``date_mention``. Only a real date (and time and offset) is a
mention; anything else stays the text it was. Messages never read them.

What a reader's plain text has of one (``reading``: search snippets, mention excerpts, AI and MCP
readings) is ``2026-12-04``, with a time ``2026-12-04 15:00`` in the offset it was written in.
Reminders on a page keep the mention's value as their anchor (reminders/page_anchors.py): the
values a body holds outside code are ``values_in``.

Review v0.1.105-main (P3): which ``<@date:…>`` are chips follows the renderers' inline precedence
(apps/desktop markdown.ts INLINE_CANVAS, the phones' BodyTokenizer): the date is tried after every
other inline construct, so one inside emphasis (``**…**``, ``*…*``, ``_…_``, ``~~…~~``), a
highlight, a code span, a link's label or URL, or math is the text it was, not a chip. Before, a
date made bold (``**<@date:2026-12-10>**``) still held its reminder (`ok`) and the preview showed
the ``**``; now the reminder is `orphaned`, as for a deleted date.

Pure functions, no imports from the modules (as markers.py).
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

# The token as the clients read it (tried after every other inline construct; the value is
# checked afterwards, `parse`).
# ASCII digits only: `\d` would take any Unicode digit, and a date written in full-width digits
# stays text everywhere (inline-format.json "full-width digits: text").
DATE_MENTION = re.compile(
    r"<@date:([0-9]{4}-[0-9]{2}-[0-9]{2}(?:T[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2})?)>"
)
_VALUE = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})(?:T([0-9]{2}):([0-9]{2})([+-])([0-9]{2}):([0-9]{2}))?"
)
_FENCE = re.compile(r"^\s*(```|~~~)")
_CODE_SPAN = re.compile(r"((`+)(?:(?!\2).)+?\2)")
# The canvas dialect's inline constructs in the renderers' order (markdown.ts INLINE_CANVAS; the
# `_` rule as the server's messages/mentions.py _INLINE, `\w` for `[\p{L}\p{N}_]`): the leftmost
# match wins, and at one place the first alternative. Only the last group (a date mention) is a
# chip; everything before it holds its text. A bare URL stops at `<`, so it never holds one.
_INLINE_CANVAS = re.compile(
    r"\*\*(?:\\.|[^*\n\\])+?\*\*"
    r"|``(?!`)(?:[^`\n]|`(?!`))+?``(?!`)|`[^`\n]+`"
    r"|\*(?:\\.|[^*\n\\])+\*"
    r"|(?<!\w)_(?![\s\u3000_])(?:\\.|[^\n\\_]|(?<=[^\W_])_)*?(?:\\.|[^\s\u3000_\\])_(?!\w)"
    r"|~~(?:\\.|[^~\n\\])+~~"
    r"|\[[^\[\]\n]+\]\((?:https?://[^\s)]+|(?:page|attachment):[0-9a-fA-F-]{36})\)"
    r"|<@group:[0-9a-f-]{36}>|<@[0-9a-f-]{36}>|<!(?:channel|here)>"
    r"|https?://[^\s<>\u3000-\u303f\uff00-\uffef]+"
    r"|\\[_*~`$=]"
    r"|[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,8}|¯\\_\(ツ\)_/¯"
    r"|\$\$(?:\\.|[^$\n\\])+?\$\$"
    r"|\$(?![\s$])(?:\\.|[^$\n\\])*?(?:\\.|[^\s$\\])\$(?![0-9A-Za-z])"
    r"|==(?![\s=])(?:\\.|[^=\n\\])*?(?:\\.|[^\s=\\])=="
    r"|(<@date:([0-9]{4}-[0-9]{2}-[0-9]{2}(?:T[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2})?)>)"
)
# A list item's bullet `* ` is not an emphasis' opener (markdown.ts BULLET); a table row's cells
# are read one by one (splitTableRow: `\|` is a literal pipe).
_STAR_BULLET = re.compile(r"^\s*\*\s+")
_CELL_SEPARATOR = re.compile(r"(?<!\\)\|")
# The longest value: 2026-12-04T15:00+09:00.
MAX_VALUE_LENGTH = 22


@dataclass(frozen=True)
class DateValue:
    """A date mention's value: the day as written, and the instant when it has a time."""

    day: date
    at: datetime | None

    @property
    def timed(self) -> bool:
        return self.at is not None


def parse(value: str) -> DateValue | None:
    """The value of `<@date:value>` when it is a real date (and time and offset), else None."""
    m = _VALUE.fullmatch(value)
    if m is None:
        return None
    try:
        day = date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None
    if m[4] is None:
        return DateValue(day, None)
    hour, minute, off_h, off_m = int(m[4]), int(m[5]), int(m[7]), int(m[8])
    if hour > 23 or minute > 59 or off_h > 14 or off_m > 59:
        return None
    offset = timedelta(hours=off_h, minutes=off_m) * (1 if m[6] == "+" else -1)
    return DateValue(
        day, datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone(offset))
    )


def reading(value: str) -> str | None:
    """`2026-12-04` / `2026-12-04 15:00` (the written clock), None when it is not a date."""
    parsed = parse(value)
    if parsed is None:
        return None
    if parsed.at is None:
        return parsed.day.isoformat()
    return parsed.at.strftime("%Y-%m-%d %H:%M")


def format_value(day: date, at: datetime | None = None) -> str:
    """The canonical value of a date (or of an aware instant in its own offset)."""
    if at is None:
        return day.isoformat()
    offset = at.utcoffset() or timedelta(0)
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(minutes)
    return f"{at:%Y-%m-%dT%H:%M}{sign}{minutes // 60:02d}:{minutes % 60:02d}"


def mention(value: str) -> str:
    return f"<@date:{value}>"


def _sub_outside_code(line: str) -> str:
    """A line with its date mentions as their reading (code spans kept)."""
    parts = _CODE_SPAN.split(line)
    out: list[str] = []
    k = 0
    while k < len(parts):
        if k % 3 == 0:
            out.append(DATE_MENTION.sub(lambda m: reading(m[1]) or m[0], parts[k]))
            k += 1
        else:
            out.append(parts[k])
            k += 2
    return "".join(out)


def readable_line(line: str) -> str:
    """One line (not in fenced code) with its date mentions as readers' text."""
    return _sub_outside_code(line) if "<@date:" in line else line


def _lines_outside_fences(body: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    fence: str | None = None
    for index, line in enumerate(body.split("\n")):
        m = _FENCE.match(line)
        if fence is not None:
            if m and m.group(1) == fence:
                fence = None
            continue
        if m:
            fence = m.group(1)
            continue
        found.append((index, line))
    return found


def chips_in_line(line: str) -> list[str]:
    """The values of the date mentions one line (not in fenced code) shows as chips, in order:
    a real date not held by another inline construct (code, emphasis, a highlight, a link, math)."""
    if "<@date:" not in line:
        return []
    line = _STAR_BULLET.sub("", line, count=1)
    pieces = _CELL_SEPARATOR.split(line) if line.lstrip().startswith("|") else [line]
    values: list[str] = []
    for piece in pieces:
        if "<@date:" not in piece:
            continue
        for m in _INLINE_CANVAS.finditer(piece):
            if m[2] is not None and parse(m[2]) is not None:
                values.append(m[2])
    return values


def values_in(body: str) -> list[str]:
    """The values of the date mentions a body shows as chips (outside code and the other inline
    constructs), in order, repeats kept."""
    if "<@date:" not in body:
        return []
    values: list[str] = []
    for _, line in _lines_outside_fences(body):
        values.extend(chips_in_line(line))
    return values


def line_of(body: str, value: str) -> str | None:
    """The first line that shows the date mention `value` as a chip, or None."""
    if mention(value) not in body:
        return None
    for _, line in _lines_outside_fences(body):
        if value in chips_in_line(line):
            return line
    return None


def shift(old: str, new: str) -> timedelta | None:
    """How far a reminder moves when its mention's value changes from `old` to `new`: the
    difference of the instants when both have a time, else of the days. None when either is not
    a date."""
    a, b = parse(old), parse(new)
    if a is None or b is None:
        return None
    if a.at is not None and b.at is not None:
        return b.at - a.at
    return timedelta(days=(b.day - a.day).days)
