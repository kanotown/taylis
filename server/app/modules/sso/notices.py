"""The person's notices about their sign-in methods (M214, docs/SIGN_IN.md §5.7 「本人への知らせ」).

A DM from the moderation bot (MODERATION.md §5), in the person's language, after the change was
committed: someone who stole a session and linked their own Google / Apple account is noticed by
the person it belongs to. A notice that cannot be sent is logged; the change stays.

Only fixed words name where it happened (the platform), never the device name the app sent: that
is text whoever holds the session chose, and the notice must not carry their words.
"""

import logging
import uuid
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app import i18n
from app.modules.channels import service as channels
from app.modules.messages import service as messages
from app.modules.messages.schemas import MessageCreate
from app.modules.moderation import service as moderation
from app.modules.users import service as users

log = logging.getLogger("app.sso")

PLATFORMS = ("ios", "android", "desktop", "web")


def _address(email: str | None) -> str:
    """An address as an inline code span: no mention, link or emphasis can come out of it."""
    return f"`{(email or '').replace('`', '')}`"


def method_label(provider: str, email: str | None, is_private_email: bool, locale: str) -> str:
    if provider == "password":
        return i18n.t("sign_in.method.password", locale)
    if provider == "apple":
        if is_private_email:
            return i18n.t("sign_in.method.apple_private", locale)
        if not email:
            return "Apple"
        return i18n.t("sign_in.method.apple", locale, email=_address(email))
    if not email:
        return "Google"
    return i18n.t("sign_in.method.google", locale, email=_address(email))


# One sign-in method of a list (M242's notice): (provider or "password", email, is_private_email).
MethodRef = tuple[str, str | None, bool]


def method_list_label(methods: Sequence[MethodRef], locale: str) -> str:
    separator = i18n.t("sign_in.method.sep", locale)
    return separator.join(method_label(p, e, private, locale) for p, e, private in methods)


def platform_label(platform: str | None, locale: str) -> str:
    return i18n.t(f"sign_in.platform.{platform if platform in PLATFORMS else 'web'}", locale)


async def send(
    db: AsyncSession,
    user_id: uuid.UUID,
    key: str,
    *,
    provider: str | None = None,
    email: str | None = None,
    is_private_email: bool = False,
    platform: str | None = None,
    methods: str | None = None,
    source: str | None = None,
    method_list: Sequence[MethodRef] | None = None,
) -> bool:
    """A DM from the moderation bot to one person (after the caller's commit). `key` names the
    text (sign_in.notice.<key>, or sign_in.reminder); never raises. `source` and `method_list`
    (M242, "merged"): the username of the account merged into theirs and the sign-in methods it
    brought."""
    try:
        person = await users.get_user(db, user_id)
        if person is None or not person.is_active or person.role == "bot":
            return False
        bot = await moderation.moderation_bot(db, person.id)
        if bot is None:
            return False
        locale = await i18n.text_locale(db, person)
        params: dict[str, object] = {}
        if provider is not None:
            params["method"] = method_label(provider, email, is_private_email, locale)
        if platform is not None:
            params["platform"] = platform_label(platform, locale)
        if methods is not None:
            params["methods"] = i18n.t(f"sign_in.reminder.{methods}", locale)
        if method_list is not None:
            params["method"] = method_list_label(method_list, locale)
        if source is not None:
            params["source"] = source
        text_key = "sign_in.reminder" if key == "reminder" else f"sign_in.notice.{key}"
        text = i18n.t(text_key, locale, **params)
        dm, _ = await channels.get_or_create_dm(db, bot, [person])
        await messages.create_message(
            db,
            bot,
            dm.id,
            MessageCreate(client_msg_id=uuid.uuid4(), body=text),
            advance_read=False,
            mentions=False,
        )
        return True
    except Exception:
        await db.rollback()
        log.exception("sign-in notice %s to %s failed", key, user_id)
        return False
