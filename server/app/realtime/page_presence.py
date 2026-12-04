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


Caret = tuple[int, int]


@dataclass
class _Entry:
    user_id: uuid.UUID
    state: str
    at: float
    # M228: where an editor's caret is (line, column), or None.
    caret: Caret | None = None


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
        caret: Caret | None = None,
    ) -> None:
        """A connection's state on a page (`left` forgets it) and, editing, its caret."""
        now = time.monotonic() if now is None else now
        entries = self._pages.setdefault(page_id, {})
        if state == "left":
            entries.pop(conn_id, None)
        else:
            entries[conn_id] = _Entry(user_id, state, now, caret if state == "editing" else None)
            if len(entries) > MAX_PER_PAGE:
                oldest = min(entries, key=lambda c: entries[c].at)
                del entries[oldest]
        self._prune(page_id, now)

    def others(
        self, page_id: uuid.UUID, user_id: uuid.UUID, now: float | None = None
    ) -> list[tuple[uuid.UUID, str, Caret | None]]:
        """The other people on the page now, once each (editing wins over viewing; the newest
        editing connection's caret)."""
        now = time.monotonic() if now is None else now
        self._prune(page_id, now)
        people: dict[uuid.UUID, _Entry] = {}
        for entry in self._pages.get(page_id, {}).values():
            if entry.user_id == user_id:
                continue
            seen = people.get(entry.user_id)
            if (
                seen is None
                or (seen.state != "editing" and entry.state == "editing")
                or (seen.state == entry.state and entry.at > seen.at)
            ):
                people[entry.user_id] = entry
        return sorted(
            ((uid, e.state, e.caret) for uid, e in people.items()), key=lambda p: str(p[0])
        )

    def connections(self, page_id: uuid.UUID, now: float | None = None) -> set[str]:
        """M228: the connections on the page now (a caret that only moved goes to them only)."""
        now = time.monotonic() if now is None else now
        self._prune(page_id, now)
        return set(self._pages.get(page_id, {}))

    def _prune(self, page_id: uuid.UUID, now: float) -> None:
        entries = self._pages.get(page_id)
        if entries is None:
            return
        for conn_id in [c for c, e in entries.items() if now - e.at >= self.ttl]:
            del entries[conn_id]
        if not entries:
            del self._pages[page_id]
