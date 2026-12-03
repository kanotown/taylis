/**
 * M157 (WIKI.md §33): who is on a Docs page — the volatile `wiki_presence` frames. Pure, so the tests read them.
 *
 * Sending: each screen that shows a page holds it as `viewing` or `editing` (its editor is open); the page's state is the
 * strongest of its holders. A change goes out at once, the same state again every REFRESH_MS (the server forgets after
 * 45 s), `left` when the last holder lets go — only after something went out.
 * Receiving: a person shows until TTL_MS pass without a refresh (or `left` arrives). A connection that comes to a page is
 * told by the server who is there already (one frame per person).
 */
export const WIKI_PRESENCE_REFRESH_MS = 20_000;
export const WIKI_PRESENCE_TTL_MS = 45_000;

export type WikiPresenceState = "viewing" | "editing";

export interface WikiPresenceOut {
  type: "wiki_presence";
  page_id: string;
  state: WikiPresenceState | "left";
}

/** What this device says per page: its holders (screens) and what last went out. */
export class WikiPresenceSender {
  private readonly holders = new Map<string, Map<string, WikiPresenceState>>();
  private readonly sent = new Map<string, { state: WikiPresenceState; at: number }>();

  /** A screen shows the page (`state`) or let go (null). Returns the frame to send now, or null. */
  hold(pageId: string, holder: string, state: WikiPresenceState | null, now: number): WikiPresenceOut | null {
    const held = this.holders.get(pageId) ?? new Map<string, WikiPresenceState>();
    if (state) held.set(holder, state);
    else held.delete(holder);
    if (held.size > 0) this.holders.set(pageId, held);
    else this.holders.delete(pageId);
    return this.next(pageId, now);
  }

  /** The page's state now: editing when any screen edits it, viewing when one shows it, null when none. */
  stateOf(pageId: string): WikiPresenceState | null {
    const held = this.holders.get(pageId);
    if (!held || held.size === 0) return null;
    return [...held.values()].includes("editing") ? "editing" : "viewing";
  }

  /** The frame for this page now (a change, a refresh that is due, or a leave), or null. */
  next(pageId: string, now: number): WikiPresenceOut | null {
    const state = this.stateOf(pageId);
    const last = this.sent.get(pageId);
    if (!state) {
      if (!last) return null;
      this.sent.delete(pageId);
      return { type: "wiki_presence", page_id: pageId, state: "left" };
    }
    if (last && last.state === state && now - last.at < WIKI_PRESENCE_REFRESH_MS) return null;
    this.sent.set(pageId, { state, at: now });
    return { type: "wiki_presence", page_id: pageId, state };
  }

  /** The refreshes due now (the engine's timer). */
  due(now: number): WikiPresenceOut[] {
    return [...this.holders.keys()].map((pageId) => this.next(pageId, now)).filter((f): f is WikiPresenceOut => f !== null);
  }

  /** A new connection: the server knows nothing of before, so every held page goes out again at once. */
  reset(): void {
    this.sent.clear();
  }

  get holding(): boolean {
    return this.holders.size > 0;
  }
}

export interface PagePerson {
  userId: string;
  state: WikiPresenceState;
}

/** Who is on which page, as the frames said (kept by the store; expired entries are skipped when read). */
export class PagePeople {
  private readonly byPage = new Map<string, Map<string, { state: WikiPresenceState; until: number }>>();

  /** A frame from someone else. Returns whether what shows changed. */
  note(pageId: string, userId: string, state: WikiPresenceState | "left", now: number): boolean {
    const people = this.byPage.get(pageId) ?? new Map<string, { state: WikiPresenceState; until: number }>();
    for (const [other, entry] of people) if (entry.until <= now) people.delete(other);
    let changed: boolean;
    if (state === "left") changed = people.delete(userId);
    else {
      changed = people.get(userId)?.state !== state;
      people.set(userId, { state, until: now + WIKI_PRESENCE_TTL_MS });
    }
    if (people.size > 0) this.byPage.set(pageId, people);
    else this.byPage.delete(pageId);
    return changed;
  }

  /** The people on the page now: editors first, then in the order they came. */
  of(pageId: string, now: number): PagePerson[] {
    const people = this.byPage.get(pageId);
    if (!people) return [];
    const live = [...people].filter(([, entry]) => entry.until > now).map(([userId, entry]) => ({ userId, state: entry.state }));
    return [...live.filter((p) => p.state === "editing"), ...live.filter((p) => p.state !== "editing")];
  }

  /** The soonest moment an entry of this page expires (to draw again then), or null. */
  nextExpiry(pageId: string, now: number): number | null {
    const people = this.byPage.get(pageId);
    if (!people) return null;
    const times = [...people.values()].map((e) => e.until).filter((t) => t > now);
    return times.length ? Math.min(...times) : null;
  }

  clear(): void {
    this.byPage.clear();
  }
}
