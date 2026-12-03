"""Who is on which Docs page right now (M157, docs/WIKI.md §33): process-local, volatile.

The frames are relayed as they come (router.py); this only remembers the last state of each
connection on each page for 45 s, so a connection that comes to a page is told at once who else is
there (instead of waiting up to 20 s for their next refresh). Several processes would need Redis,
like the rest of the presence (ARCHITECTURE.md §7).
"""

import time
import uuid
from dataclasses import dataclass

TTL_SECONDS = 45.0
# A page's entries beyond this are not kept (the oldest goes): a bound for a busy page.
MAX_PER_PAGE = 200


@dataclass
class _Entry:
    user_id: uuid.UUID
    state: str
    at: float


class PagePresence:
    def __init__(self, ttl: float = TTL_SECONDS) -> None:
        self.ttl = ttl
        self._pages: dict[uuid.UUID, dict[str, _Entry]] = {}

    def note(
        self,
        page_id: uuid.UUID,
        conn_id: str,
        user_id: uuid.UUID,
        state: str,
        now: float | None = None,
    ) -> None:
        """A connection's state on a page (`left` forgets it)."""
        now = time.monotonic() if now is None else now
        entries = self._pages.setdefault(page_id, {})
        if state == "left":
            entries.pop(conn_id, None)
        else:
            entries[conn_id] = _Entry(user_id, state, now)
            if len(entries) > MAX_PER_PAGE:
                oldest = min(entries, key=lambda c: entries[c].at)
                del entries[oldest]
        self._prune(page_id, now)

    def others(
        self, page_id: uuid.UUID, user_id: uuid.UUID, now: float | None = None
    ) -> list[tuple[uuid.UUID, str]]:
        """The other people on the page now, once each (editing wins over viewing)."""
        now = time.monotonic() if now is None else now
        self._prune(page_id, now)
        people: dict[uuid.UUID, str] = {}
        for entry in self._pages.get(page_id, {}).values():
            if entry.user_id == user_id:
                continue
            if people.get(entry.user_id) != "editing":
                people[entry.user_id] = entry.state
        return sorted(people.items(), key=lambda p: str(p[0]))

    def _prune(self, page_id: uuid.UUID, now: float) -> None:
        entries = self._pages.get(page_id)
        if entries is None:
            return
        for conn_id in [c for c, e in entries.items() if now - e.at >= self.ttl]:
            del entries[conn_id]
        if not entries:
            del self._pages[page_id]
