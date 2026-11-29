// @vitest-environment jsdom
/**
 * M198 (docs/MCP.md §12): the MCP task tools give each task a link `<server>/t/<id>`. The browser opens it over the
 * task's board (an entry route); in a message or a channel topic on this server it is a 「タスクを開く」 chip that opens
 * the task in place, and another server's link stays a plain link.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { MessageBody } from "../src/ui/MessageBody";
import { parseTaskLink, taskLink } from "../src/ui/permalink";
import { parseEntryPath } from "../src/ui/routes";
import { openInternalLink } from "../src/ui/TopicText";

const TASK = "01a14ef1-938c-730b-921c-aa35cf558502";

afterEach(cleanup);

function controllerStub(): AppController {
  return { store: new Store(), subscribe: () => () => {}, openTaskLink: vi.fn(async () => undefined) } as unknown as AppController;
}

describe("task links", () => {
  it("are `<server>/t/<id>` on this server only", () => {
    expect(taskLink("https://chat.example/", TASK)).toBe(`https://chat.example/t/${TASK}`);
    expect(parseTaskLink("https://chat.example", `https://CHAT.example/t/${TASK.toUpperCase()}?x=1`)).toBe(TASK);
    expect(parseTaskLink("https://chat.example", `https://other.example/t/${TASK}`)).toBeNull();
    expect(parseTaskLink("https://chat.example", `https://chat.example/e/${TASK}`)).toBeNull();
    expect(parseEntryPath(`/t/${TASK}`)).toEqual({ kind: "task", id: TASK });
  });

  it("open the task from a message", () => {
    const controller = controllerStub();
    render(<MessageBody body={`資料作成のタスクを作りました\nhttps://chat.example/t/${TASK}`} users={new Map()} internalBase="https://chat.example" controller={controller} />);
    fireEvent.click(screen.getByRole("button", { name: "タスクを開く" }));
    expect(controller.openTaskLink).toHaveBeenCalledWith(TASK);
  });

  it("keep a label written for them", () => {
    const controller = controllerStub();
    render(<MessageBody body={`[資料作成](https://chat.example/t/${TASK})`} users={new Map()} internalBase="https://chat.example" controller={controller} />);
    fireEvent.click(screen.getByRole("button", { name: "資料作成" }));
    expect(controller.openTaskLink).toHaveBeenCalledWith(TASK);
  });

  it("leave another server's link alone", () => {
    render(<MessageBody body={`https://other.example/t/${TASK}`} users={new Map()} internalBase="https://chat.example" controller={controllerStub()} />);
    expect(screen.queryByRole("button", { name: "タスクを開く" })).toBeNull();
    expect(screen.getByRole("link").getAttribute("href")).toBe(`https://other.example/t/${TASK}`);
  });

  it("open in place from a channel topic", () => {
    const controller = controllerStub();
    expect(openInternalLink(controller, "https://chat.example", `https://chat.example/t/${TASK}`)).toBe(true);
    expect(controller.openTaskLink).toHaveBeenCalledWith(TASK);
    expect(openInternalLink(controller, "https://chat.example", `https://other.example/t/${TASK}`)).toBe(false);
  });
});
