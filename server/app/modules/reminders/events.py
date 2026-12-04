"""Events emitted by the reminders module (SYNC_PROTOCOL.md §6): audience user, no seq.

M233: a page's reminder goes out as wiki.reminder.updated (the same payload): the clients before
M233 decode reminder.updated's `message_id` and `channel_id` as always there, so they never get
one without them (they ignore an event type they do not know).
"""

from app.modules.reminders.schemas import ReminderUpdatedData

REMINDER_UPDATED = "reminder.updated"
PAGE_REMINDER_UPDATED = "wiki.reminder.updated"

__all__ = ["PAGE_REMINDER_UPDATED", "REMINDER_UPDATED", "ReminderUpdatedData"]
