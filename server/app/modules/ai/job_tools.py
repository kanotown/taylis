"""The tools of an AI job (AI のしごと, docs/AI.md §18.3, M252).

A job's model calls the connector's own tools (docs/MCP.md §5), as the job's maker: the app's
rules decide what they read and write (SECURITY.md §3), with the maker's own limits. Where the
result goes decides the rest, so that nothing reaches people who could not see it:

- to me (the maker's DM with the bot): every read tool, private conversations hidden unless the
  bot may read them (`allow_private`, as the connector's `mcp_allow_private`); writes only to the
  maker's own things (a personal task, their calendar, a reminder for them);
- to a channel: tools fixed to that channel (its messages and threads, its calendar, tasks and
  deadlines), and writes to its board and calendar (and a reminder for the maker).

Writes are there only when the maker allowed them (`can_write`); nothing is ever changed,
deleted or posted by a tool (the job's answer is its one post). A preview makes nothing: the
write tools answer what they would have made. Each call is audited (`ai.job_tool_call`, ids
only, as the connector's `mcp.tool_call`).
"""

import asyncio
import hashlib
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, ValidationError, create_model

from app.core.db import Database
from app.core.ratelimit import RateLimiter
from app.core.settings import Settings
from app.modules.ai.llm import ToolCall, ToolReply, ToolSpec
from app.modules.attachments.blobstore import BlobStore
from app.modules.audit import service as audit
from app.modules.drive.uploads import DriveRuntime
from app.modules.mcp import calendar_tools, reminder_tools, task_tools
from app.modules.mcp import tools as mcp
from app.modules.mcp.registry import TOOLS
from app.modules.messages import service as messages
from app.modules.users import service as users

log = logging.getLogger("app.ai.jobs")

# docs/AI.md §18.3: what one run may do at most.
MAX_TOOL_CALLS = 20
MAX_WRITES = 10
# A tool's answer as the model reads it (the longest are a file's or a page's text).
MAX_RESULT_CHARS = 20_000

_KEY_NAMESPACE = "taylis-ai-job"
_IN_MODIFIER = re.compile(r"(?i)(?:^|\s)-?in:\S+")


@dataclass(frozen=True)
class JobEnv:
    """What the tools need from the app (main.py builds it from app.state)."""

    settings: Settings
    limiters: dict[str, RateLimiter]
    search_gate: asyncio.Semaphore | None = None
    blobs: BlobStore | None = None
    drive: DriveRuntime | None = None


@dataclass(frozen=True)
class JobScope:
    run_id: uuid.UUID
    job_id: uuid.UUID
    owner_id: uuid.UUID
    owner_name: str
    # The channel the result goes to; None: the maker's DM with the bot (what they can read).
    channel_id: uuid.UUID | None
    channel_label: str
    allow_private: bool
    can_write: bool
    preview: bool
    zone: str


@dataclass
class JobToolbox:
    """The tools of one run, and what the run did with them."""

    database: Database
    env: JobEnv
    scope: JobScope
    tools: dict[str, mcp.Tool] = field(default_factory=dict)
    calls: int = 0
    writes: int = 0
    # Something was made for real (a failure after it is not tried again: docs/AI.md §18.3).
    wrote: bool = False
    actions: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.tools = {t.name: t for t in build_tools(self.scope)}

    def specs(self) -> tuple[ToolSpec, ...]:
        return tuple(
            ToolSpec(name=t.name, description=t.description, schema=mcp.input_schema(t.args))
            for t in self.tools.values()
        )

    async def handle(self, call: ToolCall) -> ToolReply:
        self.calls += 1
        if self.calls > MAX_TOOL_CALLS:
            return ToolReply(
                f"The job may use at most {MAX_TOOL_CALLS} tools in one run: answer with what "
                "you have.",
                is_error=True,
            )
        tool = self.tools.get(call.name)
        if tool is None:
            return ToolReply(f"There is no tool called {call.name}.", is_error=True)
        if tool.write:
            if self.writes >= MAX_WRITES:
                return ToolReply(
                    f"The job may make at most {MAX_WRITES} things in one run.", is_error=True
                )
            if self.scope.preview:
                return self._dry_run(tool, call.arguments)
        return await self._run(tool, call.arguments)

    def _dry_run(self, tool: mcp.Tool, arguments: dict[str, Any]) -> ToolReply:
        try:
            args = tool.parse(arguments)
        except mcp.ToolError as exc:
            return ToolReply(exc.message, is_error=True)
        values = args.model_dump(mode="json", exclude_none=True)
        self.writes += 1
        self.actions.append(_action(tool.name, values, None, dry_run=True))
        reply = {
            "dry_run": True,
            "note": "This is a preview (今すぐ試す): nothing was made. Answer as if it had been.",
            "would_make": values,
        }
        return ToolReply(json.dumps(reply, ensure_ascii=False, separators=(",", ":")))

    async def _run(self, tool: mcp.Tool, arguments: dict[str, Any]) -> ToolReply:
        scope, env = self.scope, self.env
        error: str | None = None
        output: dict[str, Any] | None = None
        async with self.database.session_factory() as db:
            owner = await users.get_user(db, scope.owner_id)
            if owner is None or not owner.is_active:
                return ToolReply("The job's maker can no longer use Taylis.", is_error=True)
            ctx = mcp.ToolContext(
                db=db,
                user=owner,
                user_id=owner.id,
                token_id=scope.run_id,
                can_write=scope.can_write,
                allow_private=scope.allow_private,
                base_url=env.settings.public_base_url.rstrip("/"),
                zone=ZoneInfo(scope.zone),
                settings=env.settings,
                limiters=env.limiters,
                search_gate=env.search_gate,
                blobs=env.blobs,
                drive=env.drive,
            )
            try:
                output = await mcp.run_tool(ctx, tool, arguments)
                content = json.dumps(
                    {k: v for k, v in output.items() if v is not None},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            except mcp.ToolError as exc:
                await db.rollback()
                error, content = exc.code, exc.message
            except Exception:
                await db.rollback()
                log.exception("AI job tool failed", extra={"tool": tool.name})
                error, content = "server_error", "The tool failed on the server."
            await audit.record_in_tx(
                db,
                actor_id=scope.owner_id,
                action="ai.job_tool_call",
                target_type="ai_task_run",
                target_id=scope.run_id,
                details={
                    "tool": tool.name,
                    "job_id": str(scope.job_id),
                    **mcp.audit_details(ctx.note, error),
                },
            )
            await db.commit()
        if tool.write:
            values = dict(arguments)
            if error is None and output is not None:
                self.writes += 1
                self.wrote = True
                self.actions.append(_action(tool.name, values, output))
            else:
                self.actions.append(_action(tool.name, values, None, error=error))
        if len(content) > MAX_RESULT_CHARS:
            content = content[:MAX_RESULT_CHARS] + "…(cut)"
        return ToolReply(content, is_error=error is not None)


def _action(
    tool: str,
    values: dict[str, Any],
    output: dict[str, Any] | None,
    *,
    dry_run: bool = False,
    error: str | None = None,
) -> dict[str, Any]:
    """What one write made (or would have made), for the run and the post's list."""
    kind = {"create_task": "task", "create_event": "event", "create_reminder": "reminder"}[tool]
    made = (output or {}).get(kind) or {}
    title = made.get("title") or values.get("title") or values.get("text") or ""
    when = (
        made.get("due")
        or made.get("start")
        or made.get("start_date")
        or made.get("when")
        or values.get("due")
        or values.get("start")
        or values.get("when")
    )
    return {
        "tool": tool,
        "kind": kind,
        "title": " ".join(str(title).split())[:200],
        "when": str(when) if when else None,
        "link": made.get("link"),
        "dry_run": dry_run,
        "error": error,
    }


# --- the tools of a scope ------------------------------------------------------------------------

ToolFn = Callable[[mcp.ToolContext, Any], Awaitable[dict[str, Any]]]


def _args(name: str, base: type[BaseModel], keep: tuple[str, ...]) -> type[BaseModel]:
    """A tool's arguments: some of another's (the same types, limits and descriptions)."""
    fields: dict[str, Any] = {
        k: (base.model_fields[k].annotation, base.model_fields[k]) for k in keep
    }
    return create_model(name, __config__=ConfigDict(extra="forbid"), **fields)


def _key(tool: str, values: dict[str, Any]) -> str:
    """The idempotency key of a write: the same call in the same run makes nothing new (the
    connector's keys are per token; a job's token is its run)."""
    blob = json.dumps(values, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(f"{_KEY_NAMESPACE}|{tool}|{blob}".encode()).hexdigest()[:64]


def _forward(
    fn: ToolFn,
    base: type[BaseModel],
    fixed: dict[str, Any],
    *,
    write: bool = False,
    tool: str = "",
) -> ToolFn:
    """A tool that calls `fn` with its own arguments and the `fixed` ones (where to read or
    write), and an idempotency key for a write."""

    async def run(ctx: mcp.ToolContext, args: Any) -> dict[str, Any]:
        values = {k: v for k, v in args.model_dump(mode="json").items() if v is not None}
        extra = {"idempotency_key": _key(tool, values)} if write else {}
        try:
            full = base.model_validate({**values, **fixed, **extra})
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}"
                for e in exc.errors()
            )
            raise mcp.ToolError(f"Invalid arguments: {problems}", "validation_error") from exc
        return await fn(ctx, full)

    return run


def _tool(
    name: str,
    title: str,
    description: str,
    args: type[BaseModel],
    run: ToolFn,
    *,
    write: bool = False,
) -> mcp.Tool:
    return mcp.Tool(
        name=name, title=title, description=description, args=args, run=run, write=write
    )


def build_tools(scope: JobScope) -> list[mcp.Tool]:
    tools = _channel_reads(scope) if scope.channel_id is not None else _all_reads()
    if scope.can_write:
        tools.extend(_writes(scope))
    return tools


def _all_reads() -> list[mcp.Tool]:
    return [t for t in TOOLS if not t.write]


def _channel_reads(scope: JobScope) -> list[mcp.Tool]:
    assert scope.channel_id is not None
    channel_id = scope.channel_id
    here = str(channel_id)
    label = scope.channel_label
    only = f"Only {label} (the channel this job posts to) can be read."

    async def read_thread(ctx: mcp.ToolContext, args: Any) -> dict[str, Any]:
        message = await messages.get_readable_message(ctx.db, ctx.user, args.message_id)
        if message.channel_id != channel_id:
            raise mcp.ToolError(f"This job can only read {label}.", "out_of_scope")
        return await mcp.read_thread(ctx, args)

    async def search(ctx: mcp.ToolContext, args: Any) -> dict[str, Any]:
        values = {k: v for k, v in args.model_dump(mode="json").items() if v is not None}
        values["query"] = " ".join(_IN_MODIFIER.sub(" ", values.get("query", "")).split())
        full = mcp.SearchArgs.model_validate({**values, "channel": here})
        out = await mcp.search_messages(ctx, full)
        hits = out.get("hits")
        if isinstance(hits, list):
            out["hits"] = [h for h in hits if _channel_of(h) in (None, here)]
        out.pop("private_matches_hidden", None)
        return out

    return [
        _tool(
            "read_channel",
            "Read the channel",
            f"Read the latest messages of {label} (oldest first; page back with before_seq). "
            f"{only}",
            _args("JobReadChannelArgs", mcp.ReadChannelArgs, ("limit", "before_seq")),
            _forward(mcp.read_channel, mcp.ReadChannelArgs, {"channel": here}),
        ),
        _tool(
            "read_thread",
            "Read a thread",
            f"Read a thread of {label}: its first message and the replies. {only}",
            mcp.ReadThreadArgs,
            read_thread,
        ),
        _tool(
            "search_messages",
            "Search the channel",
            f"Search the messages of {label} (Japanese and English; from:@username "
            f"before:/after:/on:YYYY-MM-DD has:file has:link is:thread work too). {only}",
            _args("JobSearchArgs", mcp.SearchArgs, ("query", "author", "since", "until", "limit")),
            search,
        ),
        _tool(
            "list_tasks",
            "List the channel's tasks",
            f"The tasks on {label}'s board (open ones unless status says otherwise).",
            _args(
                "JobListTasksArgs",
                task_tools.ListTasksArgs,
                ("status", "query", "due_from", "due_to", "include_deadlines", "limit"),
            ),
            _forward(task_tools.list_tasks, task_tools.ListTasksArgs, {"scope": here}),
        ),
        _tool(
            "list_deadlines",
            "List the channel's deadlines",
            f"The deadlines of {label} (nearest first).",
            _args(
                "JobListDeadlinesArgs",
                task_tools.ListDeadlinesArgs,
                ("include_past", "include_done", "due_from", "due_to", "limit"),
            ),
            _forward(task_tools.list_deadlines, task_tools.ListDeadlinesArgs, {"channel": here}),
        ),
        _tool(
            "list_events",
            "List the channel's events",
            f"The events on {label}'s calendar (today to a week ahead unless dates are given).",
            _args(
                "JobListEventsArgs",
                calendar_tools.ListEventsArgs,
                ("from_date", "to_date", "limit"),
            ),
            _forward(
                calendar_tools.list_events,
                calendar_tools.ListEventsArgs,
                {"calendar": here, "include_tasks": False},
            ),
        ),
    ]


def _channel_of(hit: Any) -> str | None:
    if not isinstance(hit, dict):
        return None
    channel = hit.get("channel")
    if isinstance(channel, dict) and channel.get("id") is not None:
        return str(channel["id"])
    return None


def _writes(scope: JobScope) -> list[mcp.Tool]:
    owner = scope.owner_name
    reminder = _tool(
        "create_reminder",
        "Set a reminder",
        f"Set a reminder for {owner}: Taylis notifies them at the time with the text. Only "
        "when the request asks for it.",
        _args("JobReminderArgs", reminder_tools.CreateReminderArgs, ("text", "when")),
        _forward(
            reminder_tools.create_reminder,
            reminder_tools.CreateReminderArgs,
            {},
            write=True,
            tool="create_reminder",
        ),
        write=True,
    )
    if scope.channel_id is None:
        return [
            _tool(
                "create_task",
                "Make a personal task",
                f"Make a personal task for {owner} (only they see it). Only when the request "
                "asks for it.",
                _args("JobPersonalTaskArgs", task_tools.CreateTaskArgs, ("title", "notes", "due")),
                _forward(
                    task_tools.create_task,
                    task_tools.CreateTaskArgs,
                    {},
                    write=True,
                    tool="create_task",
                ),
                write=True,
            ),
            _tool(
                "create_event",
                "Add a personal event",
                f"Put an event on {owner}'s personal calendar. Only when the request asks for it.",
                _args(
                    "JobPersonalEventArgs",
                    calendar_tools.CreateEventArgs,
                    ("title", "start", "end", "location", "notes", "alarm_minutes"),
                ),
                _forward(
                    calendar_tools.create_event,
                    calendar_tools.CreateEventArgs,
                    {"calendar": "personal"},
                    write=True,
                    tool="create_event",
                ),
                write=True,
            ),
            reminder,
        ]
    here = str(scope.channel_id)
    label = scope.channel_label
    return [
        _tool(
            "create_task",
            "Make a task on the channel's board",
            f"Make a task on {label}'s board (assignees must be its members). Only when the "
            "request asks for it.",
            _args(
                "JobChannelTaskArgs",
                task_tools.CreateTaskArgs,
                ("title", "notes", "assignees", "due", "column"),
            ),
            _forward(
                task_tools.create_task,
                task_tools.CreateTaskArgs,
                {"channel": here},
                write=True,
                tool="create_task",
            ),
            write=True,
        ),
        _tool(
            "create_event",
            "Add an event to the channel's calendar",
            f"Put an event on {label}'s calendar. Only when the request asks for it.",
            _args(
                "JobChannelEventArgs",
                calendar_tools.CreateEventArgs,
                ("title", "start", "end", "location", "notes", "alarm_minutes"),
            ),
            _forward(
                calendar_tools.create_event,
                calendar_tools.CreateEventArgs,
                {"calendar": here, "announce": False},
                write=True,
                tool="create_event",
            ),
            write=True,
        ),
        reminder,
    ]
