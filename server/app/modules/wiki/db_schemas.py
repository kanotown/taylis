"""API shapes of wiki databases (docs/WIKI.md §5, §11.2; M123).

A database is a page of kind `database`; its rows are pages of kind `row` below it. The schema
(properties with stable ids) and the saved views live in wiki_databases; a row's values in
wiki_pages.props ({prop_id: value}); relations in wiki_relations (never in props).
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.wiki.schemas import Level, PageOut, _valid_zone

PropType = Literal[
    "title",
    "text",
    "number",
    "select",
    "multi_select",
    "date",
    "person",
    "checkbox",
    "url",
    "relation",
    "created_time",
    "updated_time",
    "created_by",
    "updated_by",
    "rollup",
    "unique_id",
    "files",
]
# The types a schema change may add or turn a property into (title is the one made with it).
# M229 (WIKI.md §34.3-10): rollup, unique_id and files. A status is a select with `status: true`
# (its options in the three groups), so a phone that does not know it shows a select.
NewPropType = Literal[
    "text",
    "number",
    "select",
    "multi_select",
    "date",
    "person",
    "checkbox",
    "url",
    "relation",
    "created_time",
    "updated_time",
    "created_by",
    "updated_by",
    "rollup",
    "unique_id",
    "files",
]
OptionColor = Literal["gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red"]
# number: as written; integer: rounded for display; percent: 0.5 shows 50 %; yen: ¥1,200.
NumberFormat = Literal["number", "integer", "percent", "yen"]
# M147 (WIKI.md §22.4): board, list and gallery. A phone that does not know a type shows the view
# as its card list (the table's), so the shown properties stay in `columns` for every type.
# M231 (WIKI.md §34.3-12): timeline (bars over days, weeks, months or quarters).
ViewType = Literal["table", "calendar", "board", "list", "gallery", "timeline"]
# M231: how much a timeline shows across (a column per day, a week, a month or a quarter).
TimelineZoom = Literal["day", "week", "month", "quarter"]
# How a date groups rows (M147): by its day, its week (from Monday) or its month.
DateUnit = Literal["day", "week", "month"]
# A gallery card's picture: the first image of the row's body, none, (M157, WIKI.md §33) the
# row's page cover (Notion's 「ページカバー」), (M229) the first image of a files property (the
# view's `cover_prop_id`), or (M265, WIKI.md §34.27) the drive file a url property links to
# (`<server>/d/<id>`: an image, or a file with a thumbnail such as a PDF's first page).
CoverSource = Literal["body", "none", "page_cover", "files", "link"]
CardSize = Literal["small", "medium", "large"]
FilterOp = Literal[
    "contains",
    "not_contains",
    "equals",
    "not_equals",
    "starts_with",
    "is_empty",
    "is_not_empty",
    "gt",
    "gte",
    "lt",
    "lte",
    "before",
    "after",
    "on_or_before",
    "on_or_after",
    "between",
    # M229: a status's option is in the group (value "todo" / "doing" / "done") or not.
    "group_is",
    "group_is_not",
]

# M221 (WIKI.md §34.3-2): a date condition's value may be a day counted from today in the query's
# `tz` (Asia/Tokyo when left out), kept as it is in a saved view and worked out at every query:
# {"relative": "today"} … {"relative": "past_days", "n": 7}. Weeks start on Monday (§5.8).
RelativeDate = Literal[
    "today",
    "tomorrow",
    "yesterday",
    "this_week",
    "last_week",
    "next_week",
    "this_month",
    "last_month",
    "next_month",
    "this_year",
    "last_year",
    "next_year",
    "past_days",
    "next_days",
]
# M221: a view column's calculation (the row under a table, and under each group). Any type:
# the counts and percentages; numbers: sum … range; dates: earliest, latest, date_range (days);
# a checkbox: count_all and checked … percent_checked (its empty is unchecked).
CalcFn = Literal[
    "count_all",
    "count_values",
    "count_empty",
    "count_not_empty",
    "count_unique",
    "percent_empty",
    "percent_not_empty",
    "sum",
    "average",
    "median",
    "min",
    "max",
    "range",
    "earliest",
    "latest",
    "date_range",
    "checked",
    "unchecked",
    "percent_checked",
]
# Conditions in a filter, its groups' included (WIKI.md §34.3-2: as many as before nesting).
MAX_CONDITIONS = 20
MAX_FILTER_GROUPS = 10

# M229 (WIKI.md §34.3-10): a status's three fixed groups (未着手 / 進行中 / 完了), Notion's To-do /
# In progress / Complete. Every option of a status is in one of them.
StatusGroup = Literal["todo", "doing", "done"]
# M229: a rollup's function: a calculation of the related rows' values (M221's, by the target's
# type), or their values themselves (show_original: each one; show_unique: each once).
RollupFn = Literal[
    "count_all",
    "count_values",
    "count_empty",
    "count_not_empty",
    "count_unique",
    "percent_empty",
    "percent_not_empty",
    "sum",
    "average",
    "median",
    "min",
    "max",
    "range",
    "earliest",
    "latest",
    "date_range",
    "checked",
    "unchecked",
    "percent_checked",
    "show_original",
    "show_unique",
]
# M229: what a rollup's value is, by its function: a number (counts, sums …), a fraction 0 … 1
# (percent_*), a stored date or time (earliest, latest), days (date_range) or texts (show_*).
RollupResult = Literal["number", "percent", "date", "days", "list"]
# M229: the files of one files cell.
MAX_CELL_FILES = 100

_ID = r"^[a-z0-9_]{1,24}$"
Id = Annotated[str, Field(pattern=_ID)]


class SelectOption(BaseModel):
    id: Id
    name: str = Field(min_length=1, max_length=100)
    color: OptionColor = "gray"
    # M229: a status's option: its group (null in a plain select).
    group: StatusGroup | None = None


class OptionIn(BaseModel):
    """An option in a schema change: a new one has no id (the server gives one). M229, a status:
    its group; left out, a known option keeps its own and a new one goes to `todo` (an older
    client that edits a status's options never loses the groups)."""

    model_config = ConfigDict(extra="forbid")

    id: Id | None = None
    name: str = Field(min_length=1, max_length=100)
    color: OptionColor = "gray"
    group: StatusGroup | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("An option needs a name")
        return value


class RelationOut(BaseModel):
    """Where a relation points. A database I cannot read (or one that is gone) has no id or
    title here: its rows show as 「アクセスできないページ」 (WIKI.md §5.7)."""

    database_id: UUID | None
    database_title: str | None
    # Two-way: the property on that database that shows the other side (null: one-way).
    pair_id: str | None
    # false: this property is the reverse side of `pair_id` (Notion's two-way relation).
    primary: bool


class RollupOut(BaseModel):
    """M229 (WIKI.md §34.3-10): a rollup: `fn` over the values of `target_prop_id` in the rows
    its relation `relation_prop_id` links to. `target_type` / `number_format` describe the target
    as the reader may read it (null: the related database is one they cannot read, or the
    relation or the target is gone or no longer fits `fn` — the cells are then empty)."""

    relation_prop_id: str
    target_prop_id: str
    fn: RollupFn
    # How a value reads (from `fn`): number, percent (0 … 1), date (stored date or time),
    # days, list (texts).
    result: RollupResult
    target_type: PropType | None = None
    # A sum, average, median, min, max or range of a number: the target's format.
    number_format: NumberFormat | None = None


class UniqueIdOut(BaseModel):
    """M229: a unique ID: `prefix`-n ("EQ-12"; n alone without a prefix). `next` is the number the
    next row gets (numbers are never given twice)."""

    prefix: str
    next: int


class PropertyOut(BaseModel):
    id: str
    # "" for the title property of a new database: clients show their own word (「名前」).
    name: str
    type: PropType
    # select / multi_select: in display order (also the sort order). A status's: by group
    # (todo, doing, done), each group's in its order.
    options: list[SelectOption]
    number_format: NumberFormat | None
    relation: RelationOut | None
    # M229 (WIKI.md §34.3-10): a select that is a status (its options in the three groups).
    status: bool = False
    rollup: RollupOut | None = None
    unique_id: UniqueIdOut | None = None


class ViewColumn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prop_id: Id
    width: int | None = Field(default=None, ge=60, le=1000)
    hidden: bool = False


class SortKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prop_id: Id
    direction: Literal["asc", "desc"] = "asc"


class FilterCondition(BaseModel):
    """One condition. value: text (contains…), a number (gt…), an option id (select), a user
    id or "me" (person), a row id (relation), true / false (checkbox), "YYYY-MM-DD" or (M221) a
    relative date (date), or {"start", "end"} dates, each either (between). is_empty /
    is_not_empty take none.

    M221 (WIKI.md §34.3-2), a relative date: {"relative": RelativeDate, "n"?: 1 … 365 (only and
    always for past_days / next_days)}, counted from today in the query's `tz` (Asia/Tokyo when
    left out) at every query. A day (today, tomorrow, yesterday) or a span: a week (from
    Monday), a month, a year, or the past / next n days with today ([today - n, today],
    [today, today + n]). `equals` matches a date that touches the span, `before` one that
    starts before its first day, `after` one that ends after its last day, `on_or_before` /
    `on_or_after` take the span's last / first day in; `between` runs from its start's first day
    to its end's last day. A time is on its day in the query's `tz` (relative: Asia/Tokyo when
    left out; a fixed day without `tz`: its own offset's day, as before M221).

    M229 (WIKI.md §34.3-10): a unique ID takes the number ops on its number; a files cell
    is_empty / is_not_empty; a rollup the ops of what it reads as (a number, a date, or its
    texts joined as one text); a status (a select with groups) also group_is / group_is_not with
    "todo" / "doing" / "done".

    Relation: a saved view's condition on a row the reader cannot read comes as
    "restricted:<n>" (n: the condition's index in the saved view) instead of the row id
    (WIKI.md §5.7). Clients show it as an unreadable row and send it back unchanged: saving the
    view keeps the hidden row id; in a query it matches like an unreadable row (nothing)."""

    model_config = ConfigDict(extra="forbid")

    prop_id: Id
    op: FilterOp
    value: Any = None


class FilterSubGroup(BaseModel):
    """M221 (WIKI.md §34.3-2): a group of conditions inside the filter (Notion's 「フィルター
    グループ」, one level deep)."""

    model_config = ConfigDict(extra="forbid")

    combinator: Literal["and", "or"] = "and"
    conditions: list[FilterCondition] = Field(default_factory=list, max_length=MAX_CONDITIONS)


class FilterGroup(BaseModel):
    """A view's filter: its conditions and (M221) its groups, all joined by `combinator`
    ("and": every one matches; "or": any). At most 20 conditions in all.

    The groups are a list of their own, not items of `conditions`: a phone before M221 reads a
    saved view's conditions as {prop_id, op, value} (Android decodes them strictly) and would
    fail on a group there; it skips `groups` and asks the server, which applies the whole filter
    (§5.5). A "restricted:<n>" value numbers the conditions depth first: the filter's own
    conditions, then each group's in order."""

    model_config = ConfigDict(extra="forbid")

    combinator: Literal["and", "or"] = "and"
    conditions: list[FilterCondition] = Field(default_factory=list, max_length=MAX_CONDITIONS)
    groups: list[FilterSubGroup] = Field(default_factory=list, max_length=MAX_FILTER_GROUPS)

    @model_validator(mode="after")
    def _at_most(self) -> "FilterGroup":
        if len(self.conditions) + sum(len(g.conditions) for g in self.groups) > MAX_CONDITIONS:
            raise ValueError(f"At most {MAX_CONDITIONS} conditions in a filter")
        return self


GroupKey = Annotated[str, Field(max_length=40)]


class GroupBy(BaseModel):
    """M147 (WIKI.md §22.4): rows in groups by one property. A group's key is a select option id,
    a user id, "true" / "false" (checkbox), a day "YYYY-MM-DD" (a week by its Monday) or a month
    "YYYY-MM"; "" is the group of rows with no value (「なし」). A board groups by a select, a
    person or a checkbox; a table, list or gallery also by a multi-select, a date or who made /
    changed the row. A row with several values (multi-select, people) is in each of their groups."""

    model_config = ConfigDict(extra="forbid")

    prop_id: Id
    # Dates: the bucket (day when left out).
    date_unit: DateUnit | None = None
    # Group keys not shown (their rows are left out; the groups are still listed with counts).
    hidden: list[GroupKey] = Field(default_factory=list, max_length=250)
    # Leave out the groups with no rows.
    hide_empty: bool = False
    # M229 (WIKI.md §34.3-10): a status in its three groups ("todo", "doing", "done", and "" for
    # no value) instead of its options. A card moved to a group gets the group's first option
    # (a cell may be set to the group's key for that).
    status_group: bool = False


class ViewIn(BaseModel):
    """PUT /wiki/databases/{id}/views/{view_id}: a saved view (shared by everyone who reads the
    database). M147: board, list and gallery; group_by for every type but the calendar. The
    properties a card, a list line or a phone's card shows are the visible `columns` (title
    first wherever it is).

    M231 (WIKI.md §34.3-12), timeline: a bar per row from `date_prop_id`'s start to its end, or
    (with `end_prop_id`) to that second date's end (its start when it has no end); `zoom`; the
    visible `columns` show on the bars; `group_by` makes lanes; `arrows_by`, a relation of the
    database to itself, draws an arrow from each row it names to this row (its 「先行」:
    Notion's 「ブロック元」). The three keys are stored for a timeline only (another type's view
    reads them as their defaults)."""

    model_config = ConfigDict(extra="forbid")

    # "" for the first view of a new database: clients show their own word (「表」).
    name: str = Field(default="", max_length=60)
    type: ViewType = "table"
    # The table's columns in order (left out: shown after these, in schema order).
    columns: list[ViewColumn] = Field(default_factory=list, max_length=80)
    sort: list[SortKey] = Field(default_factory=list, max_length=5)
    filter: FilterGroup | None = None
    # calendar: the date property that places rows on days. M231, timeline: the bars' start (and
    # end, unless `end_prop_id`).
    date_prop_id: Id | None = None
    # M231, timeline: a second date property where the bars end (Notion's 「開始日と終了日を別に
    # する」); null: `date_prop_id`'s end.
    end_prop_id: Id | None = None
    # M231, timeline: the scale across (null: a month; a timeline is stored and shown with one).
    zoom: TimelineZoom | None = None
    # M231, timeline: a relation of the database to itself whose rows each row follows (an arrow
    # from each of them to it); null: no arrows.
    arrows_by: Id | None = None
    # M147: groups (a board's columns; a table's, list's or gallery's sections). A board needs one
    # (one whose property was deleted shows none until another is chosen).
    group_by: GroupBy | None = None
    # M147, gallery: the card's picture and size.
    cover: CoverSource = "body"
    card_size: CardSize = "medium"
    # M229: `cover: files`: the files property whose first image is the card's picture. M265:
    # `cover: link`: the url property whose drive file is.
    cover_prop_id: Id | None = None
    # M221 (WIKI.md §34.3-2): a column's calculation, by property id (the row under a table).
    calcs: dict[Id, CalcFn] = Field(default_factory=dict, max_length=60)
    # M222 (WIKI.md §34.3-3): a page-only view (Notion's linked view): it belongs to this page and
    # shows only in the page's embed of the database (`![…](page:<db>#view=<id>)`), never among
    # the database's own views (GET /wiki/databases/{id} lists it only when `?view=` names it).
    # Made, changed and deleted by whoever may edit that page and read the database; it stays a
    # page-only view of the same page (a different value, or none for one that has it: 400). A
    # reader who cannot read that page is shown the nil UUID (which page it is, is not said).
    host_page_id: UUID | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return " ".join(value.split())


class ViewOut(ViewIn):
    id: str


class DatabaseLimits(BaseModel):
    rows: int
    properties: int
    options: int
    # The database's own views (its tabs).
    views: int
    # M222: page-only views, apart from those.
    page_views: int = 100


class TemplateRef(BaseModel):
    """A row template of the database (M145, WIKI.md §22.3): open it as a page to edit it."""

    id: UUID
    title: str
    icon: str | None


class DatabaseOut(BaseModel):
    """GET /wiki/databases/{id}. `properties` in display order; the title property first."""

    page_id: UUID
    schema_version: int
    properties: list[PropertyOut]
    # The database's own views (its tabs), in order. M222: a page-only view (`host_page_id`) is
    # not among them, only the one `?view=` names (an embed's), after them.
    views: list[ViewOut]
    my_level: Level
    # The rows (row templates are not rows: they are in `templates`).
    row_count: int
    limits: DatabaseLimits
    # M145: the row templates (「新規 ▾」), oldest first, and the one 「新規」 starts from.
    templates: list[TemplateRef] = Field(default_factory=list)
    default_template_id: UUID | None = None
    # M157 (WIKI.md §33): the database page is locked: its properties, views and default template
    # stay as they are (409 wiki_page_locked); its rows can still be added and changed.
    locked: bool = False


class DefaultTemplateIn(BaseModel):
    """PUT /wiki/databases/{id}/default-template (M145, edit): the row template a new row starts
    from when POST …/rows names none (null: none)."""

    model_config = ConfigDict(extra="forbid")

    template_id: UUID | None


class RelationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The database whose rows it links to (this one for a relation within the database).
    database_id: UUID
    # Two-way: a property is added to that database too, showing the rows that link to its rows.
    two_way: bool = False
    # The name of that property ("": the clients' word); two-way only.
    pair_name: str = Field(default="", max_length=100)


class RollupIn(BaseModel):
    """M229 (WIKI.md §34.3-10): a rollup's settings: a relation property of this database, a
    property of the database it links to (one the person setting it can read; not a relation,
    a rollup or files) and a function that fits that property's type (show_original /
    show_unique fit any)."""

    model_config = ConfigDict(extra="forbid")

    relation_prop_id: Id
    target_prop_id: Id
    fn: RollupFn


class UniqueIdIn(BaseModel):
    """M229: a unique ID's prefix ("EQ" → EQ-12; "" for the number alone)."""

    model_config = ConfigDict(extra="forbid")

    prefix: str = Field(default="", max_length=12)

    @field_validator("prefix")
    @classmethod
    def _prefix(cls, value: str) -> str:
        value = value.strip().strip("-").strip()
        if len(value) > 10 or any(c.isspace() for c in value):
            raise ValueError("A prefix is up to 10 characters without spaces")
        return value


class AddProperty(BaseModel):
    """M229: `status: true` with type select makes a status (its options default to 未着手 /
    進行中 / 完了, one in each group); a rollup needs `rollup`; a unique ID takes `unique_id`
    (its numbers are given to the rows there are, oldest first)."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["add"]
    name: str = Field(default="", max_length=100)
    type: NewPropType
    options: list[OptionIn] = Field(default_factory=list, max_length=200)
    number_format: NumberFormat | None = None
    relation: RelationIn | None = None
    # Place it after this property (left out: at the end).
    after_id: Id | None = None
    status: bool = False
    rollup: RollupIn | None = None
    unique_id: UniqueIdIn | None = None


class UpdateProperty(BaseModel):
    """Rename, change the options (a removed option is cleared from the rows) or the number
    format. Left-out fields stay."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["update"]
    id: Id
    name: str | None = Field(default=None, max_length=100)
    options: list[OptionIn] | None = Field(default=None, max_length=200)
    number_format: NumberFormat | None = None
    # M229: a select becomes a status (true: its options go to 「未着手」) or a plain select
    # again (false: the groups go, and the filters on them).
    status: bool | None = None
    # M229: a rollup's settings; a unique ID's prefix.
    rollup: RollupIn | None = None
    unique_id: UniqueIdIn | None = None


class RetypeProperty(BaseModel):
    """Change the type; the server converts every row's value (WIKI.md §5.2: values it cannot
    convert are kept for 30 days and come back if the type is changed back)."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["retype"]
    id: Id
    type: NewPropType
    number_format: NumberFormat | None = None
    relation: RelationIn | None = None
    # M229: as AddProperty's.
    status: bool = False
    rollup: RollupIn | None = None
    unique_id: UniqueIdIn | None = None


class DeleteProperty(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["delete"]
    id: Id


class ReorderProperties(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["reorder"]
    # Every property id in the new order (the title property stays first).
    ids: list[Id] = Field(max_length=60)


SchemaOp = Annotated[
    AddProperty | UpdateProperty | RetypeProperty | DeleteProperty | ReorderProperties,
    Field(discriminator="op"),
]


class SchemaChange(BaseModel):
    """PATCH /wiki/databases/{id}/schema (edit access; deleting a property or an option, changing
    a type and a two-way relation: full access). 409 wiki_schema_conflict when the schema changed
    since `base_schema_version`: read it again and redo the change."""

    model_config = ConfigDict(extra="forbid")

    base_schema_version: int
    ops: list[SchemaOp] = Field(min_length=1, max_length=20)


class DateValue(BaseModel):
    """A date property's value. time false: "YYYY-MM-DD"; time true: ISO 8601 with its offset
    ("2026-10-07T09:30:00+09:00"). end: a range (not before start), else null."""

    start: str
    end: str | None = None
    time: bool = False


# A cell: text / url / a select option id (str), number, checkbox (bool), multi-select option ids
# or person user ids or relation row ids (list), a date. null clears it.
PropValue = str | float | bool | list[str] | DateValue


class RowCover(BaseModel):
    """M147: a gallery card's picture, the first image of the row's body (an image attached to
    the row), or (M157) the row's page cover: GET /attachments/{attachment_id}/thumbnail when
    `thumbnail`, else …/content. `offset`: the page cover's vertical position (0 … 100; 50 for a
    body image)."""

    attachment_id: UUID
    thumbnail: bool
    width: int | None
    height: int | None
    offset: int = 50


class RollupValue(BaseModel):
    """M229 (WIKI.md §34.3-10): a rollup cell, worked out at every read over the related rows the
    reader can read (never stored). value: as the property's `rollup.result` says (a count or a
    number, a fraction, a stored date or time, days, or a list of texts); null when there is
    nothing to compute. `partial`: the cell also links to rows the reader cannot read; they are in
    no count (how many is never said)."""

    value: int | float | str | list[str] | None
    partial: bool = False


class FileRef(BaseModel):
    """M229: a file of a files cell (an attachment of the row's page: GET /attachments/{id}/content,
    …/thumbnail when `has_thumbnail`)."""

    id: UUID
    filename: str
    content_type: str
    size_bytes: int
    width: int | None = None
    height: int | None = None
    has_thumbnail: bool = False


class RowOut(BaseModel):
    """A row without its body (GET /wiki/pages/{id} has the body)."""

    id: UUID
    database_id: UUID
    title: str
    icon: str | None
    position: str
    version: int
    head_rev_id: UUID
    # Stored values by property id (no relations; empty cells are left out).
    props: dict[str, PropValue]
    # Relation and reverse-relation cells: the linked rows I can read, in order (titles in refs).
    relations: dict[str, list[UUID]]
    # Relation properties that also link to rows I cannot read: one 「アクセスできないページ」,
    # never their ids, titles or how many.
    hidden_relations: list[str]
    created_at: datetime
    created_by: UUID
    updated_at: datetime
    updated_by: UUID
    # M147: the gallery's picture, only when the query asks for `covers` (else null).
    cover: RowCover | None = None
    # M229 (WIKI.md §34.3-10): what the server works out for the reader, by property id: a
    # rollup's RollupValue (a rollup over a database they cannot read, or one whose settings no
    # longer fit, is left out); a files cell's files that are still there, in the cell's order
    # (`props` keeps their ids).
    computed: dict[str, RollupValue | list[FileRef]] = Field(default_factory=dict)


class RowRef(BaseModel):
    """A linked row I can read."""

    id: UUID
    database_id: UUID
    title: str
    icon: str | None


class DateRange(BaseModel):
    """The calendar's window: rows whose date (or date range) on `prop_id` touches [start, end].

    M231 (WIKI.md §34.3-12), the timeline's window: with `end_prop_id`, a row runs from
    `prop_id`'s start to `end_prop_id`'s end (its start when it has no end; `prop_id`'s own end
    when that date is empty, or one before the start). `undated`: also the rows with no date on
    `prop_id` (the timeline's 「日付なし」), in the view's order among the others."""

    model_config = ConfigDict(extra="forbid")

    prop_id: Id
    start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    end: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_prop_id: Id | None = None
    undated: bool | None = None

    @model_validator(mode="after")
    def _order(self) -> "DateRange":
        if self.end < self.start:
            raise ValueError("end is before start")
        return self


class RowQuery(BaseModel):
    """POST /wiki/databases/{id}/query. A saved view's sort and filter, unless `sort` / `filter`
    are given (a sort or filter not saved: WIKI.md §5.4).

    M147 groups (WIKI.md §22.4): `grouped: true` answers in groups (the view's `group_by`, or the
    given one): `rows` group after group (a row with several values once in each of its groups),
    `row_groups` the group of each, `groups` every group with its count. `grouped: false`: no
    groups at all. Left out (clients before M147): one list of rows, in the order of the view's
    groups, without the rows of its hidden groups."""

    model_config = ConfigDict(extra="forbid")

    view_id: str | None = Field(default=None, max_length=24)
    sort: list[SortKey] | None = Field(default=None, max_length=5)
    filter: FilterGroup | None = None
    range: DateRange | None = None
    cursor: str | None = Field(default=None, max_length=40)
    limit: int = Field(default=100, ge=1, le=1000)
    grouped: bool | None = None
    # Groups not saved (as `sort` / `filter`); with `grouped` true.
    group_by: GroupBy | None = None
    # M147: each row's gallery picture (`cover`).
    covers: bool = False
    # M157: where the pictures come from (`body` / `page_cover`); left out: the saved view's
    # `cover` (`body` without a view), so a phone before M157 gets a page-cover gallery right.
    cover: CoverSource | None = None
    # M229: with `cover: files`, the files property (left out with `cover`: none). M265: with
    # `cover: link`, the url property.
    cover_prop_id: Id | None = None
    # The client's IANA zone: the day of a time (created / changed) when grouping by date; UTC
    # when left out. M221: the day of a time in a date filter, and today for a relative date
    # (Asia/Tokyo when left out).
    tz: str | None = Field(default=None, max_length=64)
    # M221 (WIKI.md §34.3-2): search in the view (not saved): rows whose title or text values
    # (`props_text`: no relations) hold every word, NFKC and case folded.
    q: str | None = Field(default=None, max_length=200)
    # M221: calculations not saved (as `sort` / `filter`); left out: the saved view's. The answer
    # has them in `aggregates` (and each group's).
    calcs: dict[Id, CalcFn] | None = Field(default=None, max_length=60)

    _tz = field_validator("tz")(_valid_zone)


class CsvExportIn(BaseModel):
    """POST /wiki/databases/{id}/export.csv: the rows the reader sees, as CSV (WIKI.md §5.6).
    What is left out comes from the saved view (`view_id`), as in RowQuery: a sort, filter,
    groups or columns not saved yet are given here (Functional review v0.1.84 #2). `grouped`
    false: no groups; otherwise the given `group_by` (or the view's), and the rows of its
    hidden groups are not written. A row in several groups is written once."""

    model_config = ConfigDict(extra="forbid")

    view_id: str | None = Field(default=None, max_length=24)
    sort: list[SortKey] | None = Field(default=None, max_length=5)
    filter: FilterGroup | None = None
    grouped: bool | None = None
    group_by: GroupBy | None = None
    columns: list[ViewColumn] | None = Field(default=None, max_length=80)
    # The reader's IANA zone: the day of a time when grouping by date (UTC when left out).
    tz: str | None = Field(default=None, max_length=64)
    # M221: the search in the view (as RowQuery).
    q: str | None = Field(default=None, max_length=200)

    _tz = field_validator("tz")(_valid_zone)


class Aggregate(BaseModel):
    """M221: a column's calculation. value: a count (count_*, checked, unchecked); a fraction
    0 … 1 (percent_*); a number (sum … range); a stored date or time "YYYY-MM-DD" /
    ISO 8601 (earliest, latest); days (date_range). null when there is nothing to compute
    (no rows, no numbers, no dates)."""

    fn: CalcFn
    value: int | float | str | None


class RowGroup(BaseModel):
    """A group of the answer (clients name it: the option, the person, 「なし」 for "")."""

    key: str
    # Rows in it (all pages of the answer; a hidden group's too).
    count: int
    hidden: bool
    # M221: the calculations over the group's rows (as RowQueryOut.aggregates); null for a
    # hidden group or without calculations.
    aggregates: dict[str, Aggregate] | None = None


class RowQueryOut(BaseModel):
    rows: list[RowOut]
    # Titles of the linked rows in `rows` that I can read.
    refs: list[RowRef]
    # The rows that match (all pages of the answer); grouped: the rows of the shown groups,
    # counted once in each.
    total: int
    next_cursor: str | None
    schema_version: int
    # M147, grouped only: every group in order, and the group of each of `rows`.
    groups: list[RowGroup] | None = None
    row_groups: list[str] | None = None
    # M221 (WIKI.md §34.3-2): the view's calculations (or the query's `calcs`) by property id,
    # over every row that matches (all pages; grouped: each row of the shown groups once). Null
    # without calculations; a calculation on a property that is gone is left out.
    aggregates: dict[str, Aggregate] | None = None


class RowCreate(BaseModel):
    """POST /wiki/databases/{id}/rows. M145 (WIKI.md §22.3): a new row starts from `template_id`,
    else (unless `blank`) from the database's default template: its title, icon, body
    (placeholders put in with `tz`), values (a date's 「今日」 and a person's 「自分」 put in) and
    files. The given `props` (and a title that is not empty, and a body) win over the
    template's."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="", max_length=200)
    icon: str | None = Field(default=None, max_length=64)
    # A date may be {"start": "@today"} and a person ["@me"] in a row template (put in when a
    # row is made from it).
    props: dict[str, Any] = Field(default_factory=dict)
    body: str | None = None
    # M145: a row template of this database (404 template_not_found otherwise).
    template_id: UUID | None = None
    # M145: start empty even when the database has a default template.
    blank: bool = False
    # M145: make a row template (never from the default template).
    is_template: bool = False
    # The client's IANA zone (a template's {{date}} and 「今日」); UTC when left out.
    tz: str | None = Field(default=None, max_length=64)
    # Idempotency key: a retry returns the row made by the first request (200).
    client_save_id: UUID

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        return " ".join(value.split())

    _tz = field_validator("tz")(_valid_zone)


class RowPropsUpdate(BaseModel):
    """PATCH /wiki/rows/{id}/props: each cell given is replaced (the last write wins per cell,
    WIKI.md §5.3); null clears it. `title` sets the title. A retry with the same client_op_id
    changes nothing again."""

    model_config = ConfigDict(extra="forbid")

    set: dict[str, Any] = Field(min_length=1, max_length=60)
    client_op_id: UUID


class RowMove(BaseModel):
    """POST /wiki/rows/{id}/move (M147, a board's drag; edit access): set cells (as PATCH …/props,
    e.g. the column's value) and place the row just after `after_id` or just before `before_id`
    (rows of the same database), in one write. The place is the rows' own order, which every view
    without a sort shows. A retry with the same client_op_id changes no cell again."""

    model_config = ConfigDict(extra="forbid")

    set: dict[str, Any] = Field(default_factory=dict, max_length=60)
    before_id: UUID | None = None
    after_id: UUID | None = None
    client_op_id: UUID

    @model_validator(mode="after")
    def _one_place(self) -> "RowMove":
        if self.before_id is not None and self.after_id is not None:
            raise ValueError("Give before_id or after_id, not both")
        if not self.set and self.before_id is None and self.after_id is None:
            raise ValueError("Nothing to move")
        return self


class RowWithRefs(BaseModel):
    row: RowOut
    refs: list[RowRef]


class PageDuplicateOut(BaseModel):
    """POST /wiki/pages/{id}/duplicate (M145): the copy; for a row also its cells."""

    page: PageOut
    row: RowWithRefs | None


class ReferencedBy(BaseModel):
    """Rows I can read that link here through a one-way relation (two-way ones are columns)."""

    database_id: UUID
    database_title: str
    prop_id: str
    prop_name: str
    rows: list[RowRef]


class RowDetailOut(BaseModel):
    """GET /wiki/rows/{id}: the row's cells with its database's schema (the row page shows them
    above the body)."""

    row: RowOut
    database: DatabaseOut
    database_title: str
    refs: list[RowRef]
    referenced_by: list[ReferencedBy]


class WikiRowsChangedData(BaseModel):
    """wiki.rows.changed (audience: who can read the database when sent): re-run the open
    table / calendar; read GET /wiki/databases/{id} when schema_version moved."""

    database_id: UUID
    # Increases with every such event (wiki_rows_seq).
    seq: int
    # The schema and views now: read GET /wiki/databases/{id} again when it moved.
    schema_version: int
