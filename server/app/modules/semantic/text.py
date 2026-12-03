"""What of a message is embedded (docs/SEMANTIC_SEARCH.md §1 D7): its body with mentions read as
names, as the AI reads it (docs/AI.md §13.3); nothing shorter than MIN_CHARS."""

import re
import uuid
from collections.abc import Callable, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.groups import service as groups
from app.modules.messages.mentions import (
    MENTION_ALL,
    MENTION_GROUP,
    MENTION_USER,
    extract_group_mentions,
)
from app.modules.users import service as users

# Shorter texts (「了解です」「👍」) say too little to be found by meaning.
MIN_CHARS = 6


def render(body: str, names: dict[uuid.UUID, str]) -> str:
    def named(fallback: str) -> Callable[[re.Match[str]], str]:
        def name_of(match: re.Match[str]) -> str:
            try:
                name = names.get(uuid.UUID(match.group(1)))
            except ValueError:
                name = None
            return "@" + (name or fallback)

        return name_of

    text = MENTION_GROUP.sub(named("グループ"), body)
    text = MENTION_USER.sub(named("メンバー"), text)
    return MENTION_ALL.sub(lambda m: "@" + m.group(1), text).strip()


async def mention_names(db: AsyncSession, bodies: Sequence[str]) -> dict[uuid.UUID, str]:
    """Display names of the people and groups the bodies mention."""
    user_ids = {uuid.UUID(raw) for body in bodies for raw in MENTION_USER.findall(body)}
    group_ids = list({g for body in bodies for g in extract_group_mentions(body)})
    names = {uid: u.display_name for uid, u in (await users.get_users(db, list(user_ids))).items()}
    if group_ids:
        names.update(await groups.names_for(db, group_ids))
    return names
