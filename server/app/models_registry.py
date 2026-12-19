"""Imports every module's models so that ``Base.metadata`` is complete (used by Alembic)."""

from app.core.base import Base
from app.events import models as _event_models
from app.modules.actions import models as _actions_models
from app.modules.activity import models as _activity_models
from app.modules.ai import models as _ai_models
from app.modules.analytics import models as _analytics_models
from app.modules.attendance import models as _attendance_models
from app.modules.auth import models as _auth_models
from app.modules.calendar import models as _calendar_models
from app.modules.calls import models as _call_models
from app.modules.canvases import models as _canvas_models
from app.modules.channel_links import models as _channel_link_models
from app.modules.channels import models as _channel_models
from app.modules.dm_closes import models as _dm_close_models
from app.modules.dm_pins import models as _dm_pin_models
from app.modules.drafts import models as _draft_models
from app.modules.drive import models as _drive_models
from app.modules.emoji import models as _emoji_models
from app.modules.feeds import models as _feed_models
from app.modules.groups import models as _group_models
from app.modules.importer import models as _import_models
from app.modules.invites import models as _invite_models
from app.modules.lending import models as _lending_models
from app.modules.mcp import models as _mcp_models
from app.modules.messages import models as _message_models
from app.modules.moderation import models as _moderation_models
from app.modules.notifications import models as _notification_models
from app.modules.provider_keys import models as _provider_key_models
from app.modules.recurring import models as _recurring_models
from app.modules.reservations import models as _reservation_models
from app.modules.semantic import models as _semantic_models
from app.modules.sidebar import models as _sidebar_models
from app.modules.sites import models as _site_models
from app.modules.sso import models as _sso_models
from app.modules.tasks import models as _task_models
from app.modules.totp import models as _totp_models
from app.modules.users import models as _user_models
from app.modules.webhooks import models as _webhook_models
from app.modules.wiki import models as _wiki_models
from app.modules.workflows import models as _workflow_models
from app.modules.workspace import models as _workspace_models

__all__ = [
    "Base",
    "_actions_models",
    "_activity_models",
    "_ai_models",
    "_analytics_models",
    "_attendance_models",
    "_auth_models",
    "_calendar_models",
    "_call_models",
    "_canvas_models",
    "_channel_link_models",
    "_channel_models",
    "_dm_close_models",
    "_dm_pin_models",
    "_draft_models",
    "_drive_models",
    "_emoji_models",
    "_event_models",
    "_feed_models",
    "_group_models",
    "_import_models",
    "_invite_models",
    "_lending_models",
    "_mcp_models",
    "_message_models",
    "_moderation_models",
    "_notification_models",
    "_provider_key_models",
    "_recurring_models",
    "_reservation_models",
    "_semantic_models",
    "_sidebar_models",
    "_site_models",
    "_sso_models",
    "_task_models",
    "_totp_models",
    "_user_models",
    "_webhook_models",
    "_wiki_models",
    "_workflow_models",
    "_workspace_models",
]
