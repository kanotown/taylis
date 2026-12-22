"""FastAPI application factory (composition root)."""

import asyncio
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.db import Database
from app.core.errors import install_error_handlers
from app.core.health import router as health_router
from app.core.logging import RequestContextMiddleware, configure_logging
from app.core.pages import router as pages_router
from app.core.ratelimit import RateLimiter
from app.core.settings import Settings, get_settings
from app.core.time import utcnow
from app.events.in_memory import InMemoryEventBus
from app.events.outbox import OutboxRelay, asyncpg_dsn, purge_processed
from app.modules.actions import service as actions_service
from app.modules.actions import status as actions_status
from app.modules.actions.router import router as actions_router
from app.modules.activity.router import router as activity_router
from app.modules.admin.router import router as admin_router
from app.modules.ai import bot_typing as ai_bot_typing
from app.modules.ai import service as ai_service
from app.modules.ai import tasks as ai_tasks
from app.modules.ai.job_tools import JobEnv
from app.modules.ai.llm import AiRuntime
from app.modules.ai.papers import PaperHttp
from app.modules.ai.router import router as ai_router
from app.modules.analytics import activity as analytics_activity
from app.modules.analytics.router import router as analytics_router
from app.modules.attachments import previews
from app.modules.attachments import service as attachments_service
from app.modules.attachments.blobstore import build_blobstore
from app.modules.attachments.router import router as attachments_router
from app.modules.attendance import service as attendance_service
from app.modules.attendance import webhooks as attendance_webhooks
from app.modules.attendance.router import router as attendance_router
from app.modules.auth import repository as auth_repo
from app.modules.auth import service as auth_service
from app.modules.auth.router import router as auth_router
from app.modules.avatars.router import router as avatars_router
from app.modules.bookmarks.router import router as bookmarks_router
from app.modules.calendar import service as calendar
from app.modules.calendar.router import router as calendar_router
from app.modules.calls import livekit as calls_livekit
from app.modules.calls import service as calls_service
from app.modules.calls.router import router as calls_router
from app.modules.canvases import service as canvases
from app.modules.canvases.router import router as canvases_router
from app.modules.channel_links.router import router as channel_links_router
from app.modules.channels import service as channels_service
from app.modules.channels.router import router as channels_router
from app.modules.dm_closes.router import router as dm_closes_router
from app.modules.dm_pins.router import router as dm_pins_router
from app.modules.drafts.router import router as drafts_router
from app.modules.drive import access as drive_access
from app.modules.drive import channel_files as drive_channel_files
from app.modules.drive import events as drive_events
from app.modules.drive import housekeeping as drive_housekeeping
from app.modules.drive import media as drive_media
from app.modules.drive import posted as drive_posted
from app.modules.drive import public as drive_public
from app.modules.drive import texts as drive_texts
from app.modules.drive.album_router import router as drive_album_router
from app.modules.drive.router import router as drive_router
from app.modules.drive.share_router import public_router as drive_public_router
from app.modules.drive.share_router import router as drive_share_router
from app.modules.drive.uploads import DriveRuntime
from app.modules.emoji import presets as emoji_presets
from app.modules.emoji.router import router as emoji_router
from app.modules.favorites.router import router as favorites_router
from app.modules.feeds import service as feeds_service
from app.modules.feeds.router import router as feeds_router
from app.modules.groups.router import router as groups_router
from app.modules.importer import notion_sync_service as notion_sync
from app.modules.importer.notion_sync_router import router as notion_sync_router
from app.modules.invites.router import router as invites_router
from app.modules.lab import service as lab_service
from app.modules.lab.router import router as lab_router
from app.modules.lending import access as lending_access
from app.modules.lending import notices as lending_notices
from app.modules.lending.router import router as lending_router
from app.modules.link_previews.fetcher import build_feed_fetcher, build_fetcher
from app.modules.link_previews.router import router as link_previews_router
from app.modules.mcp.cimd import build_cimd_fetcher
from app.modules.mcp.endpoint import router as mcp_endpoint_router
from app.modules.mcp.oauth_routes import router as mcp_oauth_router
from app.modules.mcp.router import router as mcp_router
from app.modules.messages import service as messages_service
from app.modules.messages.router import router as messages_router
from app.modules.moderation.router import router as moderation_router
from app.modules.notifications import digest as notification_digest
from app.modules.notifications import repository as notifications_repo
from app.modules.notifications.planner import PushPlanner
from app.modules.notifications.providers import build_providers
from app.modules.notifications.relay import RateLimiter as PushRelayLimiter
from app.modules.notifications.relay import router as push_relay_router
from app.modules.notifications.relay_public import PublicRelay, purge_revocations
from app.modules.notifications.relay_public import router as push_relay_public_router
from app.modules.notifications.router import router as notifications_router
from app.modules.notifications.sender import PushSender
from app.modules.provider_keys import service as provider_keys
from app.modules.provider_keys.checks import HttpChecker as ProviderKeyChecker
from app.modules.provider_keys.router import router as provider_keys_router
from app.modules.recurring import service as recurring
from app.modules.recurring.router import router as recurring_router
from app.modules.reminders import service as reminders
from app.modules.reminders.router import router as reminders_router
from app.modules.reservations import service as reservations
from app.modules.reservations.router import router as reservations_router
from app.modules.scheduled import service as scheduled
from app.modules.scheduled.router import router as scheduled_router
from app.modules.search.router import router as search_router
from app.modules.semantic.router import router as semantic_router
from app.modules.semantic.runtime import SemanticRuntime
from app.modules.sidebar.router import router as sidebar_router
from app.modules.sites.gate import FeedSigner as SiteFeedSigner
from app.modules.sites.router import router as sites_router
from app.modules.sso import service as sso_service
from app.modules.sso.apple import AppleIdTokens
from app.modules.sso.apple_revoke import AppleRevoker
from app.modules.sso.apple_revoke import router as apple_revoke_router
from app.modules.sso.oidc import build_google
from app.modules.sso.router import router as sso_router
from app.modules.sync.router import router as sync_router
from app.modules.tasks import deadlines as task_deadlines
from app.modules.tasks import service as tasks_service
from app.modules.tasks.router import router as tasks_router
from app.modules.templates.router import router as templates_router
from app.modules.threads.router import router as threads_router
from app.modules.times_feed.router import router as times_feed_router
from app.modules.totp.router import router as totp_router
from app.modules.users.router import router as users_router
from app.modules.webhooks.router import router as webhooks_router
from app.modules.wiki import events as wiki_events
from app.modules.wiki import public as wiki_public
from app.modules.wiki import service as wiki
from app.modules.wiki.comment_router import router as wiki_comment_router
from app.modules.wiki.db_router import router as wiki_db_router
from app.modules.wiki.router import router as wiki_router
from app.modules.wiki.share_router import public_router as wiki_public_router
from app.modules.wiki.share_router import router as wiki_share_router
from app.modules.workflows.router import router as workflows_router
from app.modules.workspace import service as workspace
from app.modules.workspace.router import router as workspace_router
from app.realtime.hub import RealtimeHub
from app.realtime.router import router as realtime_router

API_PREFIX = "/api/v1"
API_VERSION = "0.1.0"

log = logging.getLogger("app")


def _resolve_secret(settings: Settings) -> Settings:
    if len(settings.secret_key) >= 32:
        return settings
    if settings.environment == "production":
        raise RuntimeError("SECRET_KEY must be set to at least 32 characters in production")
    log.warning("SECRET_KEY is not set; using an ephemeral key (tokens are invalidated on restart)")
    return settings.model_copy(update={"secret_key": secrets.token_urlsafe(48)})


async def _purge_loop(app: FastAPI, stop: asyncio.Event) -> None:
    settings: Settings = app.state.settings
    while not stop.is_set():
        try:
            purged = await purge_processed(
                app.state.db,
                timedelta(days=settings.outbox_retention_days),
                max_attempts=settings.outbox_max_attempts,
            )
            if purged:
                log.info("purged %d processed outbox events", purged)
            async with app.state.db.session_factory() as session:
                purged_pushes = await notifications_repo.purge_deliveries(
                    session, utcnow() - timedelta(days=settings.push_retention_days)
                )
                await purge_revocations(session, utcnow())
                await session.commit()
            if purged_pushes:
                log.info("purged %d push deliveries", purged_pushes)
            async with app.state.db.session_factory() as session:
                # Sessions run out quietly: their devices are disabled here before the sessions
                # themselves are purged, so an expired phone stops getting pushes (SECURITY.md
                # §2.6).
                expired = await auth_service.disable_expired_devices(session, utcnow())
                sessions = await auth_repo.purge_sessions(
                    session, utcnow() - timedelta(days=settings.session_retention_days)
                )
                devices = await auth_repo.purge_devices(
                    session, utcnow() - timedelta(days=settings.device_retention_days)
                )
                await session.commit()
            if expired:
                log.info("disabled %d devices whose sessions expired", expired)
            if sessions or devices:
                log.info("purged %d sessions and %d devices", sessions, devices)
            async with app.state.db.session_factory() as session:
                # CANVAS.md §4.9 / §4.14 (M42): thin old versions, purge the trash after 30 days,
                # let go of images no version refers to (the attachment GC removes the bytes).
                pruned, purged_canvases, released = await canvases.housekeeping(
                    session, now=utcnow(), trash_days=settings.canvas_trash_retention_days
                )
            if pruned or purged_canvases or released:
                log.info(
                    "canvases: %d versions pruned, %d purged from the trash, %d images released",
                    pruned,
                    purged_canvases,
                    released,
                )
            async with app.state.db.session_factory() as session:
                # M120 (docs/WIKI.md §3.2, §7.2): wiki versions thinned, the trash purged after 30
                # days, files no version refers to let go, old tombstones of the change feed.
                pruned, purged_pages, released = await wiki.housekeeping(
                    session,
                    now=utcnow(),
                    trash_days=settings.canvas_trash_retention_days,
                    share_events_days=settings.wiki_share_events_days,
                )
            if pruned or purged_pages or released:
                log.info(
                    "wiki: %d versions pruned, %d pages purged from the trash, %d files released",
                    pruned,
                    purged_pages,
                    released,
                )
            async with app.state.db.session_factory() as session:
                # M140 (docs/PRESENCE.md §2, §5.1): the 在室状況 log past the administrator's
                # retention, webhook deliveries past theirs.
                purged_log, purged_deliveries = await attendance_service.purge(
                    session,
                    now=utcnow(),
                    delivery_days=settings.attendance_delivery_retention_days,
                )
            if purged_log or purged_deliveries:
                log.info(
                    "attendance: purged %d log rows and %d webhook deliveries",
                    purged_log,
                    purged_deliveries,
                )
            async with app.state.db.session_factory() as session:
                # M143 (docs/ACTIONS.md §3): presses past the administrator's retention.
                purged_presses = await actions_service.purge(session, now=utcnow())
            if purged_presses:
                log.info("actions: purged %d presses", purged_presses)
            async with app.state.db.session_factory() as session:
                # M48: sign-ins that were started or ticketed and never finished.
                purged_sso = await sso_service.purge_expired(session, utcnow())
                await session.commit()
            if purged_sso:
                log.info("purged %d expired sign-in requests and tickets", purged_sso)
            async with app.state.db.session_factory() as session:
                # docs/AI.md §4: the prompt text of old AI runs (tokens and cost stay).
                purged_ai = await ai_service.purge_inputs(
                    session, days=settings.ai_input_retention_days
                )
            if purged_ai:
                log.info("dropped the input of %d old AI runs", purged_ai)
            async with app.state.db.session_factory() as session:
                # docs/AI.md §15.8: the texts of scheduled task runs a day after they ended.
                purged_task_runs = await ai_tasks.purge(session, now=utcnow())
            if purged_task_runs:
                log.info("dropped the texts of %d AI task runs", purged_task_runs)
            async with app.state.db.session_factory() as session:
                # M116 (docs/ANALYTICS.md §2): the hourly activity rows past their retention.
                purged_hours = await analytics_activity.purge_hours(
                    session, retention_days=settings.activity_retention_days, now=utcnow()
                )
            if purged_hours:
                log.info("purged %d hourly activity rows", purged_hours)
        except Exception:
            log.exception("outbox purge failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=3600)
        except TimeoutError:
            continue


async def _attachment_gc_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """Expired pending uploads and the bytes of deleted messages (DATA_MODEL.md "attachments")."""
    settings: Settings = app.state.settings
    while not stop.is_set():
        try:
            async with app.state.db.session_factory() as session:
                removed, purged = await attachments_service.gc(
                    session,
                    app.state.blobs,
                    pending_ttl_hours=settings.attachment_pending_ttl_hours,
                )
            if removed or purged:
                log.info("attachment gc: %d expired uploads, %d purged", removed, purged)
        except Exception:
            log.exception("attachment gc failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.attachment_gc_interval_seconds)
        except TimeoutError:
            continue


async def _drive_media_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """M160 (docs/DRIVE.md §6.4): a drive file's SHA-256, thumbnail and poster after its upload,
    one at a time, again at once while there are more; woken by a completion. Then (§29) the
    text inside the files for the search."""
    settings: Settings = app.state.settings
    runtime: DriveRuntime = app.state.drive
    while not stop.is_set():
        runtime.media_wake.clear()
        done = 0
        try:
            done = await drive_media.process_due(
                app.state.db.session_factory, settings, app.state.blobs
            )
        except Exception:
            log.exception("drive media worker failed")
        if done:
            continue
        # §29: with no media to do, the text inside one file for the search (while no chat
        # attachment waits for its preview); again at once while there are more.
        try:
            done = await drive_texts.process_due(
                app.state.db.session_factory, settings, app.state.blobs
            )
        except Exception:
            log.exception("drive text worker failed")
        if done:
            continue
        waits = [
            asyncio.ensure_future(stop.wait()),
            asyncio.ensure_future(runtime.media_wake.wait()),
        ]
        try:
            await asyncio.wait(
                waits,
                timeout=settings.drive_media_interval_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for waiter in waits:
                waiter.cancel()


async def _drive_housekeeping_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """M160 (docs/DRIVE.md §6.2, §10.1): expired uploads, cut-off completions, orphan multipart
    uploads, the trash after 30 days, the My Drives of anonymised people."""
    settings: Settings = app.state.settings
    while not stop.is_set():
        try:
            done = await drive_housekeeping.run(app.state.drive, settings, app.state.blobs)
            if done:
                log.info("drive housekeeping: %s", done)
        except Exception:
            log.exception("drive housekeeping failed")
        try:
            await asyncio.wait_for(
                stop.wait(), timeout=settings.drive_housekeeping_interval_seconds
            )
        except TimeoutError:
            continue


async def _presence_sweep_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """Announces online → away when a user's activity window lapses (SYNC_PROTOCOL.md §5.2)."""
    settings: Settings = app.state.settings
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.presence_sweep_interval_seconds)
        except TimeoutError:
            app.state.hub.sweep_presence()


async def _flush_activity(app: FastAPI) -> None:
    tracker: analytics_activity.ActivityTracker = app.state.activity
    try:
        async with app.state.db.session_factory() as session:
            await tracker.flush(session)
    except Exception:
        log.exception("activity flush failed")
    tracker.forget_idle()


async def _activity_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """M116 (docs/ANALYTICS.md §2): writes who used an app since the last round."""
    settings: Settings = app.state.settings
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.activity_flush_interval_seconds)
        except TimeoutError:
            await _flush_activity(app)


async def _scheduled_send_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """Posts scheduled messages (M12d) and fires reminders (M12e), calendar alarms (M51) and
    task due dates (M55) whose time has come; posts recurring posts and nudges those who have
    not submitted to a collection past its due time (L6, M59); posts deadlines' advance notices
    (L5, M85); tells holders and operators what a reservation pool's queue needs (M99); writes
    the equipment reminders and the keepers' summary of the morning (M169, LENDING.md §8.4);
    sends the summary of what a pause held back once it is over (M192, PUSH_NOTIFICATIONS.md
    §18)."""
    settings: Settings = app.state.settings
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.scheduled_send_interval_seconds)
        except TimeoutError:
            try:
                async with app.state.db.session_factory() as session:
                    await scheduled.send_due(session)
            except Exception:
                log.exception("scheduled send failed")
            try:
                async with app.state.db.session_factory() as session:
                    await reminders.fire_due(session)
            except Exception:
                log.exception("reminder firing failed")
            try:
                async with app.state.db.session_factory() as session:
                    await calendar.fire_due(session)
            except Exception:
                log.exception("calendar alarm firing failed")
            try:
                async with app.state.db.session_factory() as session:
                    await tasks_service.fire_due(session)
            except Exception:
                log.exception("task due-date firing failed")
            try:
                async with app.state.db.session_factory() as session:
                    await recurring.run_due(session)
            except Exception:
                log.exception("recurring posting failed")
            try:
                async with app.state.db.session_factory() as session:
                    await recurring.remind_due(session)
            except Exception:
                log.exception("collection nudging failed")
            try:
                # docs/AI.md §15.3: one run per scheduled task and slot (the task loop runs it).
                async with app.state.db.session_factory() as session:
                    await ai_tasks.plan_due(session)
            except Exception:
                log.exception("AI task planning failed")
            try:
                async with app.state.db.session_factory() as session:
                    await task_deadlines.fire_notices(session)
            except Exception:
                log.exception("deadline notices failed")
            try:
                async with app.state.db.session_factory() as session:
                    await reservations.tick(session)
            except Exception:
                log.exception("reservation notices failed")
            try:
                async with app.state.db.session_factory() as session:
                    await lending_notices.tick(session)
            except Exception:
                log.exception("lending notices failed")
            try:
                async with app.state.db.session_factory() as session:
                    await notification_digest.send_due(session, app.state.push_planner)
            except Exception:
                log.exception("notification digests failed")


async def _feed_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """Channel feeds (docs/FEEDS.md §4, M97): fetches the feeds whose time has come. Its own loop:
    slow sites must not hold up reminders and scheduled posts."""
    settings: Settings = app.state.settings
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.feed_check_interval_seconds)
        except TimeoutError:
            try:
                await feeds_service.poll_due(
                    app.state.db.session_factory, settings=settings, fetch=app.state.feed_fetcher
                )
            except Exception:
                log.exception("feed polling failed")


async def _attendance_webhook_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """在室状況 (docs/PRESENCE.md §5.1, M140): sends the webhook deliveries whose time has come,
    again at once while there are more; woken by the planner or every
    ATTENDANCE_WEBHOOK_INTERVAL_SECONDS (retries after their backoff)."""
    settings: Settings = app.state.settings
    wake: asyncio.Event = app.state.attendance_wake
    while not stop.is_set():
        wake.clear()
        sent = 0
        try:
            sent = await attendance_webhooks.process_due(
                app.state.db.session_factory, settings, app.state.attendance_sender
            )
        except Exception:
            log.exception("attendance webhooks failed")
        if sent:
            continue
        waits = [asyncio.ensure_future(stop.wait()), asyncio.ensure_future(wake.wait())]
        try:
            await asyncio.wait(
                waits,
                timeout=settings.attendance_webhook_interval_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for waiter in waits:
                waiter.cancel()


async def _ai_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """AI runs (docs/AI.md §2.2-§2.3, M65): at most two at a time, again at once while there
    are more."""
    settings: Settings = app.state.settings
    while not stop.is_set():
        claimed = 0
        try:
            claimed = await ai_service.process_due(app.state.db, app.state.ai)
        except Exception:
            log.exception("AI worker failed")
        if claimed:
            continue
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.ai_worker_interval_seconds)
        except TimeoutError:
            continue


def _job_env(app: FastAPI) -> JobEnv:
    """M252 (docs/AI.md §18.3): what an AI job's tools need (the connector's, as in a request)."""
    return JobEnv(
        settings=app.state.settings,
        limiters=app.state.limiters,
        search_gate=getattr(app.state, "search_gate", None),
        blobs=getattr(app.state, "blobs", None),
        drive=getattr(app.state, "drive", None),
    )


async def _ai_task_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """Scheduled tasks of AI bots (docs/AI.md §15, M196): carries out the runs the scheduled loop
    planned (and the administrators' 今すぐ投稿 / 今すぐ試す), one at a time, again at once while
    there are more. Its own loop: the paper sources and the model take a minute, which must not
    hold up mention replies or reminders."""
    settings: Settings = app.state.settings
    while not stop.is_set():
        claimed = 0
        try:
            claimed = await ai_tasks.process_due(
                app.state.db, app.state.ai, app.state.paper_http, env=_job_env(app)
            )
        except Exception:
            log.exception("AI task loop failed")
        if claimed:
            continue
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.ai_task_interval_seconds)
        except TimeoutError:
            continue


async def _notion_sync_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """M212 (docs/NOTION_SYNC.md N11): the sync from Notion, on its schedule or 「今すぐ同期」
    (which wakes it), one run at a time. Its own loop: a run reads Notion for up to 30 min."""
    settings: Settings = app.state.settings
    runtime: notion_sync.NotionSyncRuntime = app.state.notion_sync
    while not stop.is_set():
        runtime.wake.clear()
        done = 0
        try:
            done = await notion_sync.process_due(
                app.state.db, app.state.provider_keys, app.state.blobs, settings, runtime
            )
        except Exception:
            log.exception("Notion sync loop failed")
        if done:
            continue
        waits = [asyncio.ensure_future(stop.wait()), asyncio.ensure_future(runtime.wake.wait())]
        try:
            await asyncio.wait(
                waits,
                timeout=settings.notion_sync_interval_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for waiter in waits:
                waiter.cancel()


async def _ai_typing_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """docs/AI.md §2.2: a bot working on a mention is shown as typing (volatile `typing` frames
    over the EventBus, every TYPING_INTERVAL seconds while its run is open). Apart from the AI
    worker, which waits for the model."""
    while not stop.is_set():
        try:
            await ai_bot_typing.publish_typing(app.state.db, app.state.bus)
        except Exception:
            log.exception("AI typing failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=ai_bot_typing.TYPING_INTERVAL)
        except TimeoutError:
            continue


async def _preview_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """Document previews (docs/PREVIEWS.md, M108): one at a time, again at once while there are
    more; woken by an upload (app.state.preview_wake) or every PREVIEW_WORKER_INTERVAL_SECONDS
    (retries after their backoff, leases that ran out)."""
    settings: Settings = app.state.settings
    wake: asyncio.Event = app.state.preview_wake
    while not stop.is_set():
        wake.clear()
        done = 0
        try:
            done = await previews.process_due(
                app.state.db, app.state.blobs, app.state.preview_converter, settings
            )
        except Exception:
            log.exception("preview worker failed")
        if done:
            continue
        waits = [asyncio.ensure_future(stop.wait()), asyncio.ensure_future(wake.wait())]
        try:
            await asyncio.wait(
                waits,
                timeout=settings.preview_worker_interval_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for waiter in waits:
                waiter.cancel()


async def _calls_loop(app: FastAPI, stop: asyncio.Event) -> None:
    """M130 (docs/CALLS.md §3.3): puts the calls right against LiveKit at start, every
    LIVEKIT_RECONCILE_INTERVAL_SECONDS while a call is open, and at once when woken (someone may
    have to be cut off a call). Ends nothing while LiveKit cannot be reached."""
    rt: calls_service.CallsRuntime = app.state.calls
    settings: Settings = app.state.settings
    while not stop.is_set():
        rt.wake.clear()
        try:
            async with app.state.db.session_factory() as session:
                await calls_service.reconcile(session, rt.gateway)
            rt.unreachable_since = None
        except calls_livekit.LiveKitUnavailable as exc:
            now = utcnow()
            if rt.unreachable_since is None:
                rt.unreachable_since = now
                log.info("LiveKit cannot be reached (calls are left as they are): %s", exc)
            elif now - rt.unreachable_since >= calls_service.UNREACHABLE_WARNING:
                log.warning("LiveKit has been unreachable since %s: %s", rt.unreachable_since, exc)
        except Exception:
            log.exception("call reconcile failed")
        waits = [asyncio.ensure_future(stop.wait()), asyncio.ensure_future(rt.wake.wait())]
        try:
            await asyncio.wait(
                waits,
                timeout=settings.livekit_reconcile_interval_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for waiter in waits:
                waiter.cancel()


async def _import_emoji_presets(app: FastAPI) -> None:
    """M102 (docs/EMOJI.md §8): the preset packs under EMOJI_PRESETS_DIR, once per start, in the
    background so that a large first import never delays readiness."""
    async with app.state.db.session_factory() as session:
        await emoji_presets.run_at_startup(session, app.state.settings, app.state.blobs)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    stop = asyncio.Event()
    tasks: list[asyncio.Task[None]] = []
    try:
        await app.state.blobs.ensure_bucket()
    except Exception:  # readiness reports the object store; uploads fail loudly until it is back
        log.exception("object store is not reachable at startup")
    try:
        async with app.state.db.session_factory() as session:
            await workspace.ensure(session)
    except Exception:  # readiness reports the database
        log.exception("could not read the workspace identity at startup")
    try:
        async with app.state.db.session_factory() as session:
            await canvases.ensure_builtin_templates(session)
    except Exception:
        log.exception("could not check the built-in canvas templates at startup")
    if settings.emoji_presets_dir:
        tasks.append(asyncio.create_task(_import_emoji_presets(app), name="emoji-presets"))
    if settings.run_background_tasks:
        tasks.append(asyncio.create_task(app.state.relay.run(stop), name="outbox-relay"))
        tasks.append(asyncio.create_task(_purge_loop(app, stop), name="outbox-purge"))
        tasks.append(asyncio.create_task(app.state.push_sender.run(stop), name="push-sender"))
        tasks.append(asyncio.create_task(_attachment_gc_loop(app, stop), name="attachment-gc"))
        tasks.append(asyncio.create_task(_presence_sweep_loop(app, stop), name="presence-sweep"))
        tasks.append(asyncio.create_task(_scheduled_send_loop(app, stop), name="scheduled-send"))
        tasks.append(asyncio.create_task(_ai_loop(app, stop), name="ai-worker"))
        tasks.append(asyncio.create_task(_ai_task_loop(app, stop), name="ai-tasks"))
        tasks.append(asyncio.create_task(_notion_sync_loop(app, stop), name="notion-sync"))
        tasks.append(asyncio.create_task(_ai_typing_loop(app, stop), name="ai-typing"))
        tasks.append(asyncio.create_task(_feed_loop(app, stop), name="feeds"))
        tasks.append(
            asyncio.create_task(_attendance_webhook_loop(app, stop), name="attendance-webhooks")
        )
        tasks.append(asyncio.create_task(_activity_loop(app, stop), name="activity"))
        if settings.previews_enabled:
            tasks.append(asyncio.create_task(_preview_loop(app, stop), name="previews"))
        tasks.append(asyncio.create_task(_drive_media_loop(app, stop), name="drive-media"))
        tasks.append(
            asyncio.create_task(_drive_housekeeping_loop(app, stop), name="drive-housekeeping")
        )
        if app.state.calls is not None:
            tasks.append(asyncio.create_task(_calls_loop(app, stop), name="calls"))
        if app.state.semantic.enabled:
            # Imported here: a server with semantic search off never loads numpy / onnxruntime.
            from app.modules.semantic import indexer as semantic_indexer

            tasks.append(
                asyncio.create_task(
                    semantic_indexer.run(app.state.db.session_factory, app.state.semantic, stop),
                    name="semantic-index",
                )
            )
    try:
        yield
    finally:
        stop.set()
        app.state.action_status.cancel()
        # M160: a completion cut off here stays `completing`; the housekeeping finishes it.
        tasks.extend(app.state.drive.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if settings.run_background_tasks:
            await _flush_activity(app)  # the last few minutes' notes
        await app.state.db.dispose()


def build_api_router() -> APIRouter:
    api = APIRouter(prefix=API_PREFIX)
    api.include_router(workspace_router)
    api.include_router(auth_router)
    api.include_router(sso_router)
    api.include_router(totp_router)
    api.include_router(push_relay_router)
    api.include_router(push_relay_public_router)  # docs/PUSH_RELAY.md §4
    api.include_router(apple_revoke_router)  # M218: the relay's Sign in with Apple revocation
    api.include_router(
        avatars_router
    )  # before users: /users/me/avatar must not read as /users/{id}
    api.include_router(moderation_router)
    api.include_router(users_router)
    api.include_router(admin_router)
    api.include_router(invites_router)
    api.include_router(channels_router)
    api.include_router(messages_router)
    api.include_router(calls_router)
    api.include_router(threads_router)
    api.include_router(bookmarks_router)
    api.include_router(times_feed_router)
    api.include_router(activity_router)
    api.include_router(favorites_router)
    api.include_router(dm_pins_router)
    api.include_router(dm_closes_router)
    api.include_router(sidebar_router)
    api.include_router(drafts_router)
    api.include_router(channel_links_router)
    api.include_router(canvases_router)
    api.include_router(wiki_router)
    api.include_router(wiki_db_router)
    api.include_router(wiki_comment_router)
    api.include_router(wiki_share_router)
    api.include_router(wiki_public_router)
    api.include_router(notion_sync_router)
    api.include_router(calendar_router)
    api.include_router(tasks_router)
    api.include_router(scheduled_router)
    api.include_router(reminders_router)
    api.include_router(recurring_router)
    api.include_router(feeds_router)
    api.include_router(reservations_router)
    api.include_router(lending_router)
    api.include_router(workflows_router)
    api.include_router(emoji_router)
    api.include_router(templates_router)
    api.include_router(groups_router)
    api.include_router(lab_router)
    api.include_router(attendance_router)
    api.include_router(actions_router)
    api.include_router(sites_router)
    api.include_router(webhooks_router)
    api.include_router(link_previews_router)
    api.include_router(attachments_router)
    api.include_router(drive_router)
    api.include_router(drive_album_router)
    api.include_router(drive_share_router)
    api.include_router(drive_public_router)
    api.include_router(search_router)
    api.include_router(semantic_router)
    api.include_router(ai_router)
    api.include_router(provider_keys_router)
    api.include_router(mcp_router)
    api.include_router(analytics_router)
    api.include_router(notifications_router)
    api.include_router(sync_router)
    api.include_router(realtime_router)
    return api


def create_app(settings: Settings | None = None) -> FastAPI:
    given = settings or get_settings()
    # A SECRET_KEY of the server's own (not development's throw-away one, _resolve_secret): keys
    # entered in the admin screen are encrypted with it (docs/AI.md §16), so only then.
    own_secret = len(given.secret_key) >= 32
    settings = _resolve_secret(given)
    configure_logging(settings.log_level, settings.log_json)

    app = FastAPI(
        title=f"{settings.app_name} API",
        version=API_VERSION,
        lifespan=lifespan,
        docs_url=f"{API_PREFIX}/docs",
        openapi_url=f"{API_PREFIX}/openapi.json",
        redoc_url=None,
    )
    app.state.settings = settings
    # SQL echo prints bound parameters (hashes, tokens): development only.
    echo_sql = settings.debug and settings.environment != "production"
    app.state.db = Database(
        settings.database_url,
        echo=echo_sql,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
    )
    # M19: how many searches may run at once in this process (search/service.py).
    app.state.search_gate = asyncio.Semaphore(settings.search_max_concurrent)
    # M204 (docs/SEMANTIC_SEARCH.md): nothing is loaded here; the lifespan starts the loader and
    # the indexing loop only when SEMANTIC_SEARCH_ENABLED.
    app.state.semantic = SemanticRuntime.from_settings(settings)
    # M24: who joins a new times (the owner's supervisors on the lab roster); channels does not
    # depend on lab, so the lookup is handed to its router here.
    app.state.times_followers = lab_service.supervisor_ids_for
    # M49: the last message of a member's conversations (ChannelOut.last_message); channels does
    # not depend on messages (the other way round), so its router gets the lookup here.
    app.state.last_messages = messages_service.last_messages
    # M80 (CANVAS.md §22): a box ticked on an item made a task moves that task; tasks depends on
    # canvases (not the other way round), so the canvas service gets the step here.
    canvases.set_task_ticks_handler(tasks_service.follow_canvas_ticks)
    # M120 (docs/WIKI.md §4.7): a wiki page's files are read by whoever can read the page; the
    # wiki depends on attachments, so the check is handed over here.
    attachments_service.set_page_access_check(wiki.can_read)
    # M160 (docs/DRIVE.md §4.1): a drive file's versions are read by whoever can read the item,
    # and its preview's progress is announced to the drive (the drive depends on attachments).
    attachments_service.set_drive_access_check(drive_access.can_read_item)
    # M167 (docs/LENDING.md §4.3): an equipment item's photo is read like the ledger.
    attachments_service.set_lending_access_check(lending_access.can_read_photo)
    previews.set_drive_change_hook(drive_events.media_changed_in_tx)
    # CF1 (docs/CHANNEL_FILES.md §5.2, §6): a posted file is also read through its message, and a
    # drive change that hides or shows it announces the message (the drive does not depend on
    # the messages); the month folders follow CHANNEL_FILES_TZ.
    attachments_service.set_posted_access_check(drive_posted.posted_readable)
    drive_posted.set_announcer(messages_service.announce_change_by_id_in_tx)
    drive_channel_files.set_timezone(settings.channel_files_tz)
    # M65: an AI bot without allow_private stays out of private channels and DMs; channels does
    # not depend on ai, so its router gets the check here.
    app.state.ai_private_guard = ai_service.check_private_allowed
    # M197 (docs/AI.md §16): the outside services' keys, from the server's secret files (they
    # win) or entered in 管理 → AI → API キー (encrypted with a key derived from SECRET_KEY; only
    # when the server has a SECRET_KEY of its own, not development's throw-away one).
    app.state.provider_keys = provider_keys.ProviderKeys(
        app.state.db,
        files={
            "anthropic": settings.ai_api_key_file,
            "openai": settings.ai_openai_api_key_file,
            "openalex": settings.papers_openalex_api_key_file,
            "ncbi": settings.papers_ncbi_api_key_file,
        },
        secret_key=settings.secret_key if own_secret else None,
    )
    app.state.provider_key_checker = ProviderKeyChecker()
    # M212 (docs/NOTION_SYNC.md): the sync from Notion reads with the `notion` token entered there;
    # what a check of it finds (the workspace's name, the pages shared) is kept with the sync's
    # settings (the importer depends on provider_keys, so the step is handed over here).
    provider_keys.set_key_hook("notion", notion_sync.remember_check)
    app.state.notion_sync = notion_sync.NotionSyncRuntime()
    # M65: the model provider, built on first use from the provider's key (docs/AI.md §2.4, §16).
    app.state.ai = AiRuntime(
        keys=app.state.provider_keys,
        monthly_budget_usd=settings.ai_monthly_budget_usd,
        user_daily_runs=settings.ai_user_daily_runs,
    )
    # M116 (docs/ANALYTICS.md §2): who used an app lately, noted in memory, written in batches.
    app.state.activity = analytics_activity.ActivityTracker(
        settings.activity_write_interval_seconds
    )
    # M130 (docs/CALLS.md): LiveKit, when LIVEKIT_* are all set (else in-app calls are off).
    livekit_config = calls_livekit.config_from_settings(settings)
    app.state.calls = (
        calls_service.CallsRuntime(
            config=livekit_config,
            gateway=calls_livekit.HttpLiveKitGateway(livekit_config),
            public_base_url=settings.public_base_url.strip().rstrip("/"),
        )
        if livekit_config is not None
        else None
    )
    workspace.set_in_app_calls_available(livekit_config is not None)
    app.state.limiters = {
        "login_ip": RateLimiter(settings.login_rate_limit_per_ip),
        "login_account": RateLimiter(settings.login_rate_limit_per_account),
        "invite": RateLimiter(settings.invite_rate_limit_per_ip),
        "ical": RateLimiter(settings.ical_rate_limit_per_ip),
        "sso": RateLimiter(settings.sso_rate_limit_per_ip),
        # M214 (docs/SIGN_IN.md §10.2): 「ログイン方法」's changes, per person.
        "sign_in_methods": RateLimiter(
            settings.sign_in_methods_rate_limit_per_hour / 60,
            burst=settings.sign_in_methods_rate_limit_per_hour,
        ),
        # M218 (§6.2): the relay's Sign in with Apple revocation, per IP and overall.
        "apple_revoke_ip": RateLimiter(settings.apple_revoke_rate_per_ip_per_minute),
        "apple_revoke_all": RateLimiter(
            settings.apple_revoke_rate_per_hour / 60, burst=settings.apple_revoke_rate_per_hour
        ),
        "webhook": RateLimiter(settings.webhook_rate_limit_per_hook),
        "upload": RateLimiter(settings.upload_rate_limit_per_user),
        "search": RateLimiter(settings.search_rate_limit_per_user),
        "link_preview": RateLimiter(settings.link_preview_rate_limit_per_user),
        "message_preview": RateLimiter(settings.message_preview_rate_limit_per_user),
        "message": RateLimiter(settings.message_rate_limit_per_user),
        "canvas_save": RateLimiter(settings.canvas_save_rate_limit_per_user),
        "ws_connect": RateLimiter(settings.ws_connect_rate_limit_per_ip),
        # PUSH_NOTIFICATIONS.md §15: 5 test notifications in a burst, then 1 per 2 minutes.
        "test_notification": RateLimiter(0.5, burst=5),
        # docs/MODERATION.md: reports per user (10 in a burst, then 1 a minute) and block changes.
        "report": RateLimiter(1, burst=10),
        "moderation": RateLimiter(30),
        # M119: POST /reports, 10 an hour per person.
        "general_report": RateLimiter(10 / 60, burst=10),
        # M130 (docs/CALLS.md §5.2): starting calls and getting tokens, per person per minute.
        "call_start": RateLimiter(settings.call_start_rate_limit_per_user),
        "call_join": RateLimiter(settings.call_join_rate_limit_per_user),
        # M140 (docs/PRESENCE.md §3, §6): changes from the app per person, from an integration per
        # integration (30 in a burst), and the admin's test sends (6 a minute).
        "attendance": RateLimiter(settings.attendance_rate_limit_per_user),
        "attendance_inbound": RateLimiter(
            settings.attendance_inbound_rate_limit_per_integration, burst=30
        ),
        "attendance_test": RateLimiter(6),
        # M143 (docs/ACTIONS.md §4): one press per person per button every few seconds, and the
        # admin's test sends (6 a minute).
        "action_invoke": RateLimiter(
            60 / max(settings.action_invoke_min_interval_seconds, 0.001), burst=1
        ),
        "action_test": RateLimiter(6),
        # M255 (docs/SITE_GATE.md §6): tickets per person, the gate's fetches per address.
        "site_ticket": RateLimiter(30),
        "site_gate_config": RateLimiter(60),
        # §12: a refresh of the buttons' state that skips the cache, per person.
        "action_status_refresh": RateLimiter(
            60 / max(settings.action_status_refresh_min_interval_seconds, 0.001), burst=1
        ),
        # M160 (docs/DRIVE.md §6.2): upload sessions and parts, per person per minute.
        "drive_upload": RateLimiter(settings.drive_upload_rate_limit_per_user),
        "drive_part": RateLimiter(settings.drive_part_rate_limit_per_user),
        # M163 (docs/DRIVE.md §9.4): the share links' public side and new links.
        **drive_public.limiters(settings),
        # M236 (docs/WIKI.md §34.25): Docs pages' public links: their pictures and files per
        # address, new links per person (the rest of their public side shares the drive's).
        **wiki_public.limiters(settings),
        # M195-1 (docs/MCP.md §6): tool calls per token, and bad tokens per client address.
        # M197 (docs/AI.md §16.4): 確かめる of the services' keys, per administrator per minute.
        "provider_key_check": RateLimiter(6),
        "mcp_call": RateLimiter(settings.mcp_rate_limit_per_token),
        "mcp_auth_failure": RateLimiter(settings.mcp_auth_failure_rate_limit_per_ip),
        # M195-2 (docs/MCP.md §11.7): the OAuth endpoints per client address.
        "mcp_oauth_authorize": RateLimiter(settings.mcp_oauth_authorize_rate_limit_per_ip),
        "mcp_oauth_token": RateLimiter(settings.mcp_oauth_token_rate_limit_per_ip),
        "mcp_oauth_register": RateLimiter(
            settings.mcp_oauth_register_rate_limit_per_ip_per_hour / 60,
            burst=settings.mcp_oauth_register_rate_limit_per_ip_per_hour,
        ),
    }
    # M48: Google sign-in when fully configured (docs/SSO.md §2), else None (the log says why).
    app.state.sso_google = build_google(settings)
    # M214 (docs/SIGN_IN.md §5.3): Apple's ID tokens, checked with Apple's keys (fetched on the
    # first sign-in; whether Apple is on comes from the settings, sso/config.py).
    app.state.sso_apple = AppleIdTokens()
    # M218 (§6.2): the relay's revocation talks to Apple through this (tests swap it).
    app.state.apple_revoker = AppleRevoker(settings)
    app.state.blobs = build_blobstore(settings)
    # M108 (docs/PREVIEWS.md): the converter of Office files (None: PREVIEW_CONVERTER_URL empty),
    # and the event an upload sets to wake the preview loop.
    app.state.preview_converter = previews.build_converter(settings)
    app.state.preview_wake = asyncio.Event()
    # M160 (docs/DRIVE.md §6): the drive's completions under way and its media loop's wake-up.
    app.state.drive = DriveRuntime(
        app.state.db.session_factory, preview_wake=app.state.preview_wake
    )
    # M163 (§9.2): the share links' resumed downloads that are not counted again.
    app.state.share_resumes = drive_public.ShareResumes()
    app.state.link_fetcher = build_fetcher(
        timeout_seconds=settings.link_preview_timeout_seconds,
        deadline_seconds=settings.link_preview_deadline_seconds,
        max_bytes=settings.link_preview_max_bytes,
        user_agent=settings.link_preview_user_agent,
    )
    # M195-2 (docs/MCP.md §11.3): OAuth clients' metadata documents (SSRF-checked; tests swap it).
    app.state.cimd_fetcher = build_cimd_fetcher(
        timeout_seconds=settings.mcp_oauth_cimd_timeout_seconds
    )
    # M255 (docs/SITE_GATE.md §7): the feeds of sites behind the gate are fetched with its header.
    app.state.site_feed_signer = SiteFeedSigner(app.state.db.session_factory, settings.secret_key)
    app.state.feed_fetcher = build_feed_fetcher(
        timeout_seconds=settings.feed_timeout_seconds,
        deadline_seconds=settings.feed_deadline_seconds,
        max_bytes=settings.feed_max_bytes,
        user_agent=settings.feed_user_agent,
        hop_headers=app.state.site_feed_signer,
    )
    # M196 (docs/AI.md §15.4): the paper sources of the AI bots' scheduled tasks (fixed public
    # services, spaced per host); the journal feeds an administrator lists go through the feed
    # fetcher's SSRF guard. Tests swap it.
    app.state.paper_http = PaperHttp(
        user_agent=settings.papers_user_agent,
        contact_email=settings.papers_contact_email,
        keys=app.state.provider_keys,
        feed_fetch=app.state.feed_fetcher,
    )
    # M140 (docs/PRESENCE.md §5): the webhook sender (SSRF-checked) and the event that wakes it.
    app.state.attendance_sender = attendance_webhooks.build_sender(settings)
    app.state.attendance_wake = asyncio.Event()
    # M143 (docs/ACTIONS.md §5): the relay sender (SSRF-checked, bounded, never retried).
    app.state.action_poster = actions_service.build_poster(settings)
    # §12: the last state per status button (per process) and the re-reads after presses.
    app.state.action_status = actions_status.StatusCache()
    app.state.bus = InMemoryEventBus()
    app.state.hub = RealtimeHub(
        queue_size=settings.ws_send_queue_size, away_seconds=settings.presence_away_seconds
    )
    app.state.bus.subscribe(app.state.hub.on_event)
    app.state.push_providers = build_providers(settings)
    app.state.push_relay_limiter = PushRelayLimiter()  # docs/PUSH_RELAY.md
    app.state.push_relay_public = PublicRelay(settings)  # §4
    app.state.push_sender = PushSender(
        app.state.db,
        app.state.push_providers,
        poll_interval=settings.push_poll_interval_seconds,
        batch_size=settings.push_batch_size,
        concurrency=settings.push_concurrency,
        lease_seconds=settings.push_lease_seconds,
        merge_seconds=settings.push_relay_public_merge_seconds,
    )
    planner = PushPlanner(
        settings,
        is_active=lambda user_id: app.state.hub.is_active(
            user_id, settings.push_active_window_seconds
        ),
    )
    # M192: the scheduled loop plans the summaries after a pause with it (§18).
    app.state.push_planner = planner
    app.state.relay = OutboxRelay(
        app.state.db,
        app.state.bus,
        # M120: the wiki's audience `page` (who can read it when sent), then the channels'.
        # M143: `action` (who may press a button of a status button's group).
        # M160: `drive` (who can read a drive location when sent).
        drive_events.audience_resolver(
            actions_status.audience_resolver(
                wiki_events.audience_resolver(channels_service.resolve_event_audience)
            )
        ),
        handlers=[
            planner,
            calendar.CalendarLeaveHandler(),
            tasks_service.TaskLeaveHandler(),
            tasks_service.TaskSourceHandler(),
            ai_service.AiMentionHandler(app.state.ai),
            # M140: a change of someone's 在室状況 becomes the webhook deliveries.
            attendance_webhooks.AttendanceWebhookPlanner(
                settings.workspace_display_name, wake=app.state.attendance_wake.set
            ),
            # M130: an archive, a removal, a deactivation or a block wakes the calls' reconcile.
            *([calls_service.CallsWakeHandler(app.state.calls)] if app.state.calls else []),
        ],
        listen_dsn=asyncpg_dsn(settings.database_url),
        poll_interval=settings.outbox_poll_interval_seconds,
        batch_size=settings.outbox_batch_size,
        max_attempts=settings.outbox_max_attempts,
    )

    # M163 (docs/DRIVE.md §9.1): noindex, no-referrer, nosniff, no framing, no-store on every
    # answer of the share links' public API (errors too).
    app.add_middleware(drive_public.ShareHeadersMiddleware)
    app.add_middleware(RequestContextMiddleware)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            # X-Requested-With: the desktop sends it with every refresh (the browser build needs it
            # for the cookie session, M12j); without it the WebView's preflight fails and the app
            # can never renew its token. Cookies stay out (allow_credentials=False).
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Accept",
                "X-Request-ID",
                "X-Requested-With",
                # M160 (docs/DRIVE.md §6, §7.1): a drive part's SHA-256, resumed downloads.
                "X-Content-SHA256",
                "Range",
                "If-Range",
            ],
            expose_headers=[
                "X-Request-ID",
                "Retry-After",
                "Content-Range",
                "Accept-Ranges",
                "ETag",
                "Content-Disposition",
            ],
            allow_credentials=False,
            # M193: how long the desktop app's WebView may keep a preflight answer (per URL), so a
            # picture or a request asked again skips the extra round trip on a slow line. Chromium
            # (WebView2 on Windows) keeps one at most 2 hours, WebKit (macOS) at most 10 minutes.
            # A header added to allow_headers later is safe: one missing from a kept answer is
            # asked for anew.
            max_age=7200,
        )
    install_error_handlers(app)
    app.include_router(health_router)
    app.include_router(pages_router)
    # M195-1 (docs/MCP.md): the MCP endpoint, /mcp (outside /api/v1: what AI clients are given).
    app.include_router(mcp_endpoint_router)
    # M195-2: OAuth for it (/.well-known/oauth-*, /oauth/*).
    app.include_router(mcp_oauth_router)
    app.include_router(build_api_router())
    return app
