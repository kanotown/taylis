"""docs/AI.md §18.2: the API of AI のしごと (jobs: anyone's request in their own words, M252)."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.ai.models import MAX_INSTRUCTIONS_LENGTH, MAX_TASK_NAME_LENGTH
from app.modules.ai.task_schemas import (
    AiTaskLastStatus,
    AiTaskRunStatus,
    AiTaskTrigger,
    DailySchedule,
    _clean_instructions,
    _clean_name,
    _zone,
)
from app.modules.recurring.schemas import MonthlySchedule, WeeklySchedule

ONCE_FORMAT = "%Y-%m-%dT%H:%M"

AiJobDestination = Literal["me", "channel"]
AiJobActionKind = Literal["task", "event", "reminder"]


class OnceSchedule(BaseModel):
    """Once, at `at` (YYYY-MM-DDTHH:MM in the job's zone)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["once"]
    at: str

    @field_validator("at")
    @classmethod
    def _at(cls, value: str) -> str:
        try:
            parsed = datetime.strptime(value, ONCE_FORMAT)
        except ValueError as exc:
            raise ValueError("Use YYYY-MM-DDTHH:MM") from exc
        return parsed.strftime(ONCE_FORMAT)


JobSchedule = Annotated[
    OnceSchedule | DailySchedule | WeeklySchedule | MonthlySchedule, Field(discriminator="kind")
]


def _clean_prompt(value: str | None) -> str | None:
    cleaned = _clean_instructions(value)
    if cleaned is None:
        return None
    if not cleaned:
        raise ValueError("Write what the job should do")
    if len(cleaned) > MAX_INSTRUCTIONS_LENGTH:
        raise ValueError(f"At most {MAX_INSTRUCTIONS_LENGTH} characters")
    return cleaned


class AiJobCreate(BaseModel):
    """POST /ai-jobs. `destination` me: the maker's DM with the bot; channel: `channel_id` (a
    channel the maker may post to). `agent_id`: the bot (default: the default bot)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_TASK_NAME_LENGTH * 2)
    prompt: str = Field(min_length=1, max_length=MAX_INSTRUCTIONS_LENGTH + 200)
    schedule: JobSchedule
    tz: str = Field(default="Asia/Tokyo", max_length=64)
    destination: AiJobDestination = "me"
    channel_id: UUID | None = None
    agent_id: UUID | None = None
    # The bot may search the web (only a bot whose web search is on, docs/AI.md §14).
    web_search: bool = False
    # The job may make tasks, events and reminders (only where its result goes, §18.3).
    can_write: bool = False
    enabled: bool = True

    _name = field_validator("name")(_clean_name)
    _prompt = field_validator("prompt")(_clean_prompt)
    _tz = field_validator("tz")(_zone)

    @model_validator(mode="after")
    def _channel(self) -> "AiJobCreate":
        if self.destination == "channel" and self.channel_id is None:
            raise ValueError("channel_id is needed for a job that posts to a channel")
        if self.destination == "me" and self.channel_id is not None:
            raise ValueError("A job for yourself has no channel_id")
        return self


class AiJobUpdate(BaseModel):
    """PATCH /ai-jobs/{id}: fields left out stay. The bot and the kind of destination stay; a
    channel job's channel may change."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=MAX_TASK_NAME_LENGTH * 2)
    prompt: str | None = Field(default=None, min_length=1, max_length=MAX_INSTRUCTIONS_LENGTH + 200)
    schedule: JobSchedule | None = None
    tz: str | None = Field(default=None, max_length=64)
    channel_id: UUID | None = None
    web_search: bool | None = None
    can_write: bool | None = None
    enabled: bool | None = None

    _name = field_validator("name")(_clean_name)
    _prompt = field_validator("prompt")(_clean_prompt)
    _tz = field_validator("tz")(_zone)

    @model_validator(mode="after")
    def _no_nulls(self) -> "AiJobUpdate":
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class AiJobAction(BaseModel):
    """Something a run made (a preview: would have made). `when`: the task's due, the event's
    start, the reminder's time, as the tool gave it; `link`: where to open it, if it has one."""

    tool: str
    kind: AiJobActionKind
    title: str
    when: str | None = None
    link: str | None = None
    dry_run: bool = False
    error: str | None = None


class AiJobOut(BaseModel):
    id: UUID
    agent_id: UUID
    name: str
    prompt: str
    schedule: OnceSchedule | DailySchedule | WeeklySchedule | MonthlySchedule
    tz: str
    destination: AiJobDestination
    # The channel it posts to (for `me`: the maker's DM with the bot).
    channel_id: UUID
    web_search: bool
    can_write: bool
    enabled: bool
    # A once job that has had its run.
    done: bool = False
    # The next run (null when it will not run: paused, or a once job that is done).
    next_run_at: datetime | None
    last_run_at: datetime | None
    last_status: AiTaskLastStatus | None
    last_error: str | None
    last_cost_usd: float | None = None
    open_run_id: UUID | None = None
    owner_id: UUID
    can_manage: bool = True
    created_at: datetime
    updated_at: datetime


class AiJobRunOut(BaseModel):
    id: UUID
    job_id: UUID
    trigger: AiTaskTrigger
    status: AiTaskRunStatus
    requested_by: UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    message_id: UUID | None
    # The answer (a preview's would-be post, or what was posted), kept for a day.
    body: str | None
    actions: list[AiJobAction] = Field(default_factory=list)
    tool_calls: int = 0
    error: str | None
    cost_usd: float | None = None
