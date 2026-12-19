from typing import Literal
from uuid import UUID

from fastapi import APIRouter, File, Query, Request, Response, UploadFile

from app.core.db import Db
from app.core.errors import rate_limited
from app.modules.ai import jobs, service, tasks
from app.modules.ai.job_schemas import AiJobCreate, AiJobOut, AiJobRunOut, AiJobUpdate
from app.modules.ai.llm import AiRuntime
from app.modules.ai.schemas import (
    AiAgentCreate,
    AiAgentOut,
    AiAgentUpdate,
    AiAskCreate,
    AiAskTargetOut,
    AiMinutesCreate,
    AiMinutesTargetOut,
    AiProviderOut,
    AiRunOut,
    AiStatusOut,
    AiSummaryCreate,
    AiSummaryTargetOut,
    AiUsageOut,
)
from app.modules.ai.task_schemas import (
    AiMemberTaskCreate,
    AiTaskCreate,
    AiTaskOut,
    AiTaskRunOut,
    AiTaskUpdate,
    AiVenueOut,
)
from app.modules.auth.deps import AiManager, CurrentUser
from app.modules.channels import service as channels
from app.modules.search.schemas import MAX_QUERY_LENGTH

router = APIRouter(tags=["ai"])

# docs/AI.md §5: the contract the three clients code against.


def _runtime(request: Request) -> AiRuntime:
    runtime: AiRuntime = request.app.state.ai
    return runtime


@router.get("/admin/ai/agents", response_model=list[AiAgentOut])
async def list_agents(_: AiManager, db: Db) -> list[AiAgentOut]:
    """The AI bots (deleted ones are not listed), oldest first."""
    return await service.list_agents(db)


@router.post("/admin/ai/agents", response_model=AiAgentOut, status_code=201)
async def create_agent(actor: AiManager, body: AiAgentCreate, db: Db) -> AiAgentOut:
    """A new AI bot with its own bot user (409 username_taken)."""
    return await service.create_agent(db, actor, body)


@router.patch("/admin/ai/agents/{agent_id}", response_model=AiAgentOut)
async def update_agent(agent_id: UUID, actor: AiManager, body: AiAgentUpdate, db: Db) -> AiAgentOut:
    """Only the fields sent change; the username changes through PATCH /admin/users/{id} (M96)."""
    return await service.update_agent(db, actor, agent_id, body)


@router.post("/admin/ai/agents/{agent_id}/avatar", response_model=AiAgentOut)
async def upload_agent_avatar(
    agent_id: UUID, actor: AiManager, db: Db, request: Request, file: UploadFile = File(...)
) -> AiAgentOut:
    """The bot's picture (docs/AI.md §14): as POST /users/me/avatar (a PNG / JPEG / GIF / WebP,
    cropped square and resized to 256px) for the bot user. 404 ai_agent_not_found."""
    limiter = request.app.state.limiters["upload"]
    key = str(actor.id)
    if not limiter.try_acquire(key):
        raise rate_limited(limiter.retry_after_seconds(key))
    return await service.set_agent_avatar(
        db, actor, agent_id, file, request.app.state.settings, request.app.state.blobs
    )


@router.delete("/admin/ai/agents/{agent_id}/avatar", response_model=AiAgentOut)
async def delete_agent_avatar(
    agent_id: UUID, actor: AiManager, db: Db, request: Request
) -> AiAgentOut:
    """The bot goes back to its drawn initial (docs/AI.md §14)."""
    return await service.clear_agent_avatar(db, actor, agent_id, request.app.state.blobs)


@router.delete("/admin/ai/agents/{agent_id}", status_code=204)
async def delete_agent(agent_id: UUID, actor: AiManager, db: Db) -> Response:
    """The bot leaves every conversation and is deactivated; its posts stay."""
    await service.delete_agent(db, actor, agent_id)
    return Response(status_code=204)


@router.get("/admin/ai/usage", response_model=AiUsageOut)
async def get_usage(
    _: AiManager,
    db: Db,
    request: Request,
    month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
) -> AiUsageOut:
    """A month's use (UTC month; default this one): per bot and per person."""
    return await service.usage(db, _runtime(request), month)


@router.get("/admin/ai/providers", response_model=list[AiProviderOut])
async def list_providers(_: AiManager, request: Request) -> list[AiProviderOut]:
    """The model providers (anthropic, openai): whether the server has each one's API key, and
    the models it serves (docs/AI.md §12)."""
    return await service.providers(_runtime(request))


# --- scheduled tasks (定期のしごと, docs/AI.md §15) ------------------------------------------


@router.get("/admin/ai/agents/{agent_id}/tasks", response_model=list[AiTaskOut])
async def list_tasks(agent_id: UUID, _: AiManager, db: Db) -> list[AiTaskOut]:
    """A bot's scheduled tasks, oldest first, with their last run and any run under way."""
    return await tasks.list_tasks(db, agent_id)


@router.post("/admin/ai/agents/{agent_id}/tasks", response_model=AiTaskOut, status_code=201)
async def create_task(agent_id: UUID, actor: AiManager, body: AiTaskCreate, db: Db) -> AiTaskOut:
    """A new scheduled task (for now a paper digest). The bot joins the channel if it is not a
    member yet; a DM is 400 ai_task_channel_unsupported, a private channel needs the bot's
    allow_private (400 ai_private_not_allowed). At most 20 per bot (409 too_many_ai_tasks)."""
    return await tasks.create_task(db, actor, agent_id, body)


@router.patch("/admin/ai/tasks/{task_id}", response_model=AiTaskOut)
async def update_task(task_id: UUID, actor: AiManager, body: AiTaskUpdate, db: Db) -> AiTaskOut:
    """Only the fields sent change; a new schedule, zone or resuming plans from now."""
    return await tasks.update_task(db, actor, task_id, body)


@router.delete("/admin/ai/tasks/{task_id}", status_code=204)
async def delete_task(task_id: UUID, actor: AiManager, db: Db) -> Response:
    """The task, its runs and its remembered papers go; what it posted stays."""
    await tasks.delete_task(db, actor, task_id)
    return Response(status_code=204)


@router.post("/admin/ai/tasks/{task_id}/run", response_model=AiTaskRunOut, status_code=202)
async def run_task(task_id: UUID, actor: AiManager, db: Db) -> AiTaskRunOut:
    """今すぐ投稿: a real run now (also while the task is paused); the next slot stays. Follow it
    with GET /admin/ai/task-runs/{id}. 409 ai_task_busy while another run of it is open."""
    return await tasks.request_run(db, actor, task_id, preview=False)


@router.post("/admin/ai/tasks/{task_id}/preview", response_model=AiTaskRunOut, status_code=202)
async def preview_task(task_id: UUID, actor: AiManager, db: Db) -> AiTaskRunOut:
    """今すぐ試す: the whole run but the post; the would-be post comes back in the run's `body`
    (kept for a day). Nothing is posted or remembered; the model call counts against the
    month's budget."""
    return await tasks.request_run(db, actor, task_id, preview=True)


@router.get("/admin/ai/tasks/{task_id}/runs", response_model=list[AiTaskRunOut])
async def list_task_runs(task_id: UUID, _: AiManager, db: Db) -> list[AiTaskRunOut]:
    """The task's last 10 runs, newest first."""
    return await tasks.list_runs(db, task_id)


@router.get("/admin/ai/task-runs/{run_id}", response_model=AiTaskRunOut)
async def get_task_run(run_id: UUID, _: AiManager, db: Db) -> AiTaskRunOut:
    """One run (404 ai_task_run_not_found)."""
    return await tasks.get_run(db, run_id)


@router.get("/admin/ai/venues", response_model=list[AiVenueOut])
async def lookup_venues(
    _: AiManager, request: Request, q: str = Query(min_length=2, max_length=100)
) -> list[AiVenueOut]:
    """Journals and conferences whose name matches (OpenAlex), to fill a watched venue's ISSN
    and OpenAlex id. 502 ai_venue_lookup_failed when OpenAlex does not answer."""
    return await tasks.lookup_venues(request.app.state.paper_http, q)


# --- members: a channel's scheduled tasks (M241, docs/AI.md §15.14) ----------------------------


@router.get("/channels/{channel_id}/ai-tasks", response_model=list[AiTaskOut])
async def list_channel_tasks(channel_id: UUID, user: CurrentUser, db: Db) -> list[AiTaskOut]:
    """Every scheduled task posting to the channel (administrators' and members'), oldest first,
    with can_manage for the reader; for those who can read the channel."""
    return await tasks.list_channel_tasks(db, user, channel_id)


@router.get("/ai-tasks", response_model=list[AiTaskOut])
async def list_visible_tasks(user: CurrentUser, db: Db) -> list[AiTaskOut]:
    """M253 (docs/AI.md §15.17): the paper digests of every channel the reader can read (members,
    and everyone but guests in a public channel while previews are allowed), oldest first, with
    can_manage and database_title (null: a database the reader cannot read) for the reader. The
    desktop's 「関連研究」 lists the databases they fill and the tasks beside them."""
    return await tasks.list_visible_tasks(db, user)


@router.post("/channels/{channel_id}/ai-tasks", response_model=AiTaskOut, status_code=201)
async def create_channel_task(
    channel_id: UUID, user: CurrentUser, body: AiMemberTaskCreate, db: Db
) -> AiTaskOut:
    """A member's scheduled task (theirs to manage with the channel's owners and administrators).
    Members of the channel but guests and bots; in an announcement channel only those who may
    post (403 posting_restricted); 403 ai_member_tasks_disabled when the administrator's switch
    is off; 409 too_many_own_ai_tasks over 3 each; web search only with a bot allowed to (400
    ai_web_search_not_allowed). The bot (agent_id, else the default one) joins the channel."""
    return await tasks.create_member_task(db, user, channel_id, body)


@router.patch("/ai-tasks/{task_id}", response_model=AiTaskOut)
async def update_channel_task(
    task_id: UUID, user: CurrentUser, body: AiTaskUpdate, db: Db
) -> AiTaskOut:
    """Its maker, the channel's owners or an administrator (403 ai_task_manage_restricted);
    while the switch is off members can only pause it ({"enabled": false})."""
    return await tasks.update_member_task(db, user, task_id, body)


@router.delete("/ai-tasks/{task_id}", status_code=204)
async def delete_channel_task(task_id: UUID, user: CurrentUser, db: Db) -> Response:
    """The task goes (what it posted stays): its maker, the channel's owners, administrators."""
    await tasks.delete_member_task(db, user, task_id)
    return Response(status_code=204)


@router.post("/ai-tasks/{task_id}/run", response_model=AiTaskRunOut, status_code=202)
async def run_channel_task(task_id: UUID, user: CurrentUser, db: Db) -> AiTaskRunOut:
    """今すぐ投稿 (as the admin API's); members at most 10 runs and tries a day (429
    ai_task_run_limit). Follow it with GET /ai-task-runs/{id}."""
    return await tasks.request_member_run(db, user, task_id, preview=False)


@router.post("/ai-tasks/{task_id}/preview", response_model=AiTaskRunOut, status_code=202)
async def preview_channel_task(task_id: UUID, user: CurrentUser, db: Db) -> AiTaskRunOut:
    """今すぐ試す: the would-be post, not posted (its model call counts against the budget)."""
    return await tasks.request_member_run(db, user, task_id, preview=True)


@router.get("/ai-tasks/{task_id}/runs", response_model=list[AiTaskRunOut])
async def list_channel_task_runs(task_id: UUID, user: CurrentUser, db: Db) -> list[AiTaskRunOut]:
    """The task's last 10 runs, newest first, for those who manage it."""
    return await tasks.list_member_runs(db, user, task_id)


@router.get("/ai-task-runs/{run_id}", response_model=AiTaskRunOut)
async def get_channel_task_run(run_id: UUID, user: CurrentUser, db: Db) -> AiTaskRunOut:
    """One run, for those who manage its task (404 ai_task_run_not_found otherwise)."""
    return await tasks.get_member_run(db, user, run_id)


# --- M252 (docs/AI.md §18): AI のしごと ----------------------------------------------------------


@router.get("/ai-jobs", response_model=list[AiJobOut])
async def list_my_jobs(user: CurrentUser, db: Db) -> list[AiJobOut]:
    """The AI jobs I made, newest first."""
    return await jobs.list_my_jobs(db, user)


@router.post("/ai-jobs", response_model=AiJobOut, status_code=201)
async def create_job(user: CurrentUser, body: AiJobCreate, db: Db) -> AiJobOut:
    """A job in my own words. Anyone but guests and bots; 403 ai_member_tasks_disabled when the
    administrator's switch is off; 409 too_many_ai_jobs over 10 that may still run; 400
    ai_job_time_past for a once job whose time has passed; web search only with a bot allowed
    to (400 ai_web_search_not_allowed). destination me: my DM with the bot; channel: a channel
    I may post to (403 posting_restricted), the bot joins it (a private one only for a bot
    with allow_private: 400 ai_private_not_allowed)."""
    return await jobs.create_job(db, user, body)


@router.get("/channels/{channel_id}/ai-jobs", response_model=list[AiJobOut])
async def list_channel_jobs(channel_id: UUID, user: CurrentUser, db: Db) -> list[AiJobOut]:
    """The jobs posting to the channel, oldest first, for those who can read it."""
    return await jobs.list_channel_jobs(db, user, channel_id)


@router.patch("/ai-jobs/{job_id}", response_model=AiJobOut)
async def update_job(job_id: UUID, user: CurrentUser, body: AiJobUpdate, db: Db) -> AiJobOut:
    """Its maker, the channel's owners or an administrator (403 ai_task_manage_restricted);
    while the switch is off only pausing ({"enabled": false}). A job for its maker keeps posting
    to their DM (400 ai_job_destination_fixed for a channel_id)."""
    return await jobs.update_job(db, user, job_id, body)


@router.delete("/ai-jobs/{job_id}", status_code=204)
async def delete_job(job_id: UUID, user: CurrentUser, db: Db) -> Response:
    """The job goes (what it posted and made stays)."""
    await jobs.delete_job(db, user, job_id)
    return Response(status_code=204)


@router.post("/ai-jobs/{job_id}/run", response_model=AiJobRunOut, status_code=202)
async def run_job(job_id: UUID, user: CurrentUser, db: Db) -> AiJobRunOut:
    """今すぐ実行: a real run now (at most 10 runs and tries a day for members: 429
    ai_task_run_limit). Follow it with GET /ai-job-runs/{id}."""
    return await jobs.request_run(db, user, job_id, preview=False)


@router.post("/ai-jobs/{job_id}/preview", response_model=AiJobRunOut, status_code=202)
async def preview_job(job_id: UUID, user: CurrentUser, db: Db) -> AiJobRunOut:
    """今すぐ試す: the would-be post and what would be made; nothing is posted or made (the model
    call counts against the budget)."""
    return await jobs.request_run(db, user, job_id, preview=True)


@router.get("/ai-jobs/{job_id}/runs", response_model=list[AiJobRunOut])
async def list_job_runs(job_id: UUID, user: CurrentUser, db: Db) -> list[AiJobRunOut]:
    """The job's last 10 runs, newest first, for those who manage it."""
    return await jobs.list_runs(db, user, job_id)


@router.get("/ai-job-runs/{run_id}", response_model=AiJobRunOut)
async def get_job_run(run_id: UUID, user: CurrentUser, db: Db) -> AiJobRunOut:
    """One run, for those who manage its job (404 ai_task_run_not_found otherwise)."""
    return await jobs.get_run(db, user, run_id)


@router.get("/ai/venues", response_model=list[AiVenueOut])
async def lookup_venues_for_members(
    user: CurrentUser, request: Request, q: str = Query(min_length=2, max_length=100)
) -> list[AiVenueOut]:
    """The admin API's journal lookup for members making a task (not guests)."""
    channels.require_not_guest(user)
    return await tasks.lookup_venues(request.app.state.paper_http, q)


@router.get("/ai/status", response_model=AiStatusOut)
async def get_status(_: CurrentUser, db: Db, request: Request) -> AiStatusOut:
    """Whether the AI can be used here, and the AI bots (for the 「AI」 badge)."""
    return await service.status(db, _runtime(request))


@router.get("/ai/summaries/target", response_model=AiSummaryTargetOut)
async def get_summary_target(
    channel_id: UUID, user: CurrentUser, db: Db, request: Request
) -> AiSummaryTargetOut:
    """Where a summary of this conversation would be sent (provider, model, bot), shown before
    asking; `available = false` with `reason` when it cannot be asked now (404 channel_not_found
    for a conversation one cannot read)."""
    return await service.summary_target(db, _runtime(request), user, channel_id)


@router.post("/ai/summaries", response_model=AiRunOut, status_code=202)
async def create_summary(
    body: AiSummaryCreate, user: CurrentUser, db: Db, request: Request
) -> AiRunOut:
    """A summary only the requester sees, of the messages they can read; the result arrives as
    ai.run_updated and through GET /ai/runs/{id}."""
    return await service.create_summary(db, _runtime(request), user, body)


@router.get("/ai/ask/target", response_model=AiAskTargetOut)
async def get_ask_target(
    user: CurrentUser,
    db: Db,
    request: Request,
    q: str = Query(default="", max_length=MAX_QUERY_LENGTH),
    channel_id: UUID | None = None,
) -> AiAskTargetOut:
    """Where a question would be sent (provider, model, bot), shown before asking: the bot of the
    one conversation the question is narrowed to (channel_id or in:#), else the default bot
    (docs/AI.md §13.4). 404 channel_not_found for a conversation one cannot search."""
    return await service.ask_target(db, _runtime(request), user, q, channel_id)


@router.post("/ai/ask", response_model=AiRunOut, status_code=202)
async def create_ask(body: AiAskCreate, user: CurrentUser, db: Db, request: Request) -> AiRunOut:
    """「AI に聞く」 (docs/AI.md §13): an answer only the requester sees, from the messages the
    search finds for the question (the search's scope and modifiers), citing them as [n]
    (`sources`). The result arrives as ai.run_updated and through GET /ai/runs/{id}."""
    settings = request.app.state.settings
    return await service.create_ask(
        db,
        _runtime(request),
        user,
        body,
        timeout_ms=settings.search_timeout_ms,
        gate=request.app.state.search_gate,
    )


@router.get("/ai/minutes/target", response_model=AiMinutesTargetOut)
async def get_minutes_target(
    channel_id: UUID, user: CurrentUser, db: Db, request: Request
) -> AiMinutesTargetOut:
    """Which AI bot would write the minutes of a recording posted in this conversation (provider,
    model, bot), shown before asking (docs/RECORDING.md §2): a member bot of the conversation.
    `available = false` with `reason` (ai_unavailable, ai_no_bot_in_channel,
    ai_private_not_allowed, ai_budget_exceeded) when it cannot be asked now; 404
    channel_not_found for a conversation one is not a member of."""
    return await service.minutes_target(db, _runtime(request), user, channel_id)


@router.post("/ai/minutes", response_model=AiRunOut, status_code=202)
async def create_minutes(
    body: AiMinutesCreate, user: CurrentUser, db: Db, request: Request
) -> AiRunOut:
    """The minutes of a recorded meeting (docs/RECORDING.md §2): the conversation's AI bot
    summarises the `.md` / `.txt` transcript attached to my own top-level message (要点・決まった
    こと・宿題（担当と期限）・次回) and replies in its thread, for everyone there. I am told through
    ai.run_updated (kind "minutes") when it is posted or failed. Asking again for the same
    message returns its run unless that failed. 400 validation_error (not my message, a reply,
    no text attachment, an empty transcript), 404 message_not_found, 409 ai_no_bot_in_channel /
    ai_private_not_allowed / ai_unavailable, 429 ai_budget_exceeded / ai_daily_limit."""
    return await service.create_minutes(
        db,
        _runtime(request),
        user,
        body,
        blobs=request.app.state.blobs,
        max_bytes=request.app.state.settings.attachment_max_bytes,
    )


@router.get("/ai/runs/{run_id}", response_model=AiRunOut)
async def get_run(run_id: UUID, user: CurrentUser, db: Db) -> AiRunOut:
    """One of my runs (others' are 404 ai_run_not_found)."""
    return await service.get_run(db, user, run_id)


@router.get("/ai/runs", response_model=list[AiRunOut])
async def list_runs(
    user: CurrentUser,
    db: Db,
    kind: Literal["mention", "summary", "ask", "minutes"] | None = Query(default=None),
) -> list[AiRunOut]:
    """My most recent 20 runs, newest first."""
    return await service.list_runs(db, user, kind)
