import { ResponseTooLargeError } from "../api/blobLimits";
import { ApiError } from "../api/errors";

/**
 * M193 (2026-11-28): at most `max` network fetches at once for one kind of picture (custom emoji, thumbnails), the
 * others waiting their turn in order. A waiter no longer wanted (`signal` aborted: its tile went away) leaves the
 * line without taking a turn. A fetch holds its turn at most `holdMaxMs`: one that never settles (a connection that
 * hangs without failing; fetchBlob's stall timer normally ends it long before) stops holding the others back then,
 * and the line moves on (before, six such fetches stopped every custom emoji until the app was restarted).
 */
export const SLOT_HOLD_MAX_MS = 60_000;

export class FetchLimiter {
  private active = 0;
  private readonly waiting: Array<() => void> = [];

  constructor(
    readonly max: number,
    private readonly holdMaxMs = SLOT_HOLD_MAX_MS,
  ) {}

  /** Turns taken now (tests). */
  get running(): number {
    return this.active;
  }

  /** Fetches waiting for a turn (tests). */
  get queued(): number {
    return this.waiting.length;
  }

  /** `task` now when a turn is free (in the same tick), else when one comes; rejected with AbortError if `signal` ends the wait. */
  run<T>(task: () => Promise<T>, signal?: AbortSignal): Promise<T> {
    if (signal?.aborted) return Promise.reject(cancelled());
    if (this.active < this.max) {
      this.active++;
      return this.start(task);
    }
    return this.wait(signal).then(() => this.start(task));
  }

  /** Runs `task` on a turn already counted in `active`. */
  private start<T>(task: () => Promise<T>): Promise<T> {
    let held = true;
    const release = () => {
      if (!held) return;
      held = false;
      clearTimeout(timer);
      const next = this.waiting.shift();
      if (next) next(); // the turn passes to the next in line: `active` stays
      else this.active--;
    };
    const timer = setTimeout(release, this.holdMaxMs);
    let running: Promise<T>;
    try {
      running = task();
    } catch (err) {
      release();
      return Promise.reject(err);
    }
    return running.finally(release);
  }

  private wait(signal?: AbortSignal): Promise<void> {
    return new Promise<void>((resolve, reject) => {
      const go = () => {
        signal?.removeEventListener("abort", leave);
        resolve();
      };
      const leave = () => {
        const at = this.waiting.indexOf(go);
        if (at >= 0) this.waiting.splice(at, 1);
        reject(cancelled());
      };
      this.waiting.push(go);
      signal?.addEventListener("abort", leave, { once: true });
    });
  }
}

function cancelled(): Error {
  const error = new Error("no longer wanted");
  error.name = "AbortError";
  return error;
}

/**
 * Whether a picture's failure may pass (asked again later: on reconnect, after a while): the network, a timeout, a busy
 * or failing server (429, 5xx), anything that is not the server's answer. A refusal (403, 404 …) or a body over its
 * limit is that picture's answer until it changes.
 */
export function failureMayPass(err: unknown): boolean {
  if (err instanceof ResponseTooLargeError) return false;
  return !(err instanceof ApiError) || err.isRetryable;
}
