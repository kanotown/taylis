// @vitest-environment jsdom
/** docs/PUSH_RELAY.md §4.8: how the server reaches phones, in the administration's settings. */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { PushStatusOut } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { PushStatusSection } from "../src/ui/PushStatusSection";

afterEach(cleanup);

const base: PushStatusOut = { route: "open_relay", ios: true, android: true, relay_url: "https://push.example.com", phones_ready: 3, phones_waiting: 0, last_sent_at: null, problem: null, problem_since: null };
const show = (answer: () => Promise<PushStatusOut>) => {
  const adminPushStatus = vi.fn(answer);
  const view = render(<PushStatusSection controller={{ api: { adminPushStatus } } as unknown as AppController} />);
  return { ...view, adminPushStatus };
};

describe("PushStatusSection", () => {
  it("names the open relay and its phones, with no trouble", async () => {
    show(async () => base);
    expect(await screen.findByText(/公開の中継から送っています/)).toBeTruthy();
    expect(screen.getByText(/https:\/\/push\.example\.com/)).toBeTruthy();
    expect(screen.getByText("届く端末：3 台")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says what is wrong", async () => {
    show(async () => ({ ...base, phones_waiting: 2, problem: "ended", problem_since: "2026-12-22T12:00:00Z" }));
    expect((await screen.findByRole("alert")).textContent).toContain("提供が終わりました");
    expect(screen.getByText(/まだ届かない端末：2 台/)).toBeTruthy();
  });

  it("says which platform has no key, and that nothing is set up", async () => {
    show(async () => ({ ...base, route: "own", relay_url: null, android: false }));
    expect(await screen.findByText(/Android の鍵がない/)).toBeTruthy();
    cleanup();
    show(async () => ({ ...base, route: "off", ios: false, android: false, relay_url: null }));
    expect(await screen.findByText(/設定していません/)).toBeTruthy();
    expect(screen.queryByText(/届く端末/)).toBeNull();
  });

  it("is not there on a server before it, and says so when it could not be read", async () => {
    const old = show(async () => { throw Object.assign(new Error("not found"), { status: 404 }); });
    await waitFor(() => expect(old.adminPushStatus).toHaveBeenCalled());
    expect(old.container.textContent).toBe("");
    cleanup();
    show(async () => { throw Object.assign(new Error("down"), { status: 503 }); });
    expect(await screen.findByText("状態を読み込めませんでした。")).toBeTruthy();
  });
});
