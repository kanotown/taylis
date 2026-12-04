"""Notion's database views as the Docs' views (M222, docs/WIKI.md §34.3-3, NOTION_SYNC.md §4.10).

Pure functions on the API's view objects (Notion-Version 2026-03-11: GET /v1/views?data_source_id=
lists them, GET /v1/views/{id} has `type`, `name`, `parent`, `filter`, `sorts`, `configuration`),
so the tests can call them without a database:

- `map_view`: one Notion view → a Taylis view (`ViewIn`'s form, as a PUT would store it) and the
  short codes of what it could not keep (the run's `dropped` report). Table, board, list, gallery,
  calendar and (M231) timeline stay what they are; a form, chart, map, dashboard (or a type this
  code does not know) is not made.
- the filter goes into M221's shape (the filter's own conditions, flat, and one level of groups;
  relative dates). One condition the Docs cannot hold drops the whole filter (half a filter
  would show other rows than Notion's) and the view's name says so;
- `merge`: the views a sync brings into what the database has: a view the sync wrote and nobody
  changed in Taylis since (its `source_hash` still matches) takes Notion's change; one changed in
  Taylis stays and is reported; one deleted in Taylis is not made again; the lab's own views are
  never touched. The first time, the views an earlier import made by default (an unnamed table
  and calendar nobody changed) give way to Notion's.

A view's id is the Notion view's (`n` + 20 hex digits of its SHA-1), the same on every run, so an
embed's `#view=` keeps pointing at it.
"""

import copy
import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, tzinfo
from typing import Any, Protocol

from pydantic import ValidationError

from app.modules.importer.notion_api import compact_id
from app.modules.wiki import dbschema as ds
from app.modules.wiki.db_schemas import MAX_CONDITIONS, MAX_FILTER_GROUPS, ViewIn

# The kinds of Notion views the Docs make as they are (M231: the timeline too; a table before).
KEPT = frozenset(("table", "board", "list", "gallery", "calendar", "timeline"))
# M231: Notion's timeline scales (`preference.zoom_level`) as the Docs' four; the ones the Docs do
# not have go to the nearest and are reported (view_option:zoom_<level>).
ZOOMS = {
    "hours": "day",
    "day": "day",
    "week": "week",
    "bi_week": "week",
    "month": "month",
    "quarter": "quarter",
    "year": "quarter",
    "5_years": "quarter",
}
EXACT_ZOOMS = frozenset(("day", "week", "month", "quarter"))
# Put after a view's name when its filter could not come along (WIKI.md §34.3-3).
FILTER_MARK = "（絞り込みを外した）"
MAX_NAME = 60


def view_id(notion_id: str) -> str:
    """The Taylis id of a Notion view: the same on every run (no table of ids is needed)."""
    return "n" + hashlib.sha1(compact_id(notion_id).encode()).hexdigest()[:20]


def made_type(view: Mapping[str, Any]) -> str | None:
    """The type the Docs make a Notion view as (None: not made)."""
    kind = str(view.get("type") or "")
    return kind if kind in KEPT else None


@dataclass
class Prop:
    """A Notion property of the database as the Docs hold it."""

    notion_id: str
    name: str
    notion_type: str
    prop: dict[str, Any]  # the Taylis property


class Resolver(Protocol):
    """What mapping a view asks of the run."""

    @property
    def schema(self) -> dict[str, Any]:
        """The database's schema (the views are checked against it)."""
        ...

    @property
    def zone(self) -> tzinfo:
        """The lab's zone (a time in a date filter is that day there)."""
        ...

    @property
    def database_id(self) -> str | None:
        """M231: the database's Taylis id (a timeline's arrows follow a relation to it)."""
        ...

    def prop(self, ref: str) -> Prop | None:
        """A property by its Notion id or name (the id first, as Notion reads them)."""
        ...

    def props(self) -> list[Prop]:
        """Every property of the database that came from Notion, in its order."""
        ...

    def timestamp(self, kind: str) -> Prop | None:
        """The property holding the rows' created_time / last_edited_time (None: none)."""
        ...

    def person(self, notion_user_id: str) -> str | None:
        """The Taylis user a Notion person is (by email), or None."""
        ...

    def row(self, notion_page_id: str) -> str | None:
        """The Taylis row a Notion page is, or None."""
        ...


@dataclass
class Mapped:
    doc: dict[str, Any] | None  # None: not made
    dropped: list[str] = field(default_factory=list)


class _Unmapped(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# --- the filter --------------------------------------------------------------------------------

_TEXT_OPS = {
    "equals": "equals",
    "does_not_equal": "not_equals",
    "contains": "contains",
    "does_not_contain": "not_contains",
    "starts_with": "starts_with",
}
_NUMBER_OPS = {
    "equals": "equals",
    "does_not_equal": "not_equals",
    "greater_than": "gt",
    "greater_than_or_equal_to": "gte",
    "less_than": "lt",
    "less_than_or_equal_to": "lte",
}
_LIST_OPS = {"contains": "contains", "does_not_contain": "not_contains"}
_EMPTY = frozenset(("is_empty", "is_not_empty"))
_DATE_OPS = frozenset(("equals", "before", "after", "on_or_before", "on_or_after"))
# Notion's spans of `{}` (WIKI.md §34.9.8): "within the past / next week" are the days from today
# back / on, as `past_days` / `next_days`; a month or a year counted in days (an approximation,
# reported); this week from Monday (§5.8).
_SPANS: dict[str, tuple[dict[str, Any], bool]] = {
    "past_week": ({"relative": "past_days", "n": 7}, False),
    "past_month": ({"relative": "past_days", "n": 30}, True),
    "past_year": ({"relative": "past_days", "n": 365}, True),
    "next_week": ({"relative": "next_days", "n": 7}, False),
    "next_month": ({"relative": "next_days", "n": 30}, True),
    "next_year": ({"relative": "next_days", "n": 365}, True),
    "this_week": ({"relative": "this_week"}, False),
}
# Notion's relative values of a day: today, tomorrow and yesterday are the Docs' own; a week or a
# month ago / from now is one day, which the Docs hold only where the operator reads the edge of
# a span of days that ends (or starts) there: on or after a week ago = on or after the first day
# of the past 7 days. Elsewhere (equals, after a week ago …) the filter cannot come along.
_DAY_WORDS = frozenset(("today", "tomorrow", "yesterday"))
_EDGE_WORDS: dict[str, tuple[str, int, frozenset[str], bool]] = {
    "one_week_ago": ("past_days", 7, frozenset(("on_or_after", "before")), False),
    "one_month_ago": ("past_days", 30, frozenset(("on_or_after", "before")), True),
    "one_week_from_now": ("next_days", 7, frozenset(("on_or_before", "after")), False),
    "one_month_from_now": ("next_days", 30, frozenset(("on_or_before", "after")), True),
}
# The Notion filter types each kind of Taylis property answers to.
_TEXT_TYPES = frozenset(("title", "rich_text", "url", "email", "phone_number", "string"))
_DATE_TYPES = frozenset(("date", "created_time", "last_edited_time"))
_PEOPLE_TYPES = frozenset(("people", "created_by", "last_edited_by"))


def _one(value: Any) -> Any:
    """A select's value: a name, or (2026 API) a list of one."""
    if isinstance(value, list):
        if len(value) != 1:
            raise _Unmapped("value")
        return value[0]
    return value


def _option(prop: Mapping[str, Any], value: Any) -> str:
    name = _one(value)
    if not isinstance(name, str):
        raise _Unmapped("value")
    for option in prop.get("options") or []:
        if option.get("name") == name.strip()[:100]:
            return str(option["id"])
    raise _Unmapped("option")


def _day(value: Any, zone: tzinfo) -> str:
    if not isinstance(value, str) or len(value) < 10:
        raise _Unmapped("value")
    try:
        if "T" in value:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if moment.tzinfo is not None:
                moment = moment.astimezone(zone)
            return moment.date().isoformat()
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError as exc:
        raise _Unmapped("value") from exc


class _Filter:
    def __init__(self, resolver: Resolver) -> None:
        self.resolver = resolver
        self.approx: list[str] = []

    def group(self, raw: Mapping[str, Any]) -> dict[str, Any] | None:
        if not raw:
            return None
        conditions: list[dict[str, Any]] = []
        groups: list[dict[str, Any]] = []
        combinator, items = self._compound(raw)
        if combinator is None:
            conditions.append(self.condition(raw))
            combinator = "and"
        for item in items:
            inner, sub = self._compound(item)
            if inner is None:
                conditions.append(self.condition(item))
                continue
            found = []
            for each in sub:
                if self._compound(each)[0] is not None:
                    raise _Unmapped("nested")  # Notion's third level: the Docs hold two
                found.append(self.condition(each))
            if found:
                groups.append({"combinator": inner, "conditions": found})
        total = len(conditions) + sum(len(g["conditions"]) for g in groups)
        if total > MAX_CONDITIONS or len(groups) > MAX_FILTER_GROUPS:
            raise _Unmapped("too_many")
        if total == 0:
            return None
        return {"combinator": combinator, "conditions": conditions, "groups": groups}

    @staticmethod
    def _compound(raw: Any) -> tuple[str | None, list[Any]]:
        if not isinstance(raw, Mapping):
            raise _Unmapped("shape")
        for key in ("and", "or"):
            if key in raw:
                items = raw[key]
                if not isinstance(items, list) or len(raw) != 1:
                    raise _Unmapped("shape")
                return key, items
        return None, []

    def condition(self, item: Mapping[str, Any]) -> dict[str, Any]:
        if "timestamp" in item:
            kind = str(item.get("timestamp"))
            found = self.resolver.timestamp(kind)
            if found is None:
                raise _Unmapped("timestamp")
            ntype, cond = "date", item.get(kind)
        else:
            found = self.resolver.prop(str(item.get("property", "")))
            if found is None:
                raise _Unmapped("property")
            keys = [k for k in item if k != "property"]
            if len(keys) != 1:
                raise _Unmapped("shape")
            ntype, cond = keys[0], item[keys[0]]
        if ntype in ("formula", "rollup"):
            # A formula's (a rollup's) condition is under its result's type.
            if not isinstance(cond, Mapping) or len(cond) != 1:
                raise _Unmapped("shape")
            inner = next(iter(cond))
            if inner not in ("string", "number", "checkbox", "date"):
                raise _Unmapped(f"{ntype}:{inner}"[:40])
            ntype, cond = inner, cond[inner]
        if not isinstance(cond, Mapping) or len(cond) != 1:
            raise _Unmapped("shape")
        op, value = next(iter(cond.items()))
        return {"prop_id": found.prop["id"], **self._typed(found.prop, ntype, str(op), value)}

    def _typed(self, prop: Mapping[str, Any], ntype: str, op: str, value: Any) -> dict[str, Any]:
        kind = prop["type"]
        if op in _EMPTY and ntype not in ("checkbox",):
            if kind == "checkbox":
                raise _Unmapped(f"op:{op}")
            return {"op": op, "value": None}
        if kind in ds.TEXTUAL and ntype in _TEXT_TYPES:
            if op not in _TEXT_OPS or not isinstance(value, str):
                raise _Unmapped(f"op:{op}")
            return {"op": _TEXT_OPS[op], "value": value}
        if kind == "number" and ntype == "number":
            if op not in _NUMBER_OPS or isinstance(value, bool):
                raise _Unmapped(f"op:{op}")
            if not isinstance(value, int | float):
                raise _Unmapped("value")
            return {"op": _NUMBER_OPS[op], "value": value}
        if kind == "checkbox" and ntype == "checkbox":
            if op not in ("equals", "does_not_equal") or not isinstance(value, bool):
                raise _Unmapped(f"op:{op}")
            return {"op": "equals", "value": value if op == "equals" else not value}
        if kind == "select" and ntype in ("select", "status"):
            if op not in ("equals", "does_not_equal"):
                raise _Unmapped(f"op:{op}")  # a status' group_equals …
            chosen = _option(prop, value)
            return {"op": "equals" if op == "equals" else "not_equals", "value": chosen}
        if kind == "multi_select" and ntype == "multi_select":
            if op not in _LIST_OPS:
                raise _Unmapped(f"op:{op}")
            return {"op": _LIST_OPS[op], "value": _option(prop, value)}
        if kind in ds.PEOPLE and ntype in _PEOPLE_TYPES:
            if op not in _LIST_OPS or not isinstance(value, str):
                raise _Unmapped(f"op:{op}")
            who = "me" if value == "me" else self.resolver.person(value)
            if who is None:
                raise _Unmapped("person")
            return {"op": _LIST_OPS[op], "value": who}
        if kind == "relation" and ntype == "relation":
            if op not in _LIST_OPS or not isinstance(value, str):
                raise _Unmapped(f"op:{op}")
            row = self.resolver.row(compact_id(value))
            if row is None:
                raise _Unmapped("row")
            return {"op": _LIST_OPS[op], "value": row}
        if kind in ds.DATEISH and ntype in _DATE_TYPES:
            return self._date(op, value)
        raise _Unmapped(f"type:{ntype}"[:40])

    def _date(self, op: str, value: Any) -> dict[str, Any]:
        if op in _SPANS:
            span, approx = _SPANS[op]
            if approx:
                self.approx.append(op)
            return {"op": "equals", "value": dict(span)}
        if op not in _DATE_OPS:
            raise _Unmapped(f"op:{op}")
        if value in _DAY_WORDS:
            return {"op": op, "value": {"relative": value}}
        if isinstance(value, str) and value in _EDGE_WORDS:
            kind, n, ops, approx = _EDGE_WORDS[value]
            if op not in ops:
                raise _Unmapped(f"relative:{op}:{value}"[:40])
            if approx:
                self.approx.append(value)
            return {"op": op, "value": {"relative": kind, "n": n}}
        return {"op": op, "value": _day(value, self.resolver.zone)}


# --- sorts, columns, groups --------------------------------------------------------------------


def _sorts(raw: Any, resolver: Resolver, dropped: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, Mapping):
            continue
        if "timestamp" in item:
            found = resolver.timestamp(str(item.get("timestamp")))
        else:
            found = resolver.prop(str(item.get("property", "")))
        if found is None:
            dropped.append("view_sort:property")
            continue
        if found.prop["type"] == "relation":
            dropped.append("view_sort:relation")
            continue
        if any(s["prop_id"] == found.prop["id"] for s in out):
            continue
        if len(out) >= 5:
            dropped.append("view_sort:too_many")
            break
        direction = "desc" if item.get("direction") == "descending" else "asc"
        out.append({"prop_id": found.prop["id"], "direction": direction})
    return out


def _columns(config: Mapping[str, Any], resolver: Resolver) -> list[dict[str, Any]]:
    listed = config.get("properties")
    if not isinstance(listed, list) or not listed:
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in listed:
        if not isinstance(item, Mapping):
            continue
        found = resolver.prop(str(item.get("property_id", "")))
        if found is None or found.prop["id"] in seen:
            continue
        seen.add(found.prop["id"])
        width = item.get("width")
        shown_width = (
            max(60, min(1000, width))
            if isinstance(width, int) and not isinstance(width, bool) and width > 0
            else None
        )
        out.append(
            {
                "prop_id": found.prop["id"],
                "width": shown_width,
                "hidden": item.get("visible") is False and found.prop["type"] != "title",
            }
        )
    # What the view does not list Notion does not show (a property added later in Notion).
    for found in resolver.props():
        if found.prop["id"] not in seen and found.prop["type"] != "title":
            seen.add(found.prop["id"])
            out.append({"prop_id": found.prop["id"], "width": None, "hidden": True})
    return out


def _group(
    raw: Any, resolver: Resolver, view_type: str, dropped: list[str]
) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    found = resolver.prop(str(raw.get("property_id", "")))
    if found is None:
        dropped.append("view_group:property")
        return None
    unit = raw.get("group_by")
    date_unit: str | None = None
    if found.prop["type"] in ds.DATEISH:
        if unit in ("week", "month"):
            date_unit = str(unit)
        elif unit not in (None, "day"):
            dropped.append(f"view_group:{str(unit)[:20]}")
            return None
    status_group = False
    if unit == "group" and found.prop["type"] not in ds.DATEISH:
        # 「未着手 / 進行中 / 完了」: a status (M229, synced with its groups) groups by them.
        if not ds.is_status(found.prop):
            dropped.append("view_group:status_group")
            return None
        status_group = True
    group = {
        "prop_id": found.prop["id"],
        "date_unit": date_unit,
        "hidden": [],
        "hide_empty": raw.get("hide_empty_groups") is True,
        "status_group": status_group,
    }
    try:
        ds.check_group(resolver.schema, view_type, group)
    except ds.InvalidView:
        dropped.append(f"view_group:{found.prop['type']}")
        return None
    return group


# --- one view ----------------------------------------------------------------------------------


def _name(raw: Any, marked: bool) -> str:
    name = " ".join(str(raw or "").split())
    if marked:
        return name[: MAX_NAME - len(FILTER_MARK)] + FILTER_MARK
    return name[:MAX_NAME]


def map_view(view: Mapping[str, Any], resolver: Resolver) -> Mapped:
    """One Notion view as a Taylis view (`doc` in the stored form, without its id's place:
    `ds.view_doc(view_id(...), doc)`), or None for a kind the Docs do not make."""
    dropped: list[str] = []
    notion_type = str(view.get("type") or "?")[:20]
    kind = made_type(view)
    if kind is None:
        return Mapped(None, [f"view:{notion_type}"])
    config = view.get("configuration")
    config = config if isinstance(config, Mapping) else {}
    doc: dict[str, Any] = {
        "type": kind,
        "columns": _columns(config, resolver),
        "sort": _sorts(view.get("sorts"), resolver, dropped),
        "filter": None,
        "date_prop_id": None,
        "group_by": None,
        "cover": "body",
        "card_size": "medium",
        "calcs": {},
    }
    if kind == "calendar":
        found = resolver.prop(str(config.get("date_property_id", "")))
        if found is not None and found.prop["type"] in ds.DATEISH:
            doc["date_prop_id"] = found.prop["id"]
        else:
            doc["type"] = kind = "table"
            dropped.append("view:calendar_without_date")
    if kind == "timeline":
        kind = _timeline(doc, config, resolver, dropped)
    if kind != "calendar":
        doc["group_by"] = _group(config.get("group_by"), resolver, kind, dropped)
    if config.get("sub_group_by"):
        dropped.append("view_option:sub_group_by")
    if kind == "gallery":
        cover = config.get("cover", {"type": "page_content"})
        cover_type = cover.get("type") if isinstance(cover, Mapping) else None
        if cover_type == "page_cover":
            doc["cover"] = "page_cover"
        elif cover_type == "page_content":
            doc["cover"] = "body"
        else:
            doc["cover"] = "none"
            if cover_type is not None:
                dropped.append(f"view_option:cover_{str(cover_type)[:20]}")
        size = config.get("cover_size")
        doc["card_size"] = size if size in ("small", "medium", "large") else "medium"
    marked = False
    raw_filter = view.get("filter")
    if raw_filter:
        reader = _Filter(resolver)
        try:
            doc["filter"] = reader.group(raw_filter)
        except _Unmapped as exc:
            marked = True
            dropped.append(f"view_filter:{exc.reason}")
        else:
            dropped.extend(f"view_approx:{word}" for word in reader.approx)
    doc["name"] = _name(view.get("name"), marked)
    return Mapped(_settled(doc, resolver, dropped), dropped)


def _timeline(
    doc: dict[str, Any], config: Mapping[str, Any], resolver: Resolver, dropped: list[str]
) -> str:
    """M231 (WIKI.md §34.3-12): a timeline's dates, scale and arrows (the bars' properties are its
    `properties`, as any view's columns). Without a start date it is a table (as a calendar)."""
    found = resolver.prop(str(config.get("date_property_id", "")))
    if found is None or found.prop["type"] not in ds.DATEISH:
        doc["type"] = "table"
        dropped.append("view:timeline_without_date")
        return "table"
    doc["date_prop_id"] = found.prop["id"]
    doc["end_prop_id"] = None
    end_ref = config.get("end_date_property_id")
    if end_ref:
        end = resolver.prop(str(end_ref))
        if (
            end is not None
            and end.prop["type"] in ds.DATEISH
            and end.prop["id"] != found.prop["id"]
        ):
            doc["end_prop_id"] = end.prop["id"]
        else:
            dropped.append("view_option:end_date")
    preference = config.get("preference")
    level = preference.get("zoom_level") if isinstance(preference, Mapping) else None
    doc["zoom"] = ZOOMS.get(str(level), "month") if level else "month"
    if level and level not in EXACT_ZOOMS:
        dropped.append(f"view_option:zoom_{str(level)[:20]}")
    doc["arrows_by"] = None
    arrows = config.get("arrows_by")
    arrows_ref = arrows.get("property_id") if isinstance(arrows, Mapping) else None
    if arrows_ref:
        relation = resolver.prop(str(arrows_ref))
        if relation is not None and ds.arrows_fit(relation.prop, resolver.database_id):
            doc["arrows_by"] = relation.prop["id"]
        else:
            dropped.append("view_option:arrows")
    if config.get("show_table") is True:
        dropped.append("view_option:show_table")
    if config.get("color_by") is True:
        dropped.append("view_option:color_by")
    return "timeline"


def _settled(doc: dict[str, Any], resolver: Resolver, dropped: list[str]) -> dict[str, Any] | None:
    """The view as a PUT would store it; what still does not fit the schema goes (filter,
    groups, sort, in that order), or the view (None)."""
    for strip in (None, "filter", "group_by", "sort"):
        if strip == "filter" and doc["filter"]:
            doc["filter"] = None
            doc["name"] = _name(doc["name"], True)
            dropped.append("view_filter:schema")
        elif strip == "group_by" and doc["group_by"]:
            doc["group_by"] = None
            dropped.append("view_group:schema")
        elif strip == "sort" and doc["sort"]:
            doc["sort"] = []
            dropped.append("view_sort:schema")
        elif strip is not None:
            continue
        try:
            shaped = ViewIn.model_validate(doc).model_dump(mode="json")
            ds.check_view(resolver.schema, shaped, database_id=resolver.database_id)
        except (ValidationError, ds.InvalidView):
            continue
        return shaped
    dropped.append("view:invalid")
    return None


# --- into what the database has ----------------------------------------------------------------


def is_default(view: Mapping[str, Any]) -> bool:
    """A view an import made by default (WIKI.md §6.2: an unnamed table of the columns and a
    calendar of the first date) that nobody changed since."""
    if ds.host_of(view) is not None or view.get("source_hash") or view.get("name"):
        return False
    kind = view.get("type") or "table"
    if kind not in ("table", "calendar"):
        return False
    group = view.get("filter") or {}
    if group.get("conditions") or group.get("groups"):
        return False
    if view.get("sort") or view.get("group_by") or view.get("calcs"):
        return False
    if (view.get("cover") or "body") != "body" or (view.get("card_size") or "medium") != "medium":
        return False
    columns = view.get("columns") or []
    if kind == "calendar":
        return not columns
    return all(c.get("width") is None for c in columns)


@dataclass
class Merged:
    views: list[dict[str, Any]]
    changed: bool = False
    # Taylis ids of views changed in Taylis while Notion changed them too (left as they are).
    edited: list[str] = field(default_factory=list)
    # Views not made: more than the database (or its pages) may hold.
    too_many: int = 0


def merge(
    current: Sequence[Mapping[str, Any]],
    incoming: Sequence[Mapping[str, Any]],
    *,
    deleted: set[str],
    force: bool = False,
    now: str,
) -> Merged:
    """`incoming` (stored form with their ids; page-only ones with `host_page_id`) into
    `current`. `deleted`: ids the sync made before that Taylis no longer has. `force` (N14):
    Notion's wins over Taylis' changes and deletions."""
    views = [copy.deepcopy(dict(v)) for v in current]
    out = Merged(views)
    by_id = {v["id"]: i for i, v in enumerate(views)}
    first_time = not any(v.get("source_hash") for v in views)
    added_own: list[dict[str, Any]] = []
    for raw in incoming:
        doc = ds.view_doc(str(raw["id"]), raw)
        digest = ds.view_hash(doc)
        doc["source_hash"] = digest
        if ds.host_of(doc) is not None:
            doc["saved_at"] = now
        index = by_id.get(doc["id"])
        if index is None:
            if doc["id"] in deleted and not force:
                continue
            if ds.host_of(doc) is None:
                added_own.append(doc)
            else:
                views.append(doc)
                by_id[doc["id"]] = len(views) - 1
                out.changed = True
            continue
        existing = views[index]
        untouched = existing.get("source_hash") == ds.view_hash(existing)
        if not untouched and not force:
            if existing.get("source_hash") != digest:
                out.edited.append(doc["id"])
            continue
        if ds.public_view(existing) != ds.public_view(doc) or existing.get("source_hash") != digest:
            if ds.host_of(doc) is not None and ds.public_view(existing) == ds.public_view(doc):
                doc["saved_at"] = existing.get("saved_at", now)
            views[index] = doc
            out.changed = True
    if added_own:
        if first_time:
            kept = [v for v in views if not is_default(v)]
            if len(kept) != len(views):
                views[:] = kept
                out.changed = True
            own = [v for v in views if ds.host_of(v) is None]
            hosts = [v for v in views if ds.host_of(v) is not None]
            room = ds.MAX_VIEWS - len(own)
            views[:] = added_own[: max(room, 0)] + own + hosts
        else:
            room = ds.MAX_VIEWS - sum(1 for v in views if ds.host_of(v) is None)
            views.extend(added_own[: max(room, 0)])
        out.too_many += max(len(added_own) - max(room, 0), 0)
        out.changed = out.changed or room > 0
    placed = [i for i, v in enumerate(views) if ds.host_of(v) is not None]
    if len(placed) > ds.MAX_HOST_VIEWS:
        # The newest page-only views of the sync beyond the limit are left out.
        extra = {i for i in placed[ds.MAX_HOST_VIEWS :] if views[i].get("source_hash")}
        out.too_many += len(extra)
        views[:] = [v for i, v in enumerate(views) if i not in extra]
    if not any(ds.host_of(v) is None for v in views):
        # A database keeps at least one view of its own (never left without).
        return Merged([copy.deepcopy(dict(v)) for v in current], False, out.edited, out.too_many)
    return out
