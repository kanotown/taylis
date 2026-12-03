"""Events emitted by the ai module (SYNC_PROTOCOL.md §6, docs/AI.md §5): no seq.

ai.run_updated goes to the person who asked for a summary (all their devices) whenever its state
changes (running, done, failed). Mention runs emit nothing: their reply is an ordinary message.
Minutes (docs/RECORDING.md) emit running, then done once the bot's reply is in the thread, or
failed.

ai.status_updated goes to everyone when an administrator adds, changes or deletes a bot, or enters
or removes a provider's key: open apps read GET /ai/status again instead of waiting for their next
connection (a month's budget running out is not announced: the targets say ai_budget_exceeded)."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.events.outbox import write_outbox
from app.modules.ai.schemas import AiRunUpdatedData, AiStatusUpdatedData

AI_RUN_UPDATED = "ai.run_updated"
AI_STATUS_UPDATED = "ai.status_updated"


async def emit_status_updated(db: AsyncSession) -> None:
    """ai.status_updated to everyone, in the transaction that changes a bot or a key (here so
    that provider_keys need not import the ai service)."""
    await write_outbox(
        db,
        event_type=AI_STATUS_UPDATED,
        audience_type="all",
        payload=AiStatusUpdatedData().model_dump(mode="json"),
    )


__all__ = [
    "AI_RUN_UPDATED",
    "AI_STATUS_UPDATED",
    "AiRunUpdatedData",
    "AiStatusUpdatedData",
    "emit_status_updated",
]
