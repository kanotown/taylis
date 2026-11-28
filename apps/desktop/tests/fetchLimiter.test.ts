/**
 * M193 (2026-11-28, 「回線が悪いと画像が読めず、再起動まで戻らない」): the line of picture downloads. Six fetches that
 * hung used to hold every turn for good; now a turn is handed on in order, a tile gone before its turn leaves the
 * line, and a fetch that never settles stops holding its turn after a while.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { ResponseTooLargeError } from "../src/api/blobLimits";
import { ApiError, NetworkError } from "../src/api/errors";
import { failureMayPass, FetchLimiter } from "../src/ui/fetchLimiter";

afterEach(() => vi.useRealTimers());

function deferred() {
  let resolve!: (value: string) => void;
  let reject!: (err: unknown) => void;
  const promise = new Promise<string>((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

describe("FetchLimiter", () => {
  it("runs at most `max` at once, starts a free one in the same tick, and hands turns on in order", async () => {
    const limiter = new FetchLimiter(2);
    const tasks = [deferred(), deferred(), deferred(), deferred()];
    const started: number[] = [];
    const runs = tasks.map((task, i) => limiter.run(() => { started.push(i); return task.promise; }));
    expect(started).toEqual([0, 1]); // no await before a free turn
    expect([limiter.running, limiter.queued]).toEqual([2, 2]);
    tasks[1]!.resolve("b");
    await runs[1];
    await Promise.resolve();
    expect(started).toEqual([0, 1, 2]);
    expect(limiter.running).toBe(2); // the turn passed on: never more than two
    tasks[0]!.reject(new Error("offline")); // a failure gives its turn back too
    await expect(runs[0]).rejects.toThrow("offline");
    await Promise.resolve();
    expect(started).toEqual([0, 1, 2, 3]);
    tasks[2]!.resolve("c");
    tasks[3]!.resolve("d");
    expect(await Promise.all([runs[2], runs[3]])).toEqual(["c", "d"]);
    expect([limiter.running, limiter.queued]).toEqual([0, 0]);
  });

  it("a waiter no longer wanted leaves the line without taking a turn", async () => {
    const limiter = new FetchLimiter(1);
    const first = deferred();
    const task = vi.fn(async () => "never");
    void limiter.run(() => first.promise);
    const abort = new AbortController();
    const waiting = limiter.run(task, abort.signal);
    expect(limiter.queued).toBe(1);
    abort.abort();
    await expect(waiting).rejects.toMatchObject({ name: "AbortError" });
    expect(limiter.queued).toBe(0);
    first.resolve("a");
    await Promise.resolve();
    expect(task).not.toHaveBeenCalled();
    expect(limiter.running).toBe(0);
    const gone = new AbortController();
    gone.abort();
    await expect(limiter.run(task, gone.signal)).rejects.toMatchObject({ name: "AbortError" });
  });

  it("a fetch that never settles stops holding its turn after holdMaxMs (it was holding every emoji back)", async () => {
    vi.useFakeTimers();
    const limiter = new FetchLimiter(1, 60_000);
    void limiter.run(() => new Promise<string>(() => {}));
    const next = vi.fn(async () => "next");
    const queued = limiter.run(next);
    await vi.advanceTimersByTimeAsync(59_999);
    expect(next).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(await queued).toBe("next");
  });
});

describe("failureMayPass", () => {
  it("the network, a timeout and a busy server may pass; the server's refusal and an oversized body do not", () => {
    expect(failureMayPass(new NetworkError(new Error("timeout")))).toBe(true);
    expect(failureMayPass(new Error("offline"))).toBe(true);
    expect(failureMayPass(new ApiError(503, "unavailable", ""))).toBe(true);
    expect(failureMayPass(new ApiError(429, "rate_limited", ""))).toBe(true);
    expect(failureMayPass(new ApiError(404, "not_found", ""))).toBe(false);
    expect(failureMayPass(new ApiError(403, "forbidden", ""))).toBe(false);
    expect(failureMayPass(new ResponseTooLargeError(10))).toBe(false);
  });
});
