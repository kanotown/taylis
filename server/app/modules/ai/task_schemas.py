"""docs/AI.md §15.9: the admin API of the AI bots' scheduled tasks (JSON keys as written there)."""

import re
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.ai.models import MAX_INSTRUCTIONS_LENGTH, MAX_TASK_NAME_LENGTH, AiTask, AiTaskRun
from app.modules.link_previews.fetcher import UrlNotAllowed, check_url_shape
from app.modules.messages.schemas import strip_control_chars
from app.modules.recurring.schedule import parse_time
from app.modules.recurring.schemas import WeeklySchedule

MAX_KEYWORDS = 10
MAX_KEYWORD_LENGTH = 100
MAX_CATEGORIES = 10
MAX_VENUES = 20
MAX_FEEDS = 10
_ISSN = re.compile(r"^\d{4}-\d{3}[\dX]$")
_OPENALEX_SOURCE = re.compile(r"^S\d{1,12}$")
# arXiv categories: cs.CV, eess.IV, q-bio.QM, physics.med-ph, math.OC, …
_CATEGORY = re.compile(r"^[a-z-]{2,16}(\.[A-Za-z-]{2,16})?$")

AiTaskKind = Literal["paper_digest"]
AiTaskLanguage = Literal["ja", "en", "zh-Hans"]
AiTaskTrigger = Literal["schedule", "manual", "preview"]
AiTaskRunStatus = Literal["pending", "running", "posted", "empty", "preview", "failed"]
AiTaskLastStatus = Literal["posted", "empty", "failed"]
# M248 (docs/AI.md §15.15): the rows of a posted run in the task's database.
AiTaskDatabaseState = Literal["pending", "done", "failed"]


class DailySchedule(BaseModel):
    """Every day at `time` (HH:MM)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["daily"]
    time: str

    @field_validator("time")
    @classmethod
    def _time(cls, value: str) -> str:
        parse_time(value)
        return value


TaskSchedule = Annotated[DailySchedule | WeeklySchedule, Field(discriminator="kind")]


class AiTaskSources(BaseModel):
    """Where candidates come from (each on or off). The journal feeds are read whenever some are
    listed. web_search: the bot's provider may search the web for more (docs/AI.md §15.5)."""

    model_config = ConfigDict(extra="forbid")

    arxiv: bool = True
    openalex: bool = True
    crossref: bool = True
    pubmed: bool = False
    jstage: bool = False
    web_search: bool = False


class AiTaskVenue(BaseModel):
    """A watched journal or conference: by name, with an ISSN and / or an OpenAlex source id
    (S…) to ask the sources for its new papers directly."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    issn: str | None = Field(default=None, max_length=20)
    openalex_id: str | None = Field(default=None, max_length=64)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        cleaned = " ".join(strip_control_chars(value).split())
        if not cleaned:
            raise ValueError("A name cannot be blank")
        return cleaned

    @field_validator("issn")
    @classmethod
    def _issn(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        cleaned = value.strip().upper()
        if re.fullmatch(r"\d{7}[\dX]", cleaned):
            cleaned = f"{cleaned[:4]}-{cleaned[4:]}"
        if not _ISSN.match(cleaned):
            raise ValueError("An ISSN is 1234-567X")
        return cleaned

    @field_validator("openalex_id")
    @classmethod
    def _openalex(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        cleaned = value.strip().rstrip("/").rsplit("/", 1)[-1].upper()
        if not _OPENALEX_SOURCE.match(cleaned):
            raise ValueError("An OpenAlex source id is S followed by digits")
        return cleaned


class AiTaskFeed(BaseModel):
    """A journal's RSS / Atom feed of new articles (a public http(s) address: checked again,
    with DNS and every redirect, each time it is fetched)."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2048)
    name: str | None = Field(default=None, max_length=200)

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        cleaned = value.strip()
        try:
            check_url_shape(cleaned)
        except UrlNotAllowed as exc:
            raise ValueError("Only public http(s) addresses can be read") from exc
        return cleaned

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(strip_control_chars(value).split())
        return cleaned or None


def _clean_name(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(strip_control_chars(value).split())
    if not cleaned:
        raise ValueError("A name cannot be blank")
    if len(cleaned) > MAX_TASK_NAME_LENGTH:
        raise ValueError(f"At most {MAX_TASK_NAME_LENGTH} characters")
    return cleaned


def _clean_instructions(value: str | None) -> str | None:
    if value is None:
        return None
    return strip_control_chars(value.replace("\r\n", "\n").replace("\r", "\n")).strip()


def _clean_keywords(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    seen: list[str] = []
    for raw in value:
        cleaned = " ".join(strip_control_chars(raw).split())
        if not cleaned:
            continue
        if len(cleaned) > MAX_KEYWORD_LENGTH:
            raise ValueError(f"A search phrase is at most {MAX_KEYWORD_LENGTH} characters")
        if cleaned.lower() not in (s.lower() for s in seen):
            seen.append(cleaned)
    if len(seen) > MAX_KEYWORDS:
        raise ValueError(f"At most {MAX_KEYWORDS} search phrases")
    return seen


def _clean_categories(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    seen: list[str] = []
    for raw in value:
        cleaned = raw.strip()
        if not cleaned:
            continue
        if not _CATEGORY.match(cleaned):
            raise ValueError(f"Not an arXiv category: {cleaned[:20]}")
        if cleaned not in seen:
            seen.append(cleaned)
    if len(seen) > MAX_CATEGORIES:
        raise ValueError(f"At most {MAX_CATEGORIES} categories")
    return seen


def _zone(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("Unknown time zone") from exc
    return value


class AiTaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: AiTaskKind = "paper_digest"
    name: str = Field(min_length=1, max_length=MAX_TASK_NAME_LENGTH * 2)
    channel_id: UUID
    instructions: str = Field(default="", max_length=MAX_INSTRUCTIONS_LENGTH + 200)
    keywords: list[str] = Field(default_factory=list, max_length=MAX_KEYWORDS * 2)
    schedule: TaskSchedule
    tz: str = Field(default="Asia/Tokyo", max_length=64)
    max_items: int = Field(default=5, ge=1, le=10)
    sources: AiTaskSources = Field(default_factory=AiTaskSources)
    arxiv_categories: list[str] = Field(default_factory=list, max_length=MAX_CATEGORIES * 2)
    venues: list[AiTaskVenue] = Field(default_factory=list, max_length=MAX_VENUES)
    feeds: list[AiTaskFeed] = Field(default_factory=list, max_length=MAX_FEEDS)
    language: AiTaskLanguage = "ja"
    post_when_empty: bool = False
    enabled: bool = True
    # M248 (docs/AI.md §15.15): a database of the Docs the posted papers also go to (one row each,
    # made by the task's maker, who needs edit access there).
    database_id: UUID | None = None
    # M250 (docs/AI.md §15.16): false: the papers only go to the database (required then, and
    # J-STAGE off: its papers are never written), nothing is posted in the channel.
    post_to_channel: bool = True

    _name = field_validator("name")(_clean_name)
    _instructions = field_validator("instructions")(_clean_instructions)
    _keywords = field_validator("keywords")(_clean_keywords)
    _categories = field_validator("arxiv_categories")(_clean_categories)
    _tz = field_validator("tz")(_zone)

    @model_validator(mode="after")
    def _something_to_find(self) -> "AiTaskCreate":
        check_searchable(
            self.instructions, self.keywords, self.arxiv_categories, self.venues, self.feeds
        )
        return self


class AiMemberTaskCreate(AiTaskCreate):
    """M241 (docs/AI.md §15.14): POST /channels/{id}/ai-tasks. The channel is the path's (the
    body's channel_id must be the same, 400 otherwise); agent_id picks the bot (default: the
    default bot)."""

    channel_id: UUID | None = None  # type: ignore[assignment]
    agent_id: UUID | None = None


class AiTaskUpdate(BaseModel):
    """Fields left out stay."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=MAX_TASK_NAME_LENGTH * 2)
    channel_id: UUID | None = None
    instructions: str | None = Field(default=None, max_length=MAX_INSTRUCTIONS_LENGTH + 200)
    keywords: list[str] | None = Field(default=None, max_length=MAX_KEYWORDS * 2)
    schedule: TaskSchedule | None = None
    tz: str | None = Field(default=None, max_length=64)
    max_items: int | None = Field(default=None, ge=1, le=10)
    sources: AiTaskSources | None = None
    arxiv_categories: list[str] | None = Field(default=None, max_length=MAX_CATEGORIES * 2)
    venues: list[AiTaskVenue] | None = Field(default=None, max_length=MAX_VENUES)
    feeds: list[AiTaskFeed] | None = Field(default=None, max_length=MAX_FEEDS)
    language: AiTaskLanguage | None = None
    post_when_empty: bool | None = None
    enabled: bool | None = None
    # M248: the database (null: no longer to any database).
    database_id: UUID | None = None
    # M250: whether the papers are posted (false: only to the database).
    post_to_channel: bool | None = None

    _name = field_validator("name")(_clean_name)
    _instructions = field_validator("instructions")(_clean_instructions)
    _keywords = field_validator("keywords")(_clean_keywords)
    _categories = field_validator("arxiv_categories")(_clean_categories)
    _tz = field_validator("tz")(_zone)

    @model_validator(mode="after")
    def _no_nulls(self) -> "AiTaskUpdate":
        for name in self.model_fields_set - {"database_id"}:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


def check_searchable(
    instructions: str,
    keywords: list[str],
    categories: list[str],
    venues: list[Any],
    feeds: list[Any],
) -> None:
    """Something to look for: a search phrase, an arXiv category, a watched venue or a feed."""
    if len(instructions) > MAX_INSTRUCTIONS_LENGTH:
        raise ValueError(f"The instructions are at most {MAX_INSTRUCTIONS_LENGTH} characters")
    if not (keywords or categories or venues or feeds):
        raise ValueError(
            "Give at least one search phrase, arXiv category, watched journal or journal feed"
        )


class AiTaskSourceCount(BaseModel):
    """What one source gave a run: candidates found (before merging), and its error if any."""

    found: int = 0
    error: str | None = None
    requests: int = 0


class AiTaskOut(BaseModel):
    id: UUID
    agent_id: UUID
    kind: AiTaskKind
    name: str
    channel_id: UUID
    instructions: str
    keywords: list[str]
    schedule: DailySchedule | WeeklySchedule
    tz: str
    max_items: int
    sources: AiTaskSources
    arxiv_categories: list[str]
    venues: list[AiTaskVenue]
    feeds: list[AiTaskFeed]
    language: AiTaskLanguage
    post_when_empty: bool
    enabled: bool
    next_run_at: datetime
    last_run_at: datetime | None
    last_status: AiTaskLastStatus | None
    last_error: str | None
    # What the last run (not a preview) cost (its model call), USD.
    last_cost_usd: float | None = None
    # A run waiting or under way (the screen follows it with GET /admin/ai/task-runs/{id}).
    open_run_id: UUID | None = None
    created_by: UUID | None
    # M241 (docs/AI.md §15.14): the member who made it from a channel's screen (null: an
    # administrator's task from the admin screen), and whether the reader may change it.
    owner_id: UUID | None = None
    can_manage: bool = True
    # M248 (docs/AI.md §15.15): the database the posted papers also go to, its title when the
    # reader can read it (null otherwise), and how the last posted run's rows went there.
    database_id: UUID | None = None
    database_title: str | None = None
    last_database_state: AiTaskDatabaseState | None = None
    last_database_added: int | None = None
    last_database_merged: int | None = None
    last_database_error: str | None = None
    # M250 (docs/AI.md §15.16): false: the papers only go to the database (a run then ends
    # posted without a message_id).
    post_to_channel: bool = True
    created_at: datetime
    updated_at: datetime


class AiTaskRunOut(BaseModel):
    id: UUID
    task_id: UUID
    trigger: AiTaskTrigger
    status: AiTaskRunStatus
    requested_by: UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    # The period looked through.
    since: datetime | None
    until: datetime | None
    candidate_count: int
    picked_count: int
    source_counts: dict[str, AiTaskSourceCount]
    message_id: UUID | None
    # A preview's would-be post (kept for a day); null otherwise.
    body: str | None
    error: str | None
    cost_usd: float | None = None
    # M248: the rows in the task's database (null: the run had none to write).
    database_state: AiTaskDatabaseState | None = None
    database_added: int | None = None
    database_merged: int | None = None
    database_error: str | None = None


class AiVenueOut(BaseModel):
    """A journal / conference that matches a name (OpenAlex's sources): to fill a watched
    venue's ISSN and OpenAlex id."""

    name: str
    issn: str | None = None
    openalex_id: str | None = None
    publisher: str | None = None
    type: str | None = None
    works_count: int | None = None


def schedule_of(row: AiTask) -> DailySchedule | WeeklySchedule:
    if row.schedule.get("kind") == "daily":
        return DailySchedule.model_validate(row.schedule)
    return WeeklySchedule.model_validate(row.schedule)


def to_task_out(
    row: AiTask,
    *,
    last_cost: float | None = None,
    open_run_id: UUID | None = None,
    can_manage: bool = True,
    database_title: str | None = None,
    last_run: AiTaskRun | None = None,
) -> AiTaskOut:
    return AiTaskOut(
        id=row.id,
        agent_id=row.agent_id,
        kind="paper_digest",
        name=row.name,
        channel_id=row.channel_id,
        instructions=row.instructions,
        keywords=list(row.keywords or []),
        schedule=schedule_of(row),
        tz=row.tz,
        max_items=row.max_items,
        sources=AiTaskSources.model_validate(row.sources or {}),
        arxiv_categories=list(row.arxiv_categories or []),
        venues=[AiTaskVenue.model_validate(v) for v in row.venues or []],
        feeds=[AiTaskFeed.model_validate(f) for f in row.feeds or []],
        language=row.language,  # type: ignore[arg-type]
        post_when_empty=row.post_when_empty,
        enabled=row.enabled,
        next_run_at=row.next_run_at,
        last_run_at=row.last_run_at,
        last_status=row.last_status,  # type: ignore[arg-type]
        last_error=row.last_error,
        last_cost_usd=last_cost,
        open_run_id=open_run_id,
        created_by=row.created_by,
        owner_id=row.owner_id,
        can_manage=can_manage,
        database_id=row.database_id,
        database_title=database_title if row.database_id is not None else None,
        last_database_state=last_run.database_state if last_run else None,  # type: ignore[arg-type]
        last_database_added=last_run.database_added if last_run else None,
        last_database_merged=last_run.database_merged if last_run else None,
        last_database_error=last_run.database_error if last_run else None,
        post_to_channel=row.post_to_channel,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def to_task_run_out(run: AiTaskRun, *, cost: float | None = None) -> AiTaskRunOut:
    counts = {
        name: AiTaskSourceCount.model_validate(value)
        for name, value in (run.source_counts or {}).items()
        if isinstance(value, dict)
    }
    return AiTaskRunOut(
        id=run.id,
        task_id=run.task_id,
        trigger=run.trigger,  # type: ignore[arg-type]
        status=run.status,  # type: ignore[arg-type]
        requested_by=run.requested_by,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        since=run.since,
        until=run.until,
        candidate_count=run.candidate_count,
        picked_count=run.picked_count,
        source_counts=counts,
        message_id=run.message_id,
        body=run.body if run.status == "preview" else None,
        error=run.error,
        cost_usd=cost,
        database_state=run.database_state,  # type: ignore[arg-type]
        database_added=run.database_added,
        database_merged=run.database_merged,
        database_error=run.database_error,
    )
