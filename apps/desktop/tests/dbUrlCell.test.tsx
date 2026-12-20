// @vitest-environment jsdom
/**
 * 2026-12-20: a database's URL cell (関連研究's 「文献 URL」 and 「投稿」, any Docs table). A link on this server opens in the
 * app (the paper job's 「投稿」 is the message's permalink); any other address goes to the system browser in the desktop app
 * (its webview ignores `target="_blank"`: the click did nothing) and to a new tab on the web.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DbProperty, DbRow } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { CellDisplay } from "../src/ui/DbCells";

const openUrl = vi.fn(async () => {});
vi.mock("@tauri-apps/plugin-opener", () => ({ openUrl }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
});

const BASE = "https://taylis.example.ac.jp";
const URL_PROP: DbProperty = { id: "u", name: "URL", type: "url", options: [], number_format: null, relation: null, status: false };
const row = (url: string): DbRow => ({
  id: "r1", database_id: "db", title: "論文", icon: null, position: "a", version: 1, head_rev_id: "h", props: { u: url } as DbRow["props"], relations: {}, hidden_relations: [],
  created_at: "2026-12-20T00:00:00Z", created_by: "u1", updated_at: "2026-12-20T00:00:00Z", updated_by: "u1", computed: {},
});

function draw(url: string) {
  const controller = { api: { baseUrl: BASE }, openPermalink: vi.fn(async () => true), requestOpenPage: vi.fn(), store: { users: new Map() } } as unknown as AppController & {
    openPermalink: ReturnType<typeof vi.fn>;
    requestOpenPage: ReturnType<typeof vi.fn>;
  };
  const openRow = vi.fn();
  render(
    <div onClick={openRow}>
      <CellDisplay ctx={{ controller, refs: new Map(), openRow }} prop={URL_PROP} row={row(url)} wrap />
    </div>,
  );
  return { controller, openRow, link: screen.getByRole("link") };
}

describe("a URL cell", () => {
  it("「投稿」: this server's message link opens the message in the app; a page link opens the page", () => {
    const message = "01a28f2f-e507-76f8-a38e-1a80f28d8ef9";
    const { controller, openRow, link } = draw(`${BASE}/m/${message}`);
    const click = fireEvent.click(link);
    expect(click).toBe(false); // the browser does not follow it
    expect(controller.openPermalink).toHaveBeenCalledWith(message);
    expect(openRow).not.toHaveBeenCalled();
    cleanup();
    const page = "01a28f2f-e507-76f8-a38e-1a80f28d8efa";
    const second = draw(`${BASE}/p/${page}`);
    fireEvent.click(second.link);
    expect(second.controller.requestOpenPage).toHaveBeenCalledWith(page);
  });

  it("another address: the system browser in the desktop app, the browser's own new tab on the web", async () => {
    const { controller, link } = draw("https://doi.org/10.1000/xyz");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(fireEvent.click(link)).toBe(true); // the web: left to the browser
    expect(controller.openPermalink).not.toHaveBeenCalled();
    expect(openUrl).not.toHaveBeenCalled();
    cleanup();
    (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {};
    const app = draw("https://doi.org/10.1000/xyz");
    expect(fireEvent.click(app.link)).toBe(false);
    await vi.waitFor(() => expect(openUrl).toHaveBeenCalledWith("https://doi.org/10.1000/xyz"));
    // Another server's message link is not ours: the browser.
    cleanup();
    const other = draw("https://other.example.org/m/01a28f2f-e507-76f8-a38e-1a80f28d8ef9");
    fireEvent.click(other.link);
    expect(other.controller.openPermalink).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(openUrl).toHaveBeenCalledWith("https://other.example.org/m/01a28f2f-e507-76f8-a38e-1a80f28d8ef9"));
  });
});
