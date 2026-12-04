"""Wiki databases without the database (docs/WIKI.md §5, M123): property values, conversions
between types, filters and sorts. Pure functions on the stored JSON, so the query of 5,000 rows
stays in plain Python (§5.4) and the tests can call them directly.

A schema is {"properties": [prop]}; a prop is {"id", "name", "type", "options"?, "number_format"?,
"relation"?: {"database_id", "pair_id", "primary"}}. A row's values are {prop_id: value} for the
stored types; relations are kept in wiki_relations and come in as `Ctx.relations`.
"""

import hashlib
import json
import math
import re
import secrets
import statistics
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any, get_args
from uuid import UUID
from zoneinfo import ZoneInfo

from app.core.collation import name_key
from app.modules.wiki.db_schemas import MAX_CONDITIONS, CalcFn, RelativeDate

MAX_ROWS = 5000
MAX_PROPERTIES = 50
MAX_OPTIONS = 200
MAX_VIEWS = 20
# M222 (WIKI.md §34.3-3): page-only views of a database, apart from its own MAX_VIEWS.
MAX_HOST_VIEWS = 100
MAX_TEXT = 2000
MAX_URL = 2000

TITLE_ID = "title"
# M221: the zone of a relative date when the query names none (the lab's, as the tasks').
LAB_ZONE = ZoneInfo("Asia/Tokyo")
# The types whose values a row keeps in `props`.
STORED = frozenset(
    ("text", "number", "select", "multi_select", "date", "person", "checkbox", "url")
)
COMPUTED = frozenset(("created_time", "updated_time", "created_by", "updated_by"))
TEXTUAL = frozenset(("title", "text", "url"))
DATEISH = frozenset(("date", "created_time", "updated_time"))
PEOPLE = frozenset(("person", "created_by", "updated_by"))
COLORS = ("gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red")


class InvalidValue(ValueError):
    """A value that does not fit its property (422 wiki_invalid_property_value)."""


class InvalidView(ValueError):
    """A sort or filter that does not fit the schema (400 wiki_invalid_view)."""


def new_id(taken: Iterable[str] = ()) -> str:
    used = set(taken)
    while True:
        candidate = secrets.token_hex(5)
        if candidate not in used and not candidate.isdigit():
            return candidate


@dataclass
class Row:
    """A row as the query needs it (no body)."""

    id: UUID
    title: str
    icon: str | None
    props: dict[str, Any]
    position: str
    version: int
    head_rev_id: UUID
    created_at: datetime
    created_by: UUID
    updated_at: datetime
    updated_by: UUID


@dataclass
class Ctx:
    """What values are read with: people's names, who asks, and the relation cells (the linked
    rows the asker can read, and which cells also link to rows they cannot)."""

    names: Mapping[str, str] = field(default_factory=dict)
    actor_id: str | None = None
    # prop_id → row id → linked row ids the asker can read, in order.
    relations: Mapping[str, Mapping[UUID, Sequence[UUID]]] = field(default_factory=dict)
    # prop_id → rows whose cell also links to rows the asker cannot read.
    hidden: Mapping[str, set[UUID]] = field(default_factory=dict)
    # row id → title (relation cells as text: only readable rows).
    titles: Mapping[UUID, str] = field(default_factory=dict)
    # M221: the query's zone (its `tz`): a time's day in a date filter (None: the time's own
    # offset, as before M221), and the zone of today for a relative date (None: Asia/Tokyo).
    zone: tzinfo | None = None
    # M221: today for a relative date (None: now in `zone`, else Asia/Tokyo).
    today: date | None = None

    def today_in(self) -> date:
        if self.today is None:
            self.today = datetime.now(UTC).astimezone(self.zone or LAB_ZONE).date()
        return self.today


def default_schema() -> dict[str, Any]:
    """A new database: the title property alone (its name "" is the clients' word, 「名前」)."""
    return {"properties": [{"id": TITLE_ID, "name": "", "type": "title"}]}


# REVIEW-v0.1.43 #2 (WIKI.md §5.7): a saved relation condition's value that names a row the reader
# cannot read is shown as "restricted:<n>" (n: the condition's index in the stored view). The
# stored view keeps the real id; saving the view with the marker keeps that condition's id.
RESTRICTED = "restricted:"


def is_restricted(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(RESTRICTED)


def restricted_index(value: str) -> int | None:
    raw = value[len(RESTRICTED) :]
    return int(raw) if raw.isdigit() and len(raw) <= 3 else None


def view_doc(view_id: str, view: Mapping[str, Any]) -> dict[str, Any]:
    doc = {
        "id": view_id,
        "name": view.get("name", ""),
        "type": view.get("type", "table"),
        "columns": list(view.get("columns") or []),
        "sort": list(view.get("sort") or []),
        "filter": view.get("filter"),
        "date_prop_id": view.get("date_prop_id"),
        # M147 (WIKI.md §22.4).
        "group_by": view.get("group_by"),
        "cover": view.get("cover", "body"),
        "card_size": view.get("card_size", "medium"),
        # M221 (WIKI.md §34.3-2).
        "calcs": dict(view.get("calcs") or {}),
    }
    # M222 (WIKI.md §34.3-3): a page-only view names its page (a database's own view has no key).
    if view.get("host_page_id"):
        doc["host_page_id"] = str(view["host_page_id"])
    return doc


# M222: what a stored view keeps that the API never shows: the Notion sync's fingerprint of what
# it wrote (`source_hash`: a view nobody changed in Taylis since is the sync's to replace) and
# when a page-only view was last saved (`saved_at`: one whose page was saved since without its
# embed is left over, and goes).
PRIVATE_VIEW_KEYS = frozenset(("source_hash", "saved_at"))
# M222: the `host_page_id` shown for a page-only view of a page the reader cannot read.
HIDDEN_HOST = "00000000-0000-0000-0000-000000000000"


def host_of(view: Mapping[str, Any]) -> str | None:
    """The page a page-only view belongs to (None: one of the database's own views)."""
    host = view.get("host_page_id")
    return str(host) if host else None


def public_view(view: Mapping[str, Any]) -> dict[str, Any]:
    """A stored view as the API shows it (without the private keys)."""
    return {k: v for k, v in view.items() if k not in PRIVATE_VIEW_KEYS}


def view_hash(view: Mapping[str, Any]) -> str:
    """M222: a stored view's fingerprint (its public keys; the defaults a key left out takes
    count as written), to tell whether it changed since the sync wrote it."""
    doc = view_doc(str(view.get("id", "")), view)
    text = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def default_views() -> list[dict[str, Any]]:
    """A new database's one table view (name "": the clients' word, 「表」)."""
    return [view_doc(new_id(), {})]


def props_by_id(schema: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["id"]: p for p in schema.get("properties", [])}


# --- values --------------------------------------------------------------------------------------

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_day(text: str) -> date:
    if not _DATE.match(text):
        raise InvalidValue("A date is YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise InvalidValue("Not a date") from exc


def _parse_moment(text: str) -> datetime:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise InvalidValue("A time is ISO 8601 with its offset") from exc
    if moment.tzinfo is None:
        raise InvalidValue("A time needs its offset (+09:00)")
    return moment


def _date_value(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        raw = {"start": raw, "end": None, "time": "T" in raw}
    if not isinstance(raw, dict) or not isinstance(raw.get("start"), str):
        raise InvalidValue("A date is {start, end, time}")
    timed = bool(raw.get("time", False))
    end = raw.get("end")
    if end is not None and not isinstance(end, str):
        raise InvalidValue("A date's end is a string or null")
    if timed:
        start_at = _parse_moment(raw["start"])
        end_at = _parse_moment(end) if end else None
        if end_at is not None and end_at < start_at:
            raise InvalidValue("A date range ends before it starts")
        return {
            "start": start_at.isoformat(),
            "end": end_at.isoformat() if end_at else None,
            "time": True,
        }
    start_day = _parse_day(raw["start"])
    end_day = _parse_day(end) if end else None
    if end_day is not None and end_day < start_day:
        raise InvalidValue("A date range ends before it starts")
    return {
        "start": start_day.isoformat(),
        "end": end_day.isoformat() if end_day else None,
        "time": False,
    }


def day_of(text: str) -> date:
    """The calendar day of a stored date or time (a time on its own offset's day)."""
    return date.fromisoformat(text[:10])


def day_in(text: str, zone: tzinfo | None) -> date:
    """The day of a stored date or time: a time on `zone`'s day (None: its own offset's)."""
    if zone is not None and len(text) > 10:
        return datetime.fromisoformat(text).astimezone(zone).date()
    return day_of(text)


def date_span(value: Any, zone: tzinfo | None = None) -> tuple[date, date] | None:
    """(first day, last day) of a stored date value (M221: a time on `zone`'s day)."""
    if not isinstance(value, dict) or not isinstance(value.get("start"), str):
        return None
    first = day_in(value["start"], zone)
    last = day_in(value["end"], zone) if value.get("end") else first
    return first, max(first, last)


def is_url(text: str) -> bool:
    return bool(re.match(r"^https?://[^\s/$.?#][^\s]*$", text, re.IGNORECASE))


def normalize_value(prop: Mapping[str, Any], raw: Any, *, known_users: set[str] | None) -> Any:
    """The stored form of a value for `prop` (None: the cell is empty), or InvalidValue.
    `known_users`: the ids a person value may name (None: not checked)."""
    kind = prop["type"]
    if raw is None:
        return None
    if kind == "text":
        if not isinstance(raw, str):
            raise InvalidValue("Text is a string")
        text = raw.replace("\r\n", "\n").strip()
        if len(text) > MAX_TEXT:
            raise InvalidValue(f"Text is at most {MAX_TEXT} characters")
        return text or None
    if kind == "url":
        if not isinstance(raw, str):
            raise InvalidValue("A URL is a string")
        text = raw.strip()
        if not text:
            return None
        if len(text) > MAX_URL or not is_url(text):
            raise InvalidValue("A URL starts with http:// or https://")
        return text
    if kind == "number":
        if isinstance(raw, bool) or not isinstance(raw, int | float):
            raise InvalidValue("A number is a number")
        number = float(raw)
        if not math.isfinite(number) or abs(number) > 1e15:
            raise InvalidValue("The number is out of range")
        return number
    if kind == "checkbox":
        if not isinstance(raw, bool):
            raise InvalidValue("A checkbox is true or false")
        return raw or None
    if kind == "select":
        if not isinstance(raw, str):
            raise InvalidValue("A select is an option id")
        if raw not in {o["id"] for o in prop.get("options", [])}:
            raise InvalidValue("No such option")
        return raw
    if kind == "multi_select":
        if not isinstance(raw, list) or not all(isinstance(v, str) for v in raw):
            raise InvalidValue("A multi-select is a list of option ids")
        options = {o["id"] for o in prop.get("options", [])}
        ids = list(dict.fromkeys(raw))
        if any(v not in options for v in ids):
            raise InvalidValue("No such option")
        return ids or None
    if kind == "person":
        if not isinstance(raw, list) or not all(isinstance(v, str) for v in raw):
            raise InvalidValue("A person value is a list of user ids")
        try:
            ids = list(dict.fromkeys(str(UUID(v)) for v in raw))
        except ValueError as exc:
            raise InvalidValue("Not a user id") from exc
        if len(ids) > 50:
            raise InvalidValue("At most 50 people")
        if known_users is not None and any(v not in known_users for v in ids):
            raise InvalidValue("No such user")
        return ids or None
    if kind == "date":
        return _date_value(raw)
    raise InvalidValue("This property cannot be set")


# M145 (WIKI.md §22.3): a row template's dynamic values, put in when a row is made from it.
TODAY = "@today"
ME = "@me"


def normalize_template_value(
    prop: Mapping[str, Any], raw: Any, *, known_users: set[str] | None
) -> Any:
    """A row template's value: as normalize_value, and a date may be 「今日」
    ({"start": "@today"} or "@today") and a person value may name 「自分」 ("@me")."""
    kind = prop["type"]
    if kind == "date" and (raw == TODAY or (isinstance(raw, dict) and raw.get("start") == TODAY)):
        if isinstance(raw, dict) and (raw.get("end") is not None or raw.get("time")):
            raise InvalidValue("「今日」 is a day without an end")
        return {"start": TODAY, "end": None, "time": False}
    if kind == "person" and isinstance(raw, list) and ME in raw:
        rest = normalize_value(prop, [v for v in raw if v != ME], known_users=known_users) or []
        return [ME, *rest][:50]
    return normalize_value(prop, raw, known_users=known_users)


def expand_dynamic(props: Mapping[str, Any], *, today: date, me: str) -> dict[str, Any]:
    """A row template's values for a new row: 「今日」 → today, 「自分」 → me."""
    out: dict[str, Any] = {}
    for key, value in props.items():
        if isinstance(value, dict) and value.get("start") == TODAY:
            value = {"start": today.isoformat(), "end": None, "time": False}
        elif isinstance(value, list) and ME in value:
            value = list(dict.fromkeys(me if v == ME else v for v in value))
        out[key] = value
    return out


# --- values as text (CSV, search, conversions) ---------------------------------------------------


def _number_text(number: float) -> str:
    if number.is_integer():
        return str(int(number))
    return f"{number:.15g}"


def _option_names(prop: Mapping[str, Any]) -> dict[str, str]:
    return {o["id"]: o["name"] for o in prop.get("options", [])}


def _date_text(value: Mapping[str, Any]) -> str:
    if value.get("end"):
        return f"{value['start']} → {value['end']}"
    return str(value["start"])


def cell_value(prop: Mapping[str, Any], row: Row) -> Any:
    """The value of `prop` for the row, computed ones too (relations are in Ctx)."""
    kind = prop["type"]
    if kind == "title":
        return row.title or None
    if kind == "created_time":
        return {"start": row.created_at.isoformat(), "end": None, "time": True}
    if kind == "updated_time":
        return {"start": row.updated_at.isoformat(), "end": None, "time": True}
    if kind == "created_by":
        return [str(row.created_by)]
    if kind == "updated_by":
        return [str(row.updated_by)]
    return row.props.get(prop["id"])


def value_text(prop: Mapping[str, Any], value: Any, ctx: Ctx) -> str:
    """A stored value as plain text (CSV, the search text, a conversion to text)."""
    if value is None:
        return ""
    kind = prop["type"]
    if kind in ("title", "text", "url"):
        return str(value)
    if kind == "number":
        return _number_text(float(value))
    if kind == "checkbox":
        return "Yes" if value else "No"
    if kind == "select":
        return _option_names(prop).get(value, "")
    if kind == "multi_select":
        names = _option_names(prop)
        return ", ".join(names[v] for v in value if v in names)
    if kind in DATEISH:
        return _date_text(value)
    if kind in PEOPLE:
        return ", ".join(ctx.names.get(v, "") for v in value if ctx.names.get(v))
    return ""


def relation_text(prop_id: str, row_id: UUID, ctx: Ctx, hidden_label: str) -> str:
    titles = [ctx.titles.get(t, "") for t in ctx.relations.get(prop_id, {}).get(row_id, ())]
    if row_id in ctx.hidden.get(prop_id, set()):
        titles.append(hidden_label)
    return ", ".join(titles)


def search_text(
    schema: Mapping[str, Any], props: Mapping[str, Any], names: Mapping[str, str]
) -> str:
    """wiki_pages.props_text: the stored values as words for search (WIKI.md §8.1). Relations
    are not in it (a linked row's title must not be found through a row that links to it)."""
    ctx = Ctx(names=names)
    out = []
    for prop in schema.get("properties", []):
        if prop["type"] in STORED:
            text = value_text(prop, props.get(prop["id"]), ctx)
            if text:
                out.append(text)
    return "\n".join(out)


# --- conversions (WIKI.md §5.2) ------------------------------------------------------------------

_YES = {"yes", "true", "1", "✓", "✔", "☑", "x", "はい", "済", "on"}
_NO = {"no", "false", "0", "いいえ", "off", "-"}
_JP_DATE = re.compile(r"^(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日$")
_SLASH_DATE = re.compile(r"^(\d{4})[/.-](\d{1,2})[/.-](\d{1,2})$")
_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
    )
}
_EN_DATE = re.compile(r"^([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),\s*(\d{4})$")


def _day_from_text(text: str) -> date | None:
    text = text.strip()
    for pattern in (_JP_DATE, _SLASH_DATE):
        found = pattern.match(text)
        if found:
            try:
                return date(int(found[1]), int(found[2]), int(found[3]))
            except ValueError:
                return None
    found = _EN_DATE.match(text)
    if found and found[1].lower() in _MONTHS:
        try:
            return date(int(found[3]), _MONTHS[found[1].lower()], int(found[2]))
        except ValueError:
            return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def date_from_text(text: str) -> dict[str, Any] | None:
    parts = [p.strip() for p in text.split("→")]
    if len(parts) > 2 or not parts[0]:
        return None
    try:
        timed = "T" in parts[0] and _parse_moment(parts[0]) is not None
    except InvalidValue:
        timed = False
    if timed:
        try:
            return _date_value(
                {"start": parts[0], "end": parts[1] if len(parts) == 2 else None, "time": True}
            )
        except InvalidValue:
            return None
    days = [_day_from_text(p) for p in parts]
    if any(d is None for d in days):
        return None
    first = days[0]
    last = days[1] if len(days) == 2 else None
    assert first is not None
    if last is not None and last < first:
        return None
    return {"start": first.isoformat(), "end": last.isoformat() if last else None, "time": False}


def number_from_text(text: str) -> float | None:
    cleaned = text.strip().replace(",", "").replace("\uff0c", "")
    cleaned = cleaned.removeprefix("¥").removeprefix("￥").removesuffix("円").strip()
    percent = cleaned.endswith("%")
    cleaned = cleaned.removesuffix("%").strip()
    try:
        number = float(cleaned)
    except ValueError:
        return None
    if not math.isfinite(number) or abs(number) > 1e15:
        return None
    return number / 100 if percent else number


def split_list(text: str) -> list[str]:
    parts = (" ".join(p.split()) for p in re.split("[,\u3001\uff0c]", text))
    return [part for part in parts if part]


@dataclass
class Conversion:
    """Turning every row's value of one property into a new type."""

    old: Mapping[str, Any]
    new: dict[str, Any]
    ctx: Ctx
    # A person's name (display name or username, case folded) → user id.
    people: Mapping[str, str] = field(default_factory=dict)

    def prepare(self, values: Iterable[Any]) -> None:
        """Before converting to a select / multi-select: one option for each distinct word, in
        first-seen order (the old type's options keep their ids and colours)."""
        if self.new["type"] not in ("select", "multi_select"):
            return
        options: list[dict[str, Any]] = []
        by_name: dict[str, dict[str, Any]] = {}
        if self.old["type"] in ("select", "multi_select"):
            for option in self.old.get("options", []):
                options.append(dict(option))
                by_name.setdefault(option["name"].casefold(), options[-1])
        for value in values:
            for word in self._words(value):
                if word.casefold() in by_name or len(options) >= MAX_OPTIONS:
                    continue
                option = {
                    "id": new_id(o["id"] for o in options),
                    "name": word[:100],
                    "color": COLORS[len(options) % len(COLORS)],
                }
                options.append(option)
                by_name[word.casefold()] = option
        self.new["options"] = options
        self._by_name = {k: v["id"] for k, v in by_name.items()}

    def _words(self, value: Any) -> list[str]:
        if value is None:
            return []
        if self.old["type"] in ("select", "multi_select"):
            return []  # the old options are kept as they are
        text = value_text(self.old, value, self.ctx)
        if not text:
            return []
        if self.new["type"] == "multi_select":
            return split_list(text)
        return [" ".join(text.split())[:100]]

    def convert(self, value: Any) -> tuple[Any, bool]:
        """(the new value or None, whether something was lost)."""
        if value is None:
            return None, False
        old, new = self.old["type"], self.new["type"]
        if new in COMPUTED or new == "relation" or old == "relation":
            return None, True
        if old == new:
            return value, False
        if old == "select" and new == "multi_select":
            return [value], False
        if old == "multi_select" and new == "select":
            return (value[0] if value else None), len(value) > 1
        if old in PEOPLE and new == "person":
            return list(value), False
        if old in DATEISH and new == "date":
            return dict(value), False
        if old == "number" and new == "checkbox":
            return (float(value) != 0) or None, False
        if old == "checkbox" and new == "number":
            return (1.0 if value else 0.0), False
        text = value_text(self.old, value, self.ctx)
        converted = self.from_text(text)
        if new == "checkbox":
            return converted, self.lost_checkbox(text)
        return converted, converted is None and bool(text)

    def from_text(self, text: str) -> Any:
        new = self.new["type"]
        text = text.strip()
        if not text:
            return None
        if new == "text":
            return text[:MAX_TEXT]
        if new == "url":
            return text if is_url(text) and len(text) <= MAX_URL else None
        if new == "number":
            return number_from_text(text)
        if new == "checkbox":
            return True if text.casefold() in _YES else None
        if new == "date":
            return date_from_text(text)
        if new == "select":
            return getattr(self, "_by_name", {}).get(" ".join(text.split())[:100].casefold())
        if new == "multi_select":
            by_name = getattr(self, "_by_name", {})
            ids = [by_name[w.casefold()] for w in split_list(text) if w.casefold() in by_name]
            return list(dict.fromkeys(ids)) or None
        if new == "person":
            ids = [self.people.get(w.casefold()) for w in split_list(text)]
            found = [i for i in ids if i]
            return list(dict.fromkeys(found)) if found and len(found) == len(ids) else None
        return None

    def lost_checkbox(self, text: str) -> bool:
        return text.casefold() not in _YES | _NO


# --- filters -------------------------------------------------------------------------------------

Predicate = Callable[[Row], bool]

_OPS: dict[str, frozenset[str]] = {
    "text": frozenset(
        (
            "contains",
            "not_contains",
            "equals",
            "not_equals",
            "starts_with",
            "is_empty",
            "is_not_empty",
        )
    ),
    "number": frozenset(
        ("equals", "not_equals", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty")
    ),
    "select": frozenset(("equals", "not_equals", "is_empty", "is_not_empty")),
    "multi_select": frozenset(("contains", "not_contains", "is_empty", "is_not_empty")),
    "date": frozenset(
        (
            "equals",
            "before",
            "after",
            "on_or_before",
            "on_or_after",
            "between",
            "is_empty",
            "is_not_empty",
        )
    ),
    "person": frozenset(("contains", "not_contains", "is_empty", "is_not_empty")),
    "checkbox": frozenset(("equals",)),
    "relation": frozenset(("contains", "not_contains", "is_empty", "is_not_empty")),
}


def _family(kind: str) -> str:
    if kind in TEXTUAL:
        return "text"
    if kind in DATEISH:
        return "date"
    if kind in PEOPLE:
        return "person"
    return kind


def ops_for(kind: str) -> frozenset[str]:
    return _OPS[_family(kind)]


def _filter_day(value: Any) -> date:
    if not isinstance(value, str):
        raise InvalidView("A date filter takes YYYY-MM-DD")
    try:
        return _parse_day(value)
    except InvalidValue as exc:
        raise InvalidView(str(exc)) from exc


# --- relative dates (M221, WIKI.md §34.3-2) ------------------------------------------------------

RELATIVE = frozenset(get_args(RelativeDate))
# The relative dates counted in days, which take `n`.
RELATIVE_DAYS = frozenset(("past_days", "next_days"))


def is_relative(value: Any) -> bool:
    return isinstance(value, dict) and "relative" in value


def _month_start(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def relative_span(value: Mapping[str, Any], today: date) -> tuple[date, date]:
    """(first day, last day) of a relative date on `today` (InvalidView if it is not one)."""
    kind = value.get("relative")
    n = value.get("n")
    if not isinstance(kind, str) or kind not in RELATIVE or set(value) - {"relative", "n"}:
        raise InvalidView("A relative date is {relative, n?}")
    if kind in RELATIVE_DAYS:
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 365:
            raise InvalidView("past_days and next_days take n from 1 to 365")
        if kind == "past_days":
            return today - timedelta(days=n), today
        return today, today + timedelta(days=n)
    if n is not None:
        raise InvalidView("Only past_days and next_days take n")
    if kind in ("today", "tomorrow", "yesterday"):
        day = today + timedelta(days={"today": 0, "tomorrow": 1, "yesterday": -1}[kind])
        return day, day
    step = {"this": 0, "last": -1, "next": 1}[kind.split("_")[0]]
    if kind.endswith("_week"):
        monday = today - timedelta(days=today.weekday()) + timedelta(weeks=step)
        return monday, monday + timedelta(days=6)
    if kind.endswith("_month"):
        first = _month_start(today, step)
        return first, _month_start(first, 1) - timedelta(days=1)
    year = today.year + step
    return date(year, 1, 1), date(year, 12, 31)


def _filter_bounds(value: Any, ctx: Ctx) -> tuple[date, date]:
    """(first day, last day) a date condition's value stands for: a day, or a relative date."""
    if is_relative(value):
        return relative_span(value, ctx.today_in())
    day = _filter_day(value)
    return day, day


def _condition(prop: Mapping[str, Any], op: str, value: Any, ctx: Ctx) -> Predicate:
    kind = prop["type"]
    pid = prop["id"]
    if op not in ops_for(kind):
        raise InvalidView(f"{op} does not apply to a {kind} property")
    if kind == "relation":
        links = ctx.relations.get(pid, {})
        hidden = ctx.hidden.get(pid, set())
        if op in ("is_empty", "is_not_empty"):
            want = op == "is_empty"
            return lambda r: (not links.get(r.id) and r.id not in hidden) == want
        if is_restricted(value):
            # A saved condition on a row this person cannot read, as their copy of the view
            # shows it (WIKI.md §5.7): it is an unreadable row, which matches nothing.
            return (lambda r: False) if op == "contains" else (lambda r: True)
        try:
            target = UUID(str(value))
        except ValueError as exc:
            raise InvalidView("A relation filter takes a row id") from exc
        # Only the rows the asker can read are looked at (an unreadable row matches nothing).
        if op == "contains":
            return lambda r: target in links.get(r.id, ())
        return lambda r: target not in links.get(r.id, ())

    def get(row: Row) -> Any:
        return cell_value(prop, row)

    if op == "is_empty":
        return lambda r: get(r) in (None, "", [])
    if op == "is_not_empty":
        return lambda r: get(r) not in (None, "", [])
    family = _family(kind)
    if family == "text":
        if not isinstance(value, str):
            raise InvalidView("A text filter takes text")
        needle = value.casefold()
        if op == "contains":
            return lambda r: needle in (get(r) or "").casefold()
        if op == "not_contains":
            return lambda r: needle not in (get(r) or "").casefold()
        if op == "equals":
            return lambda r: (get(r) or "").casefold() == needle
        if op == "not_equals":
            return lambda r: (get(r) or "").casefold() != needle
        return lambda r: (get(r) or "").casefold().startswith(needle)
    if family == "number":
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise InvalidView("A number filter takes a number")
        n = float(value)
        compare: dict[str, Callable[[float], bool]] = {
            "equals": lambda v: v == n,
            "not_equals": lambda v: v != n,
            "gt": lambda v: v > n,
            "gte": lambda v: v >= n,
            "lt": lambda v: v < n,
            "lte": lambda v: v <= n,
        }
        test = compare[op]
        if op == "not_equals":
            return lambda r: get(r) is None or test(float(get(r)))
        return lambda r: get(r) is not None and test(float(get(r)))
    if family == "checkbox":
        if not isinstance(value, bool):
            raise InvalidView("A checkbox filter takes true or false")
        return lambda r: bool(get(r)) == value
    if family == "select":
        if not isinstance(value, str):
            raise InvalidView("A select filter takes an option id")
        if op == "equals":
            return lambda r: get(r) == value
        return lambda r: get(r) != value
    if family == "multi_select":
        if not isinstance(value, str):
            raise InvalidView("A multi-select filter takes an option id")
        if op == "contains":
            return lambda r: value in (get(r) or ())
        return lambda r: value not in (get(r) or ())
    if family == "person":
        if not isinstance(value, str):
            raise InvalidView("A person filter takes a user id or me")
        who = ctx.actor_id if value == "me" else value
        if op == "contains":
            return lambda r: who in (get(r) or ())
        return lambda r: who not in (get(r) or ())
    # dates: a range matches when it touches the day(s) asked for. M221: a relative date is a
    # day or a span of days (this week …); a time is on its day in the query's zone (relative:
    # Asia/Tokyo without one).
    if op == "between":
        if not isinstance(value, dict) or is_relative(value):
            raise InvalidView("between takes {start, end}")
        low = _filter_bounds(value.get("start"), ctx)[0]
        high = _filter_bounds(value.get("end"), ctx)[1]
        relative = is_relative(value.get("start")) or is_relative(value.get("end"))
    else:
        low, high = _filter_bounds(value, ctx)
        relative = is_relative(value)
    zone = ctx.zone or (LAB_ZONE if relative else None)

    def span(row: Row) -> tuple[date, date] | None:
        return date_span(get(row), zone)

    tests: dict[str, Callable[[tuple[date, date]], bool]] = {
        "equals": lambda s: s[0] <= high and s[1] >= low,
        "between": lambda s: s[0] <= high and s[1] >= low,
        "before": lambda s: s[0] < low,
        "after": lambda s: s[1] > high,
        "on_or_before": lambda s: s[0] <= high,
        "on_or_after": lambda s: s[1] >= low,
    }
    date_test = tests[op]

    def matches(row: Row) -> bool:
        found = span(row)
        return found is not None and date_test(found)

    return matches


def iter_conditions(group: Mapping[str, Any] | None) -> Iterator[dict[str, Any]]:
    """Every condition of a filter, depth first (M221): its own, then each group's in order —
    the numbering of "restricted:<n>" (WIKI.md §5.7)."""
    if not group:
        return
    yield from group.get("conditions") or []
    for sub in group.get("groups") or []:
        yield from sub.get("conditions") or []


def prune_conditions(
    group: dict[str, Any] | None, drop: Callable[[Mapping[str, Any]], bool]
) -> None:
    """Remove the conditions `drop` names (a property deleted, an option removed) from the
    filter and its groups; a group left without conditions goes too."""
    if not group:
        return
    group["conditions"] = [c for c in group.get("conditions") or [] if not drop(c)]
    if "groups" not in group:
        return
    kept = []
    for sub in group.get("groups") or []:
        sub["conditions"] = [c for c in sub.get("conditions") or [] if not drop(c)]
        if sub["conditions"]:
            kept.append(sub)
    group["groups"] = kept


def _compile_group(
    props: Mapping[str, Mapping[str, Any]], group: Mapping[str, Any], ctx: Ctx, *, outer: bool
) -> Predicate | None:
    tests = [
        _condition(props[c["prop_id"]], c["op"], c.get("value"), ctx)
        for c in group.get("conditions") or []
        if c["prop_id"] in props
    ]
    if outer:  # M221: one level of groups, as Notion's
        for sub in group.get("groups") or []:
            inner = _compile_group(props, sub, ctx, outer=False)
            if inner is not None:
                tests.append(inner)
    if not tests:
        return None
    if len(tests) == 1:
        return tests[0]
    if group.get("combinator", "and") == "or":
        return lambda r: any(t(r) for t in tests)
    return lambda r: all(t(r) for t in tests)


def compile_filter(
    schema: Mapping[str, Any], group: Mapping[str, Any] | None, ctx: Ctx
) -> Predicate | None:
    """One predicate for a filter (None: everything): its conditions and (M221) its groups,
    joined by its combinator. Conditions on a property that is gone are left out (a saved view
    may name one), and so is a group left without conditions."""
    if not group:
        return None
    return _compile_group(props_by_id(schema), group, ctx, outer=True)


def check_view(schema: Mapping[str, Any], view: Mapping[str, Any]) -> None:
    """A saved view's sort, filter, calendar property and (M221) calculations fit the schema
    (InvalidView)."""
    props = props_by_id(schema)
    for key in view.get("sort") or []:
        prop = props.get(key["prop_id"])
        if prop is None or prop["type"] == "relation":
            raise InvalidView("Sort by a property of the database (not a relation)")
    group = view.get("filter")
    if group:
        conditions = list(iter_conditions(group))
        if any(c["prop_id"] not in props for c in conditions):
            raise InvalidView("Filter by a property of the database")
        if len(conditions) > MAX_CONDITIONS:
            raise InvalidView(f"At most {MAX_CONDITIONS} conditions in a filter")
        compile_filter(schema, group, Ctx(actor_id="me"))
    check_calcs(schema, view.get("calcs"))
    if view.get("type") == "calendar":
        prop = props.get(view.get("date_prop_id") or "")
        if prop is None or prop["type"] not in DATEISH:
            raise InvalidView("A calendar needs a date property")
    check_group(schema, view.get("type") or "table", view.get("group_by"))


def check_group(schema: Mapping[str, Any], view_type: str, group: Mapping[str, Any] | None) -> None:
    """M147: a view's (or a query's) group_by fits the schema and the view type (InvalidView)."""
    if not group:
        return
    if view_type == "calendar":
        raise InvalidView("A calendar has no groups")
    prop = props_by_id(schema).get(group.get("prop_id") or "")
    allowed = BOARD_GROUPS if view_type == "board" else GROUPS
    if prop is None or prop["type"] not in allowed:
        raise InvalidView(
            "Group a board by a select, a person or a checkbox"
            if view_type == "board"
            else "Group by a select, a multi-select, a person, a checkbox or a date"
        )
    if group.get("date_unit") is not None and prop["type"] not in DATEISH:
        raise InvalidView("Only a date groups by day, week or month")


def fits_group(view_type: str, prop: Mapping[str, Any] | None) -> bool:
    """Whether a view of this type may still group by the property (after a schema change)."""
    allowed = BOARD_GROUPS if view_type == "board" else GROUPS
    return prop is not None and prop["type"] in allowed


# --- search in the view (M221, WIKI.md §34.3-2) ---------------------------------------------------


def fold(text: str) -> str:
    """Text as the search in a view compares it: NFKC (full-width letters and digits, half-width
    kana) and case folded."""
    return unicodedata.normalize("NFKC", text).casefold()


def search_words(q: str | None) -> list[str]:
    """The words of a search in the view (each must be found); none: no search."""
    return fold(q or "").split()


def in_range(prop: Mapping[str, Any], first: date, last: date) -> Predicate:
    def test(row: Row) -> bool:
        found = date_span(cell_value(prop, row))
        return found is not None and found[0] <= last and found[1] >= first

    return test


# --- groups (M147, WIKI.md §22.4) ----------------------------------------------------------------

# What a board's columns can be (a card moves by setting the value), and what any other view's
# groups can be.
BOARD_GROUPS = frozenset(("select", "person", "checkbox"))
GROUPS = frozenset(
    (
        "select",
        "multi_select",
        "person",
        "checkbox",
        "date",
        "created_time",
        "updated_time",
        "created_by",
        "updated_by",
    )
)
# The group of rows with no value (「なし」).
NONE_GROUP = ""


def _date_bucket(text: str, unit: str, zone: Any) -> str:
    """The group of a date or time: its day (a time on `zone`'s day), the Monday of its week, or
    its month."""
    if len(text) > 10 and zone is not None:
        day = datetime.fromisoformat(text).astimezone(zone).date()
    else:
        day = day_of(text)
    if unit == "month":
        return day.isoformat()[:7]
    if unit == "week":
        return date.fromordinal(day.toordinal() - day.weekday()).isoformat()
    return day.isoformat()


def group_keys(
    prop: Mapping[str, Any], row: Row, *, unit: str | None = None, zone: Any = None
) -> list[str]:
    """The groups a row is in: one, or (multi-select, people) one per value; "" when empty."""
    kind = prop["type"]
    value = cell_value(prop, row)
    if kind == "checkbox":
        return ["true" if value else "false"]
    if value in (None, "", []):
        return [NONE_GROUP]
    if kind == "select":
        known = {o["id"] for o in prop.get("options", [])}
        return [value] if value in known else [NONE_GROUP]
    if kind == "multi_select":
        known = {o["id"] for o in prop.get("options", [])}
        return [v for v in dict.fromkeys(value) if v in known] or [NONE_GROUP]
    if kind in PEOPLE:
        return list(dict.fromkeys(str(v) for v in value)) or [NONE_GROUP]
    if kind in DATEISH and isinstance(value, dict) and isinstance(value.get("start"), str):
        return [_date_bucket(value["start"], unit or "day", zone)]
    return [NONE_GROUP]


def group_order(prop: Mapping[str, Any], present: Iterable[str], ctx: Ctx) -> list[str]:
    """Every group in order: a select's options in their order (each, rows or not), unchecked
    before checked, people by name, dates ascending; the empty group last."""
    kind = prop["type"]
    found = set(present)
    if kind == "checkbox":
        return ["false", "true"]
    if kind in ("select", "multi_select"):
        keys = [o["id"] for o in prop.get("options", [])]
    elif kind in PEOPLE:
        keys = sorted(
            (k for k in found if k != NONE_GROUP),
            key=lambda k: (name_key(ctx.names.get(k, "")), k),
        )
    else:
        keys = sorted(k for k in found if k != NONE_GROUP)
    return [*keys, NONE_GROUP]


@dataclass
class Grouped:
    """Rows in groups: `entries` (group key, row) group after group, `counts` per group key, in
    `order` (every group, hidden ones too)."""

    order: list[str]
    counts: dict[str, int]
    entries: list[tuple[str, Row]]


def group_rows(
    rows: Sequence[Row],
    prop: Mapping[str, Any],
    group: Mapping[str, Any],
    ctx: Ctx,
    *,
    zone: Any = None,
) -> Grouped:
    """`rows` (sorted) in the groups of `group` (a GroupBy): a hidden group's rows are counted,
    not listed; `hide_empty` leaves out the groups without rows."""
    unit = group.get("date_unit")
    members: dict[str, list[Row]] = {}
    for row in rows:
        for found in group_keys(prop, row, unit=unit, zone=zone):
            members.setdefault(found, []).append(row)
    order = group_order(prop, members, ctx)
    if group.get("hide_empty"):
        order = [k for k in order if members.get(k)]
    hidden = set(group.get("hidden") or ())
    entries = [(k, r) for k in order if k not in hidden for r in members.get(k, ())]
    return Grouped(order=order, counts={k: len(members.get(k, ())) for k in order}, entries=entries)


def in_group_order(
    rows: Sequence[Row],
    prop: Mapping[str, Any],
    group: Mapping[str, Any],
    ctx: Ctx,
    *,
    zone: Any = None,
) -> list[Row]:
    """For a client that does not ask for groups (before M147): each row once, by its first
    shown group, without the rows whose groups are all hidden."""
    grouped = group_rows(rows, prop, group, ctx, zone=zone)
    seen: set[UUID] = set()
    out: list[Row] = []
    for _, row in grouped.entries:
        if row.id not in seen:
            seen.add(row.id)
            out.append(row)
    return out


# --- sorting -------------------------------------------------------------------------------------


def _sort_key(prop: Mapping[str, Any], ctx: Ctx) -> Callable[[Any], Any]:
    kind = prop["type"]
    if kind in TEXTUAL:
        return lambda v: name_key(v)
    if kind == "number":
        return float
    if kind == "checkbox":
        return bool
    if kind in ("select", "multi_select"):
        order = {o["id"]: i for i, o in enumerate(prop.get("options", []))}
        if kind == "select":
            return lambda v: order.get(v, len(order))
        return lambda v: tuple(sorted(order.get(x, len(order)) for x in v))
    if kind in DATEISH:

        def moment(v: Any) -> tuple[str, int, float]:
            start = str(v["start"])
            # By day; on a day, a date before the times, the times by their instant.
            if len(start) == 10:
                return (start, 0, 0.0)
            return (start[:10], 1, datetime.fromisoformat(start).timestamp())

        return moment
    if kind in PEOPLE:
        return lambda v: tuple(name_key(ctx.names.get(x, "")) for x in v)
    raise InvalidView("This property cannot be sorted")


def sort_rows(
    rows: list[Row], schema: Mapping[str, Any], keys: Sequence[Mapping[str, Any]], ctx: Ctx
) -> list[Row]:
    """`rows` (already in the database's own order) by the keys; empty cells last in either
    direction (as Notion)."""
    props = props_by_id(schema)
    out = rows
    for key in reversed(list(keys)):
        prop = props.get(key["prop_id"])
        if prop is None:
            continue
        make = _sort_key(prop, ctx)
        values = [
            (cell_value(prop, r) if prop["type"] != "checkbox" else bool(cell_value(prop, r)))
            for r in out
        ]
        if prop["type"] == "checkbox":
            filled = list(zip(out, values, strict=True))
            empty: list[tuple[Row, Any]] = []
        else:
            filled = [(r, v) for r, v in zip(out, values, strict=True) if v not in (None, "", [])]
            empty = [(r, v) for r, v in zip(out, values, strict=True) if v in (None, "", [])]
        filled.sort(key=lambda pair: make(pair[1]), reverse=key.get("direction") == "desc")
        out = [r for r, _ in filled] + [r for r, _ in empty]
    return out


# --- calculations (M221, WIKI.md §34.3-2) --------------------------------------------------------

CALCS = frozenset(get_args(CalcFn))
_ANY_CALCS = frozenset(
    (
        "count_all",
        "count_values",
        "count_empty",
        "count_not_empty",
        "count_unique",
        "percent_empty",
        "percent_not_empty",
    )
)
_NUMBER_CALCS = frozenset(("sum", "average", "median", "min", "max", "range"))
_DATE_CALCS = frozenset(("earliest", "latest", "date_range"))
_CHECKBOX_CALCS = frozenset(("count_all", "checked", "unchecked", "percent_checked"))
# The types with several values in a cell: count_values and count_unique count the values.
_LISTS = frozenset(("multi_select", "person", "created_by", "updated_by", "relation"))


def calcs_for(kind: str) -> frozenset[str]:
    """The calculations a property of this type takes."""
    if kind == "checkbox":
        return _CHECKBOX_CALCS
    if kind == "number":
        return _ANY_CALCS | _NUMBER_CALCS
    if kind in DATEISH:
        return _ANY_CALCS | _DATE_CALCS
    return _ANY_CALCS


def check_calcs(schema: Mapping[str, Any], calcs: Mapping[str, str] | None) -> None:
    """A view's calculations name its properties, each with one its type takes (InvalidView)."""
    props = props_by_id(schema)
    for prop_id, fn in (calcs or {}).items():
        prop = props.get(prop_id)
        if prop is None:
            raise InvalidView("Calculate on a property of the database")
        if fn not in calcs_for(prop["type"]):
            raise InvalidView(f"{fn} does not apply to a {prop['type']} property")


def live_calcs(schema: Mapping[str, Any], calcs: Mapping[str, str] | None) -> dict[str, str]:
    """The calculations that still fit the schema: a saved one on a property that is gone or of
    another type now is skipped (as a stale group)."""
    props = props_by_id(schema)
    return {
        prop_id: fn
        for prop_id, fn in (calcs or {}).items()
        if prop_id in props and fn in calcs_for(props[prop_id]["type"])
    }


def _items(prop: Mapping[str, Any], row: Row, ctx: Ctx) -> tuple[list[Any], bool]:
    """(a cell's values as hashable items, whether the cell is empty). A relation: the linked
    rows the asker can read; a cell that also links to rows they cannot read is not empty (its
    「アクセスできないページ」 shows), but those rows are never counted (WIKI.md §5.7)."""
    kind = prop["type"]
    if kind == "relation":
        links = list(ctx.relations.get(prop["id"], {}).get(row.id, ()))
        return links, not links and row.id not in ctx.hidden.get(prop["id"], set())
    value = cell_value(prop, row)
    if value in (None, "", []):
        return [], True
    if kind in _LISTS:
        return list(value), False
    if kind in DATEISH:
        return [(value.get("start"), value.get("end"))], False
    return [value], False


def _number(value: float) -> float:
    """A sum or an average without the noise in its last digits (0.1 + 0.2 → 0.3)."""
    return float(f"{value:.12g}")


def _moment(text: str) -> tuple[str, int, float]:
    """The order of a stored date or time, as the sort's: by day; on a day, a date before the
    times, the times by their instant."""
    if len(text) <= 10:
        return (text, 0, 0.0)
    return (text[:10], 1, datetime.fromisoformat(text).timestamp())


CellItems = dict[UUID, tuple[list[Any], bool]]


def aggregate(
    prop: Mapping[str, Any],
    fn: str,
    rows: Sequence[Row],
    ctx: Ctx,
    memo: CellItems | None = None,
) -> Any:
    """One calculation over the rows (WIKI.md §34.3-2, Aggregate in db_schemas): a count, a
    fraction 0 … 1, a number, a stored date or time, or days; None when there is nothing to
    compute. A checkbox's empty is unchecked. `memo` keeps each row's values of `prop` for the
    next calculation over some of the same rows (a group's)."""
    total = len(rows)
    if fn == "count_all":
        return total
    if prop["type"] == "checkbox":
        checked = sum(1 for r in rows if cell_value(prop, r))
        if fn == "checked":
            return checked
        if fn == "unchecked":
            return total - checked
        return checked / total if total else None  # percent_checked
    if memo is None:
        memo = {}
    cells = []
    for row in rows:
        found = memo.get(row.id)
        if found is None:
            found = memo[row.id] = _items(prop, row, ctx)
        cells.append(found)
    empty = sum(1 for _, is_empty in cells if is_empty)
    if fn == "count_empty":
        return empty
    if fn == "count_not_empty":
        return total - empty
    if fn == "percent_empty":
        return empty / total if total else None
    if fn == "percent_not_empty":
        return (total - empty) / total if total else None
    items = [item for found, _ in cells for item in found]
    if fn == "count_values":
        return len(items)
    if fn == "count_unique":
        return len(set(items))
    if fn in _NUMBER_CALCS:
        numbers = [float(v) for v in items]
        if not numbers:
            return None
        if fn == "sum":
            return _number(math.fsum(numbers))
        if fn == "average":
            return _number(math.fsum(numbers) / len(numbers))
        if fn == "median":
            return _number(statistics.median(numbers))
        if fn == "min":
            return min(numbers)
        if fn == "max":
            return max(numbers)
        return _number(max(numbers) - min(numbers))  # range
    # dates: the earliest start; the latest end (a range's) or start.
    starts = [str(start) for start, _ in items if start]
    if not starts:
        return None
    ends = [str(end or start) for start, end in items if start]
    if fn == "earliest":
        return min(starts, key=_moment)
    if fn == "latest":
        return max(ends, key=_moment)
    first = min(day_in(t, ctx.zone) for t in starts)
    last = max(day_in(t, ctx.zone) for t in ends)
    return (last - first).days  # date_range
