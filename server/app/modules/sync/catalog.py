"""Catalog of WebSocket events for ``openapi/ws-events.json`` (SYNC_PROTOCOL.md §6)."""

from typing import Any

from pydantic import BaseModel, TypeAdapter

from app.modules.actions import events as actions_events
from app.modules.activity import events as activity_events
from app.modules.ai import events as ai_events
from app.modules.attendance import events as attendance_events
from app.modules.auth import events as auth_events
from app.modules.bookmarks import events as bookmark_events
from app.modules.calendar import events as calendar_events
from app.modules.calls import events as call_events
from app.modules.canvases import events as canvas_events
from app.modules.channel_links import events as channel_link_events
from app.modules.channels import events as channel_events
from app.modules.dm_closes import events as dm_close_events
from app.modules.dm_pins import events as dm_pin_events
from app.modules.drafts import events as draft_events
from app.modules.drive import events as drive_events
from app.modules.emoji import events as emoji_events
from app.modules.favorites import events as favorite_events
from app.modules.groups import events as group_events
from app.modules.lab import events as lab_events
from app.modules.lending import events as lending_events
from app.modules.messages import events as message_events
from app.modules.moderation import events as moderation_events
from app.modules.notifications import events as notification_events
from app.modules.reads import events as read_events
from app.modules.reminders import events as reminder_events
from app.modules.reservations import events as reservation_events
from app.modules.scheduled import events as scheduled_events
from app.modules.sidebar import events as sidebar_events
from app.modules.tasks import events as task_events
from app.modules.templates import events as template_events
from app.modules.threads import events as thread_events
from app.modules.users import events as user_events
from app.modules.wiki import events as wiki_events
from app.modules.workspace import events as workspace_events
from app.realtime.protocol import (
    CLOSE_AUTH_FAILED,
    CLOSE_RECONNECT,
    CLOSE_SESSION_REVOKED,
    ClientFrame,
    ServerFrame,
)

EVENT_CATALOG: dict[str, tuple[type[BaseModel], str, bool]] = {
    # event name: (data model, audience, consumes a channel seq)
    message_events.MESSAGE_CREATED: (message_events.MessageCreatedData, "channel", True),
    message_events.MESSAGE_UPDATED: (message_events.MessageUpdatedData, "channel", True),
    message_events.MESSAGE_DELETED: (message_events.MessageDeletedData, "channel", True),
    # M130 (docs/CALLS.md §5.3): a call's state, without a seq.
    call_events.CALL_STARTED: (call_events.CallEventData, "channel", False),
    call_events.CALL_UPDATED: (call_events.CallEventData, "channel", False),
    call_events.CALL_ENDED: (call_events.CallEventData, "channel", False),
    channel_events.CHANNEL_CREATED: (
        channel_events.ChannelEventData,
        "channel (public: all)",
        False,
    ),
    channel_events.CHANNEL_UPDATED: (channel_events.ChannelEventData, "channel", False),
    channel_events.CHANNEL_ARCHIVED: (channel_events.ChannelArchivedData, "channel", False),
    channel_events.CHANNEL_MEMBER_ADDED: (channel_events.ChannelMemberData, "channel", False),
    channel_events.CHANNEL_MEMBER_REMOVED: (
        channel_events.ChannelMemberData,
        "channel + user",
        False,
    ),
    channel_events.CHANNEL_MEMBER_UPDATED: (
        channel_events.ChannelMemberRoleData,
        "channel",
        False,
    ),
    user_events.USER_CREATED: (user_events.UserEventData, "all", False),
    user_events.USER_UPDATED: (user_events.UserEventData, "all", False),
    user_events.USER_DEACTIVATED: (user_events.UserEventData, "all", False),
    auth_events.SESSION_REVOKED: (auth_events.SessionRevokedData, "session", False),
    read_events.READ_UPDATED: (read_events.ReadUpdatedData, "user", False),
    thread_events.THREAD_UPDATED: (thread_events.ThreadUpdatedData, "user", False),
    thread_events.THREADS_READ_ALL: (thread_events.ThreadsReadAllData, "user", False),
    bookmark_events.BOOKMARK_UPDATED: (bookmark_events.BookmarkUpdatedData, "user", False),
    activity_events.ACTIVITY_READ: (activity_events.ActivityReadData, "user", False),
    activity_events.ACTIVITY_ITEMS_READ: (
        activity_events.ActivityItemsReadData,
        "user",
        False,
    ),
    activity_events.ACTIVITY_UPDATED: (activity_events.ActivityUpdatedData, "user", False),
    activity_events.REACTION_ADDED: (activity_events.ReactionAddedData, "user", False),
    favorite_events.FAVORITE_UPDATED: (favorite_events.FavoriteUpdatedData, "user", False),
    dm_pin_events.DM_PIN_UPDATED: (dm_pin_events.DmPinUpdatedData, "user", False),
    dm_close_events.DM_CLOSE_UPDATED: (dm_close_events.DmCloseUpdatedData, "user", False),
    moderation_events.BLOCK_UPDATED: (moderation_events.BlockUpdatedData, "user", False),
    sidebar_events.SIDEBAR_UPDATED: (sidebar_events.SidebarUpdatedData, "user", False),
    draft_events.DRAFT_UPDATED: (draft_events.DraftUpdatedData, "user", False),
    channel_link_events.CHANNEL_LINKS_UPDATED: (
        channel_link_events.ChannelLinksUpdatedData,
        "channel",
        False,
    ),
    canvas_events.CANVAS_CREATED: (canvas_events.CanvasCreatedData, "channel", False),
    canvas_events.CANVAS_UPDATED: (canvas_events.CanvasUpdatedData, "channel", False),
    canvas_events.CANVAS_DELETED: (canvas_events.CanvasDeletedData, "channel", False),
    canvas_events.CANVAS_MENTIONED: (canvas_events.CanvasMentionedData, "user", False),
    # M120 (docs/WIKI.md §10, SYNC_PROTOCOL.md §17).
    wiki_events.WIKI_CHANGED: (wiki_events.WikiChangedData, "all", False),
    wiki_events.WIKI_PAGE_UPDATED: (
        wiki_events.WikiPageUpdatedData,
        "page (who can read it when sent)",
        False,
    ),
    wiki_events.WIKI_MENTIONED: (wiki_events.WikiMentionedData, "user (a reader)", False),
    wiki_events.WIKI_SHARED: (wiki_events.WikiSharedData, "user (a reader)", False),
    # M123 (docs/WIKI.md §5, SYNC_PROTOCOL.md §17).
    wiki_events.WIKI_ROWS_CHANGED: (
        wiki_events.WikiRowsChangedData,
        "page (who can read the database when sent)",
        False,
    ),
    # M157 (docs/WIKI.md §33): my 「お気に入り」 changed; read GET /wiki/favorites again.
    wiki_events.WIKI_FAVORITES_UPDATED: (wiki_events.WikiFavoritesUpdatedData, "user", False),
    # M226 (docs/WIKI.md §34.11): a page's comments changed; a comment for me.
    wiki_events.WIKI_COMMENTS_CHANGED: (
        wiki_events.WikiCommentsChangedData,
        "page (who can read it when sent)",
        False,
    ),
    wiki_events.WIKI_COMMENTED: (wiki_events.WikiCommentedData, "user (a reader)", False),
    # M228 (docs/WIKI.md §34.19): my follow of a page changed; a page I follow was saved.
    wiki_events.WIKI_FOLLOW_UPDATED: (wiki_events.WikiFollowUpdatedData, "user", False),
    wiki_events.WIKI_EDITED: (wiki_events.WikiEditedData, "user (a reader)", False),
    # M160 (docs/DRIVE.md §14, SYNC_PROTOCOL.md §18): re-read the folders, no names.
    drive_events.DRIVE_CHANGED: (
        drive_events.DriveChangedData,
        "drive (who can read the location when sent)",
        False,
    ),
    drive_events.DRIVE_UPLOAD_UPDATED: (
        drive_events.DriveUploadUpdatedData,
        "user (the uploader)",
        False,
    ),
    # M162 (docs/DRIVE.md §14): a location's quota changed; only its id travels.
    drive_events.DRIVE_LOCATION_UPDATED: (
        drive_events.DriveLocationUpdatedData,
        "drive (who can read the location when sent)",
        False,
    ),
    calendar_events.CALENDAR_EVENT_UPDATED: (
        calendar_events.CalendarEventUpdatedData,
        "channel (a personal event: user)",
        False,
    ),
    calendar_events.CALENDAR_EVENT_DELETED: (
        calendar_events.CalendarEventDeletedData,
        "channel (a personal event: user)",
        False,
    ),
    calendar_events.CALENDAR_ALARM_UPDATED: (
        calendar_events.CalendarAlarmUpdatedData,
        "user",
        False,
    ),
    task_events.TASK_UPDATED: (
        task_events.TaskUpdatedData,
        "channel (a personal task: user)",
        False,
    ),
    task_events.TASK_DELETED: (
        task_events.TaskDeletedData,
        "channel (a personal task: user)",
        False,
    ),
    task_events.TASK_ASSIGNED: (task_events.TaskAssignedData, "user", False),
    task_events.TASK_DUE: (task_events.TaskDueData, "user", False),
    task_events.TASK_REVIEW_DONE: (task_events.TaskReviewDoneData, "user", False),
    task_events.TASK_COLUMNS_UPDATED: (task_events.TaskColumnsUpdatedData, "channel", False),
    reservation_events.RESERVATION_UPDATED: (
        reservation_events.ReservationUpdatedData,
        "all",
        False,
    ),
    reservation_events.RESERVATION_NOTICE: (
        reservation_events.ReservationNoticeData,
        "user",
        False,
    ),
    # M167 (docs/LENDING.md §9): the 備品 ledger changed; re-read it. No content.
    lending_events.LENDING_UPDATED: (lending_events.LendingUpdatedData, "all", False),
    # M169 (docs/LENDING.md §8, §9): a new equipment notice for me (the activity badge, a banner).
    lending_events.LENDING_NOTICE: (lending_events.LendingNoticeData, "user", False),
    scheduled_events.SCHEDULED_UPDATED: (scheduled_events.ScheduledUpdatedData, "user", False),
    reminder_events.REMINDER_UPDATED: (reminder_events.ReminderUpdatedData, "user", False),
    # M233 (docs/WIKI.md §34.24): a reminder about a date mention on a page (the same payload;
    # message_id / channel_id null, page_id and mention set). Its own type: the clients before
    # M233 read reminder.updated's message_id as always there.
    reminder_events.PAGE_REMINDER_UPDATED: (reminder_events.ReminderUpdatedData, "user", False),
    emoji_events.EMOJI_UPDATED: (emoji_events.EmojiUpdatedData, "all", False),
    emoji_events.EMOJI_PACK_UPDATED: (emoji_events.EmojiPackUpdatedData, "all", False),
    template_events.TEMPLATE_UPDATED: (
        template_events.TemplateUpdatedData,
        "all (a personal template: user)",
        False,
    ),
    group_events.GROUP_UPDATED: (group_events.GroupUpdatedData, "all", False),
    lab_events.ROSTER_UPDATED: (lab_events.RosterUpdatedData, "all", False),
    # M140 (docs/PRESENCE.md §4): the 在室状況 board, not for guests.
    attendance_events.ATTENDANCE_UPDATED: (
        attendance_events.AttendanceUpdatedData,
        "all (not guests)",
        False,
    ),
    # M240 (§12.3): a person's home place changed: to that person's devices only.
    attendance_events.ATTENDANCE_CONFIG_UPDATED: (
        attendance_events.AttendanceConfigUpdatedData,
        "all (not guests; my home place: user)",
        False,
    ),
    # M143 (docs/ACTIONS.md §8): the 操作ボタン changed; GET /actions again. Not for guests.
    actions_events.ACTIONS_UPDATED: (
        actions_events.ActionsUpdatedData,
        "all (not guests)",
        False,
    ),
    # §12: a group's state, to whoever may press something in the group.
    actions_events.ACTIONS_STATUS_UPDATED: (
        actions_events.ActionStatusUpdatedData,
        "users who may press a button of the group",
        False,
    ),
    notification_events.NOTIFICATION_PREFERENCE_UPDATED: (
        notification_events.NotificationPreferenceUpdatedData,
        "user",
        False,
    ),
    notification_events.NOTIFICATION_TEST: (
        notification_events.NotificationTestData,
        "user",
        False,
    ),
    ai_events.AI_RUN_UPDATED: (ai_events.AiRunUpdatedData, "user (the requester)", False),
    # docs/AI.md §5: a bot or a key changed; GET /ai/status again.
    ai_events.AI_STATUS_UPDATED: (ai_events.AiStatusUpdatedData, "all", False),
    workspace_events.WORKSPACE_SETTINGS_UPDATED: (
        workspace_events.WorkspaceSettingsUpdatedData,
        "all",
        False,
    ),
}


def ws_events_document() -> dict[str, Any]:
    return {
        "frames": {
            "client": TypeAdapter(ClientFrame).json_schema(mode="validation"),
            "server": TypeAdapter(ServerFrame).json_schema(mode="serialization"),
        },
        "events": {
            name: {
                "audience": audience,
                "consumes_seq": consumes_seq,
                "data": model.model_json_schema(mode="serialization"),
            }
            for name, (model, audience, consumes_seq) in EVENT_CATALOG.items()
        },
        "close_codes": {
            "reconnect": CLOSE_RECONNECT,
            "auth_failed": CLOSE_AUTH_FAILED,
            "session_revoked": CLOSE_SESSION_REVOKED,
        },
    }
