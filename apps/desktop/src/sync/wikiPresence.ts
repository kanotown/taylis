/**
 * M157 (WIKI.md §33): who is on a Docs page — the volatile `wiki_presence` frames. Pure, so the tests read them.
 *
 * Sending: each screen that shows a page holds it as `viewing` or `editing` (its editor is open); the page's state is the
 * strongest of its holders. A change goes out at once, the same state again every REFRESH_MS (the server forgets after
 * 45 s), `left` when the last holder lets go — only after something went out.
 * Receiving: a person shows until TTL_MS pass without a refresh (or `left` arrives). A connection that comes to a page is
 * told by the server who is there already (one frame per person).
 *
 * M228 (WIKI.md §34.19): while editing, my caret goes with the frames (`caret`, in the stored body's terms, as a canvas's,
 * CANVAS.md §25): a caret that only moved at most every WIKI_CARET_INTERVAL_MS (the last one always goes), null when the
 * editor lost the focus. The others' carets are kept with their state.
 */
import type { CanvasCaret } from "./types";

export const WIKI_PRESENCE_REFRESH_MS = 20_000;
export const WIKI_PRESENCE_TTL_MS = 45_000;
/** M228: a caret that only moved goes out at most this often (the server relays one at most every 0.2 s). */
export const WIKI_CARET_INTERVAL_MS = 300;
/**
 * M228 (WIKI.md §34.3-9): the autosave's pause while someone else edits the same page (2 s otherwise), so each one's
 * words reach the other sooner (within the 120 saves a minute a person may make).
 */
export const CO_EDITING_SAVE_MS = 800;
/** Below this the sender holds a moved caret back whoever asks (timers fire a little early or late). */
const CARET_MIN_GAP_MS = 250;

export type WikiPresenceState = "viewing" | "editing";

export interface WikiPresenceOut {
  type: "wiki_presence";
  page_id: string;
  state: WikiPresenceState | "left";
  /** M228: where my caret is while editing (null: the editor has no focus). */
  caret?: CanvasCaret | null;
}

const sameCaret = (a: CanvasCaret | null | undefined, b: CanvasCaret | null | undefined) => (a ?? null) === (b ?? null) || (!!a && !!b && a.line === b.line && a.column === b.column);

/** What this device says per page: its holders (screens) and what last went out. */
export class WikiPresenceSender {
  private readonly holders = new Map<string, Map<string, WikiPresenceState>>();
  private readonly sent = new Map<string, { state: WikiPresenceState; at: number; caret: CanvasCaret | null; caretAt: number }>();
  /** M228: my caret per page as the editor said last. */
  private readonly carets = new Map<string, CanvasCaret | null>();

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

  /** M228: where my caret is on the page (null: the editor lost the focus); `next` sends it. */
  setCaret(pageId: string, caret: CanvasCaret | null): void {
    this.carets.set(pageId, caret);
  }

  /** The frame for this page now (a change, a refresh that is due, a moved caret, or a leave), or null. */
  next(pageId: string, now: number): WikiPresenceOut | null {
    const state = this.stateOf(pageId);
    const last = this.sent.get(pageId);
    if (!state) {
      this.carets.delete(pageId);
      if (!last) return null;
      this.sent.delete(pageId);
      return { type: "wiki_presence", page_id: pageId, state: "left" };
    }
    const caret = state === "editing" ? (this.carets.get(pageId) ?? null) : null;
    if (last && last.state === state) {
      if (sameCaret(last.caret, caret)) {
        if (now - last.at < WIKI_PRESENCE_REFRESH_MS) return null;
      } else if (now - last.caretAt < CARET_MIN_GAP_MS) return null;
    }
    this.sent.set(pageId, { state, at: now, caret, caretAt: now });
    return state === "editing" ? { type: "wiki_presence", page_id: pageId, state, caret } : { type: "wiki_presence", page_id: pageId, state };
  }

  /** M228: how long until a caret held back may go (ms), or null when nothing waits. */
  caretWait(pageId: string, now: number): number | null {
    const last = this.sent.get(pageId);
    if (!last || last.state !== "editing" || sameCaret(last.caret, this.carets.get(pageId) ?? null)) return null;
    return Math.max(0, CARET_MIN_GAP_MS - (now - last.caretAt));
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
  /** M228: where their caret is while editing (null: not said, or their editor has no focus). */
  caret: CanvasCaret | null;
}

type Entry = { state: WikiPresenceState; caret: CanvasCaret | null; until: number };

/** Who is on which page, as the frames said (kept by the store; expired entries are skipped when read). */
export class PagePeople {
  private readonly byPage = new Map<string, Map<string, Entry>>();

  /** A frame from someone else. Returns whether what shows changed (M228: their caret too). */
  note(pageId: string, userId: string, state: WikiPresenceState | "left", now: number, caret: CanvasCaret | null = null): boolean {
    const people = this.byPage.get(pageId) ?? new Map<string, Entry>();
    for (const [other, entry] of people) if (entry.until <= now) people.delete(other);
    let changed: boolean;
    if (state === "left") changed = people.delete(userId);
    else {
      const shown = state === "editing" ? caret : null;
      const was = people.get(userId);
      changed = was?.state !== state || !sameCaret(was.caret, shown);
      people.set(userId, { state, caret: shown, until: now + WIKI_PRESENCE_TTL_MS });
    }
    if (people.size > 0) this.byPage.set(pageId, people);
    else this.byPage.delete(pageId);
    return changed;
  }

  /** The people on the page now: editors first, then in the order they came. */
  of(pageId: string, now: number): PagePerson[] {
    const people = this.byPage.get(pageId);
    if (!people) return [];
    const live = [...people].filter(([, entry]) => entry.until > now).map(([userId, entry]) => ({ userId, state: entry.state, caret: entry.caret }));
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
