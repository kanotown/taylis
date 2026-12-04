"""M222 (docs/WIKI.md §34.3-3, NOTION_SYNC.md §4.10): Notion's views as the Docs' views, the pure
part (importer/notion_views.py): each kind of view, the filter into M221's shape (groups, relative
dates; one condition the Docs cannot hold drops the whole filter and marks the name), sorts,
columns, groups, and the merge into what a database has (Notion's change, Taylis' change, a view
deleted in Taylis, the import's default views, the limits)."""

from typing import Any
from zoneinfo import ZoneInfo

from app.modules.importer import notion_views as nv
from app.modules.wiki import dbschema as ds

TOKYO = ZoneInfo("Asia/Tokyo")
ROW = "0f0e0d0c0b0a09080706050403020100"
ROW_ID = "11111111-2222-4333-8444-555555555555"
TARO_NOTION = "aaaaaaaa-0000-4000-8000-000000000001"
TARO = "99999999-0000-4000-8000-000000000009"


def _schema() -> dict[str, Any]:
    return {
        "properties": [
            {"id": "title", "name": "Name", "type": "title"},
            {
                "id": "stage",
                "name": "Stage",
                "type": "select",
                "options": [
                    {"id": "o1", "name": "draft", "color": "yellow"},
                    {"id": "o2", "name": "done", "color": "green"},
                ],
            },
            {
                "id": "tags",
                "name": "Tags",
                "type": "multi_select",
                "options": [{"id": "t1", "name": "ml", "color": "blue"}],
            },
            {"id": "when", "name": "When", "type": "date"},
            {"id": "made", "name": "Created", "type": "date"},
            {"id": "score", "name": "Score", "type": "number", "number_format": "number"},
            {"id": "done", "name": "Done", "type": "checkbox"},
            {"id": "note", "name": "Note", "type": "text"},
            {"id": "owner", "name": "Owner", "type": "person"},
            {
                "id": "rel",
                "name": "Authors",
                "type": "relation",
                "relation": {"database_id": ROW_ID, "pair_id": None, "primary": True},
            },
            {"id": "calc", "name": "Calc", "type": "number", "number_format": "number"},
        ]
    }


# (Notion id, Notion type) of each Taylis property above, by its Taylis id.
_NOTION = {
    "title": ("title", "title"),
    "stage": ("%3AStg", "status"),
    "tags": ("tagz", "multi_select"),
    "when": ("whn", "date"),
    "made": ("crt", "created_time"),
    "score": ("scr", "number"),
    "done": ("dn", "checkbox"),
    "note": ("nte", "rich_text"),
    "owner": ("own", "people"),
    "rel": ("aut", "relation"),
    "calc": ("frm", "formula"),
}


class Resolver:
    def __init__(self) -> None:
        self.schema = _schema()
        self.zone = TOKYO
        # M231: "Authors" (`rel`) points at ROW_ID: here, the database itself (a timeline's arrows).
        self.database_id: str | None = ROW_ID
        self.all = [
            nv.Prop(_NOTION[p["id"]][0], p["name"], _NOTION[p["id"]][1], p)
            for p in self.schema["properties"]
        ]

    def prop(self, ref: str) -> nv.Prop | None:
        found = next((p for p in self.all if p.notion_id == ref), None)
        return found or next((p for p in self.all if p.name == ref), None)

    def props(self) -> list[nv.Prop]:
        return [p for p in self.all if p.notion_type != "title"]

    def timestamp(self, kind: str) -> nv.Prop | None:
        return next((p for p in self.all if p.notion_type == kind), None)

    def person(self, notion_user_id: str) -> str | None:
        return TARO if notion_user_id == TARO_NOTION else None

    def row(self, notion_page_id: str) -> str | None:
        return ROW_ID if notion_page_id == ROW else None


def _view(kind: str = "table", **extra: Any) -> dict[str, Any]:
    view: dict[str, Any] = {
        "object": "view",
        "id": "5c6a2f3e-1111-4222-8333-444455556666",
        "parent": {"type": "database_id", "database_id": "d" * 32},
        "name": "All",
        "type": kind,
        "filter": None,
        "sorts": None,
        "configuration": {"type": kind},
    }
    view.update(extra)
    return view


def _map(**extra: Any) -> nv.Mapped:
    return nv.map_view(_view(**extra), Resolver())


def _filter(raw: dict[str, Any]) -> tuple[dict[str, Any] | None, str, list[str]]:
    mapped = _map(filter=raw)
    assert mapped.doc is not None
    return mapped.doc["filter"], mapped.doc["name"], mapped.dropped


def _cond(raw: dict[str, Any]) -> dict[str, Any]:
    found, _, dropped = _filter(raw)
    assert found is not None, dropped
    assert found["groups"] == [] and len(found["conditions"]) == 1
    return dict(found["conditions"][0])


# --- ids and kinds -------------------------------------------------------------------------------


def test_the_view_id_is_the_notion_ids_and_fits_the_docs() -> None:
    first = nv.view_id("5c6a2f3e-1111-4222-8333-444455556666")
    assert first == nv.view_id("5c6a2f3e111142228333444455556666")
    assert first.startswith("n") and len(first) == 21 and first.isalnum()
    assert first != nv.view_id("5c6a2f3e-1111-4222-8333-444455556667")


def test_each_kind_of_view() -> None:
    table = _map(
        configuration={
            "type": "table",
            "properties": [
                {"property_id": "title", "visible": True, "width": 280},
                {"property_id": "%3AStg", "visible": True, "width": 20},
                {"property_id": "Note", "visible": False},
                {"property_id": "ghost", "visible": True},
            ],
        }
    )
    assert table.doc is not None and table.dropped == []
    columns = {c["prop_id"]: c for c in table.doc["columns"]}
    assert table.doc["columns"][:3] == [
        {"prop_id": "title", "width": 280, "hidden": False},
        {"prop_id": "stage", "width": 60, "hidden": False},  # Notion's 20 px: the Docs' least
        {"prop_id": "note", "width": None, "hidden": True},
    ]
    assert columns["score"]["hidden"] is True  # not listed: not shown, as in Notion
    assert table.doc["type"] == "table" and table.doc["name"] == "All"

    board = _map(
        kind="board",
        configuration={
            "type": "board",
            "group_by": {
                "type": "status",
                "property_id": "%3AStg",
                "group_by": "option",
                "sort": {"type": "manual"},
                "hide_empty_groups": True,
            },
            "sub_group_by": {"type": "select", "property_id": "tagz"},
        },
    )
    assert board.doc is not None
    assert board.doc["group_by"] == {
        "prop_id": "stage",
        "date_unit": None,
        "hidden": [],
        "hide_empty": True,
        "status_group": False,  # M229: group_by carries the status-group switch
    }
    assert board.dropped == ["view_option:sub_group_by"]
    by_status_group = _map(
        kind="board",
        configuration={"type": "board", "group_by": {"property_id": "stg", "group_by": "group"}},
    )
    assert by_status_group.doc is not None and by_status_group.doc["group_by"] is None
    assert by_status_group.dropped == ["view_group:property"]
    status_group = _map(
        kind="board",
        configuration={
            "type": "board",
            "group_by": {"property_id": "%3AStg", "group_by": "group"},
        },
    )
    assert status_group.dropped == ["view_group:status_group"]
    # A status synced with its groups (M229) groups by them.
    as_status = Resolver()
    for prop in as_status.schema["properties"]:
        if prop["id"] == "stage":
            prop["status"] = True
            prop["options"][0]["group"] = "todo"
            prop["options"][1]["group"] = "done"
    by_group = nv.map_view(
        _view(
            kind="board",
            configuration={
                "type": "board",
                "group_by": {"property_id": "%3AStg", "group_by": "group"},
            },
        ),
        as_status,
    )
    assert by_group.doc is not None and by_group.doc["group_by"]["status_group"] is True
    assert by_group.dropped == []
    weekly = _map(
        kind="list",
        configuration={"type": "list", "group_by": {"property_id": "whn", "group_by": "week"}},
    )
    assert weekly.doc is not None and weekly.doc["group_by"]["date_unit"] == "week"
    yearly = _map(configuration={"group_by": {"property_id": "whn", "group_by": "year"}})
    assert yearly.dropped == ["view_group:year"]
    board_by_tags = _map(
        kind="board", configuration={"group_by": {"property_id": "tagz"}}
    )  # a board's columns are written by moving a card: not a multi-select
    assert board_by_tags.dropped == ["view_group:multi_select"]

    calendar = _map(kind="calendar", configuration={"date_property_id": "whn"})
    assert calendar.doc is not None
    assert (calendar.doc["type"], calendar.doc["date_prop_id"]) == ("calendar", "when")
    no_date = _map(kind="calendar", configuration={"date_property_id": "%3AStg"})
    assert no_date.doc is not None and no_date.doc["type"] == "table"
    assert no_date.dropped == ["view:calendar_without_date"]

    gallery = _map(
        kind="gallery",
        configuration={"cover": {"type": "page_cover"}, "cover_size": "large"},
    )
    assert gallery.doc is not None
    assert (gallery.doc["cover"], gallery.doc["card_size"]) == ("page_cover", "large")
    content = _map(kind="gallery", configuration={"cover": {"type": "page_content"}})
    assert content.doc is not None and content.doc["cover"] == "body"
    by_files = _map(
        kind="gallery", configuration={"cover": {"type": "property", "property_id": "f"}}
    )
    assert by_files.doc is not None and by_files.doc["cover"] == "none"
    assert by_files.dropped == ["view_option:cover_property"]
    no_cover = _map(kind="gallery", configuration={"cover": None})
    assert no_cover.doc is not None and no_cover.doc["cover"] == "none"

    # M231: a timeline is a timeline (a table before), its scale the nearest of the four.
    timeline = _map(kind="timeline", configuration={"date_property_id": "whn"})
    assert timeline.doc is not None and timeline.dropped == []
    assert (timeline.doc["type"], timeline.doc["date_prop_id"]) == ("timeline", "when")
    assert (timeline.doc["end_prop_id"], timeline.doc["zoom"], timeline.doc["arrows_by"]) == (
        None,
        "month",
        None,
    )
    for kind in ("form", "chart", "map", "dashboard", "whiteboard"):
        mapped = _map(kind=kind)
        assert mapped.doc is None and mapped.dropped == [f"view:{kind}"]
    # The doc is what a PUT stores (every key, the model's defaults).
    assert set(table.doc) == {
        "name",
        "type",
        "columns",
        "sort",
        "filter",
        "date_prop_id",
        "group_by",
        "cover",
        "card_size",
        "calcs",
        "host_page_id",
        "cover_prop_id",  # M229
        # M231: the model's defaults (ds.view_doc keeps them for a timeline only).
        "end_prop_id",
        "zoom",
        "arrows_by",
    }


def test_sorts() -> None:
    mapped = _map(
        sorts=[
            {"property": "whn", "direction": "descending"},
            {"timestamp": "created_time", "direction": "ascending"},
            {"property": "aut", "direction": "ascending"},
            {"property": "nobody", "direction": "ascending"},
            {"property": "Score", "direction": "ascending"},
            {"property": "Note", "direction": "ascending"},
            {"property": "dn", "direction": "ascending"},
            {"property": "%3AStg", "direction": "ascending"},
        ]
    )
    assert mapped.doc is not None
    assert mapped.doc["sort"] == [
        {"prop_id": "when", "direction": "desc"},
        {"prop_id": "made", "direction": "asc"},
        {"prop_id": "score", "direction": "asc"},
        {"prop_id": "note", "direction": "asc"},
        {"prop_id": "done", "direction": "asc"},
    ]
    assert mapped.dropped == ["view_sort:relation", "view_sort:property", "view_sort:too_many"]


# --- the filter ----------------------------------------------------------------------------------


def test_conditions_of_each_type() -> None:
    assert _cond({"property": "nte", "rich_text": {"contains": "bert"}}) == {
        "prop_id": "note",
        "op": "contains",
        "value": "bert",
    }
    assert _cond({"property": "title", "title": {"does_not_equal": "x"}})["op"] == "not_equals"
    assert _cond({"property": "Note", "rich_text": {"is_empty": True}}) == {
        "prop_id": "note",
        "op": "is_empty",
        "value": None,
    }
    assert _cond({"property": "scr", "number": {"greater_than_or_equal_to": 3}}) == {
        "prop_id": "score",
        "op": "gte",
        "value": 3,
    }
    assert _cond({"property": "dn", "checkbox": {"does_not_equal": True}}) == {
        "prop_id": "done",
        "op": "equals",
        "value": False,
    }
    assert _cond({"property": "%3AStg", "status": {"equals": "draft"}}) == {
        "prop_id": "stage",
        "op": "equals",
        "value": "o1",
    }
    assert _cond({"property": "Stage", "status": {"does_not_equal": ["done"]}})["value"] == "o2"
    assert _cond({"property": "tagz", "multi_select": {"contains": "ml"}}) == {
        "prop_id": "tags",
        "op": "contains",
        "value": "t1",
    }
    assert _cond({"property": "own", "people": {"contains": TARO_NOTION}})["value"] == TARO
    assert _cond({"property": "own", "people": {"does_not_contain": "me"}}) == {
        "prop_id": "owner",
        "op": "not_contains",
        "value": "me",
    }
    assert _cond({"property": "aut", "relation": {"contains": ROW}})["value"] == ROW_ID
    assert _cond({"property": "frm", "formula": {"number": {"less_than": 2}}}) == {
        "prop_id": "calc",
        "op": "lt",
        "value": 2,
    }
    # A timestamp filter reads the property that holds it.
    assert _cond({"timestamp": "created_time", "created_time": {"after": "2026-12-01"}}) == {
        "prop_id": "made",
        "op": "after",
        "value": "2026-12-01",
    }


def test_dates_fixed_and_relative() -> None:
    def date(op: str, value: Any) -> Any:
        found = _cond({"property": "whn", "date": {op: value}})
        assert found["prop_id"] == "when"
        return found["op"], found["value"]

    assert date("on_or_before", "2026-12-24") == ("on_or_before", "2026-12-24")
    # A time is its day in the lab's zone.
    assert date("equals", "2026-12-03T20:00:00.000Z") == ("equals", "2026-12-04")
    assert date("equals", "today") == ("equals", {"relative": "today"})
    assert date("before", "tomorrow") == ("before", {"relative": "tomorrow"})
    assert date("after", "yesterday") == ("after", {"relative": "yesterday"})
    assert date("past_week", {}) == ("equals", {"relative": "past_days", "n": 7})
    assert date("next_week", {}) == ("equals", {"relative": "next_days", "n": 7})
    assert date("this_week", {}) == ("equals", {"relative": "this_week"})
    # A week ago is the first day of the past 7 days: exact where the operator reads that edge.
    assert date("on_or_after", "one_week_ago") == (
        "on_or_after",
        {"relative": "past_days", "n": 7},
    )
    assert date("before", "one_week_ago") == ("before", {"relative": "past_days", "n": 7})
    assert date("on_or_before", "one_week_from_now") == (
        "on_or_before",
        {"relative": "next_days", "n": 7},
    )
    # A month in days is reported as an approximation.
    mapped = _map(filter={"property": "whn", "date": {"past_month": {}}})
    assert mapped.doc is not None
    assert mapped.doc["filter"]["conditions"][0]["value"] == {"relative": "past_days", "n": 30}
    assert mapped.dropped == ["view_approx:past_month"]
    month = _map(filter={"property": "whn", "date": {"on_or_after": "one_month_ago"}})
    assert month.dropped == ["view_approx:one_month_ago"]
    # One day a week ago, compared otherwise, is not a span the Docs have: the filter goes.
    found, name, dropped = _filter({"property": "whn", "date": {"equals": "one_week_ago"}})
    assert found is None and name == "All" + nv.FILTER_MARK
    assert dropped == ["view_filter:relative:equals:one_week_ago"]


def test_groups_and_what_drops_the_whole_filter() -> None:
    found, name, dropped = _filter(
        {
            "and": [
                {"property": "dn", "checkbox": {"equals": False}},
                {
                    "or": [
                        {"property": "%3AStg", "status": {"equals": "draft"}},
                        {"property": "whn", "date": {"on_or_after": "one_week_ago"}},
                    ]
                },
                {"property": "scr", "number": {"is_not_empty": True}},
            ]
        }
    )
    assert name == "All" and dropped == []
    assert found == {
        "combinator": "and",
        "conditions": [
            {"prop_id": "done", "op": "equals", "value": False},
            {"prop_id": "score", "op": "is_not_empty", "value": None},
        ],
        "groups": [
            {
                "combinator": "or",
                "conditions": [
                    {"prop_id": "stage", "op": "equals", "value": "o1"},
                    {
                        "prop_id": "when",
                        "op": "on_or_after",
                        "value": {"relative": "past_days", "n": 7},
                    },
                ],
            }
        ],
    }
    either, _, _ = _filter(
        {
            "or": [
                {"property": "nte", "rich_text": {"contains": "a"}},
                {"property": "nte", "rich_text": {"contains": "b"}},
            ]
        }
    )
    assert either is not None and either["combinator"] == "or"
    assert len(either["conditions"]) == 2

    def dropped_by(raw: dict[str, Any]) -> list[str]:
        found, name, dropped = _filter(raw)
        assert found is None and name.endswith(nv.FILTER_MARK)
        return dropped

    # Notion's third level (the Docs hold the filter and one level of groups).
    deep = {
        "and": [
            {
                "or": [
                    {"and": [{"property": "dn", "checkbox": {"equals": True}}]},
                ]
            }
        ]
    }
    assert dropped_by(deep) == ["view_filter:nested"]
    # One condition the Docs cannot hold drops the whole filter (not just that condition).
    mixed = {
        "and": [
            {"property": "dn", "checkbox": {"equals": True}},
            {"property": "nte", "rich_text": {"ends_with": "x"}},
        ]
    }
    assert dropped_by(mixed) == ["view_filter:op:ends_with"]
    assert dropped_by({"property": "%3AStg", "status": {"group_equals": "todo"}}) == [
        "view_filter:op:group_equals"
    ]
    assert dropped_by({"property": "%3AStg", "status": {"equals": "gone"}}) == [
        "view_filter:option"
    ]
    assert dropped_by({"property": "own", "people": {"contains": "f" * 32}}) == [
        "view_filter:person"
    ]
    assert dropped_by({"property": "aut", "relation": {"contains": "e" * 32}}) == [
        "view_filter:row"
    ]
    assert dropped_by({"property": "Files", "files": {"is_empty": True}}) == [
        "view_filter:property"
    ]
    assert dropped_by({"property": "frm", "rollup": {"any": {"number": {"equals": 1}}}}) == [
        "view_filter:rollup:any"
    ]
    assert dropped_by({"timestamp": "last_edited_time", "last_edited_time": {"after": "x"}}) == [
        "view_filter:timestamp"
    ]
    assert dropped_by({"property": "scr", "rich_text": {"contains": "1"}}) == [
        "view_filter:type:rich_text"
    ]
    many = {"or": [{"property": "nte", "rich_text": {"contains": str(n)}} for n in range(21)]}
    assert dropped_by(many) == ["view_filter:too_many"]
    # The mark keeps the name within 60 characters.
    long = nv.map_view(
        _view(name="x" * 60, filter={"property": "nte", "rich_text": {"ends_with": "x"}}),
        Resolver(),
    )
    assert long.doc is not None and len(long.doc["name"]) == 60
    assert long.doc["name"].endswith(nv.FILTER_MARK)


# --- merging into what the database has ----------------------------------------------------------


def _doc(vid: str, name: str, **extra: Any) -> dict[str, Any]:
    return ds.view_doc(vid, {"name": name, "type": "table", **extra})


def _ids(views: list[dict[str, Any]]) -> list[str]:
    return [v["id"] for v in views]


def test_merge_first_time_replaces_the_imports_defaults() -> None:
    default_table = ds.view_doc("a1", {"columns": [{"prop_id": "x", "width": None}]})
    default_calendar = ds.view_doc("a2", {"type": "calendar", "date_prop_id": "when"})
    mine = _doc("m1", "Mine", sort=[{"prop_id": "when", "direction": "asc"}])
    resized = ds.view_doc("a3", {"columns": [{"prop_id": "x", "width": 200}]})
    host = _doc("h1", "", host_page_id="0" * 8 + "-0000-4000-8000-" + "0" * 12)
    merged = nv.merge(
        [default_table, default_calendar, mine, resized, host],
        [_doc("n1", "All"), _doc("n2", "Board")],
        deleted=set(),
        now="2026-12-04T00:00:00+00:00",
    )
    assert merged.changed and merged.edited == [] and merged.too_many == 0
    # Notion's first, then the lab's (a default someone resized is the lab's now), page views last.
    assert _ids(merged.views) == ["n1", "n2", "m1", "a3", "h1"]
    assert merged.views[0]["source_hash"] == ds.view_hash(merged.views[0])
    assert "saved_at" not in merged.views[0]
    # Nothing to bring: the defaults stay (a database keeps a view of its own).
    alone = nv.merge([default_table], [], deleted=set(), now="t")
    assert not alone.changed and _ids(alone.views) == ["a1"]


def test_merge_takes_notions_changes_unless_taylis_changed_the_view() -> None:
    now = "2026-12-04T00:00:00+00:00"
    first = nv.merge(
        [_doc("mine", "Mine")],
        [_doc("n1", "All"), _doc("n2", "Board")],
        deleted=set(),
        now=now,
    )
    views = first.views
    assert _ids(views) == ["n1", "n2", "mine"]
    # The same again: nothing changes.
    same = nv.merge(views, [_doc("n1", "All"), _doc("n2", "Board")], deleted=set(), now=now)
    assert not same.changed and same.views == views
    # Notion renames n1; Taylis changed n2 (a sort) and Notion changed it too.
    views[1] = {**views[1], "sort": [{"prop_id": "when", "direction": "desc"}]}
    again = nv.merge(
        views,
        [
            _doc("n1", "Everything"),
            _doc("n2", "Board", sort=[{"prop_id": "x", "direction": "asc"}]),
        ],
        deleted=set(),
        now=now,
    )
    assert again.changed and again.edited == ["n2"]
    assert again.views[0]["name"] == "Everything"
    assert again.views[1]["sort"] == [{"prop_id": "when", "direction": "desc"}]  # Taylis' stays
    # Taylis changed n2 but Notion did not: nothing to report.
    quiet = nv.merge(
        again.views, [_doc("n1", "Everything"), _doc("n2", "Board")], deleted=set(), now=now
    )
    assert quiet.edited == [] and not quiet.changed
    # N14: Notion's wins.
    forced = nv.merge(
        again.views,
        [_doc("n1", "Everything"), _doc("n2", "Board")],
        deleted=set(),
        force=True,
        now=now,
    )
    assert forced.changed and forced.views[1]["sort"] == []
    # A view the sync made that Taylis deleted is not made again (N14 makes it again).
    gone = [v for v in forced.views if v["id"] != "n1"]
    kept = nv.merge(gone, [_doc("n1", "Everything")], deleted={"n1"}, now=now)
    assert not kept.changed and "n1" not in _ids(kept.views)
    back = nv.merge(gone, [_doc("n1", "Everything")], deleted={"n1"}, force=True, now=now)
    assert _ids(back.views) == ["n2", "mine", "n1"]


def test_merge_page_views_and_limits() -> None:
    host = "33333333-0000-4000-8000-000000000003"
    now = "2026-12-04T00:00:00+00:00"
    page_view = _doc("p1", "Drafts", host_page_id=host)
    merged = nv.merge([_doc("a", "A")], [page_view], deleted=set(), now=now)
    added = merged.views[-1]
    assert added["host_page_id"] == host and added["saved_at"] == now
    # 20 views of the database's own at most; page views have their own 100.
    own = [_doc(f"o{n}", f"O{n}") for n in range(19)]
    full = nv.merge(own, [_doc("n1", "N1"), _doc("n2", "N2"), page_view], deleted=set(), now=now)
    assert full.too_many == 1
    assert sum(1 for v in full.views if ds.host_of(v) is None) == ds.MAX_VIEWS
    assert "p1" in _ids(full.views)
    hosts = [_doc(f"h{n}", "", host_page_id=host) for n in range(ds.MAX_HOST_VIEWS)]
    over = nv.merge([_doc("a", "A"), *hosts], [page_view], deleted=set(), now=now)
    assert over.too_many == 1 and "p1" not in _ids(over.views)


def test_what_counts_as_an_imports_default_view() -> None:
    assert nv.is_default(ds.view_doc("a", {"columns": [{"prop_id": "x", "width": None}]}))
    assert nv.is_default(ds.view_doc("b", {"type": "calendar", "date_prop_id": "d"}))
    assert not nv.is_default(ds.view_doc("c", {"name": "Mine"}))
    assert not nv.is_default(ds.view_doc("d", {"type": "board"}))
    assert not nv.is_default(
        ds.view_doc("e", {"filter": {"combinator": "and", "conditions": [{"prop_id": "x"}]}})
    )
    assert not nv.is_default(ds.view_doc("f", {"calcs": {"x": "sum"}}))
    assert not nv.is_default({**ds.view_doc("g", {}), "source_hash": "abc"})


def test_a_timeline() -> None:
    """M231 (WIKI.md §34.3-12): a timeline's start and end dates, its scale (Notion's eight as the
    Docs' four), its arrows (a relation of the database to itself), lanes, bars' properties and
    what it cannot keep."""
    full = _map(
        kind="timeline",
        configuration={
            "type": "timeline",
            "date_property_id": "whn",
            "end_date_property_id": "crt",
            "preference": {"zoom_level": "week", "center_timestamp": 1764547200000},
            "arrows_by": {"property_id": "aut"},
            "group_by": {"type": "select", "property_id": "%3AStg", "sort": {"type": "manual"}},
            "properties": [{"property_id": "nte", "visible": True}],
            "show_table": False,
        },
    )
    assert full.doc is not None and full.dropped == []
    doc = full.doc
    assert (doc["type"], doc["date_prop_id"], doc["end_prop_id"]) == ("timeline", "when", "made")
    assert (doc["zoom"], doc["arrows_by"]) == ("week", "rel")
    assert doc["group_by"]["prop_id"] == "stage"
    assert doc["columns"][0] == {"prop_id": "note", "width": None, "hidden": False}
    # Scales the Docs do not have go to the nearest and are reported.
    for level, zoom, dropped in (
        ("hours", "day", ["view_option:zoom_hours"]),
        ("day", "day", []),
        ("bi_week", "week", ["view_option:zoom_bi_week"]),
        ("month", "month", []),
        ("quarter", "quarter", []),
        ("year", "quarter", ["view_option:zoom_year"]),
        ("5_years", "quarter", ["view_option:zoom_5_years"]),
    ):
        mapped = _map(
            kind="timeline",
            configuration={"date_property_id": "whn", "preference": {"zoom_level": level}},
        )
        assert mapped.doc is not None and mapped.doc["zoom"] == zoom, level
        assert mapped.dropped == dropped, level
    # An end that is not another date, arrows by something that is not a relation, a table
    # beside it and colours: reported, the timeline stays.
    odd = _map(
        kind="timeline",
        configuration={
            "date_property_id": "whn",
            "end_date_property_id": "whn",
            "arrows_by": {"property_id": "scr"},
            "show_table": True,
            "color_by": True,
        },
    )
    assert odd.doc is not None and odd.doc["type"] == "timeline"
    assert (odd.doc["end_prop_id"], odd.doc["arrows_by"]) == (None, None)
    assert odd.dropped == [
        "view_option:end_date",
        "view_option:arrows",
        "view_option:show_table",
        "view_option:color_by",
    ]
    # Arrows by a relation to another database: none.
    elsewhere = Resolver()
    elsewhere.database_id = "22222222-2222-4222-8222-222222222222"
    config = {"date_property_id": "whn", "arrows_by": {"property_id": "aut"}}
    away = nv.map_view(_view(kind="timeline", configuration=config), elsewhere)
    assert away.doc is not None and away.doc["arrows_by"] is None
    assert away.dropped == ["view_option:arrows"]
    # No start date: a table (as a calendar without one).
    for bare in ({}, {"date_property_id": "nte"}):
        none = _map(kind="timeline", configuration=bare)
        assert none.doc is not None and none.doc["type"] == "table"
        assert none.dropped == ["view:timeline_without_date"]
    # What is stored (ds.view_doc) keeps the timeline's keys.
    stored = ds.view_doc(nv.view_id("x"), doc)
    assert (stored["end_prop_id"], stored["zoom"], stored["arrows_by"]) == ("made", "week", "rel")
