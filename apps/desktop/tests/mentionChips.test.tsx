// @vitest-environment jsdom
/**
 * M254: mentions in the rich composer and edit box show as they will in the message (a chip with the person's name) while
 * the Markdown keeps `@username` — chips exactly where encodeMentions makes a mention (apps/shared/mention-encode.json).
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { createRef } from "react";
import { act, cleanup, render } from "@testing-library/react";
import type { Editor } from "@tiptap/core";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import type { GroupOut, UserPublic } from "../src/api/types";
import { encodeMentions, mentionNames } from "../src/ui/mentions";
import RichEditor from "../src/ui/RichEditor";
import type { RichEditorApi } from "../src/ui/richEditorApi";
import { chipInline, chipMentions, docToMarkdown, markdownToDoc, MENTION_CHIP, type RichNode, strayChips } from "../src/ui/richMarkdown";

interface Vectors {
  users: [string, string][];
  groups: [string, string][];
  cases: { name: string; text: string; stored: string }[];
}
const vectors = JSON.parse(readFileSync(resolve(__dirname, "../../shared/mention-encode.json"), "utf8")) as Vectors;
const users = vectors.users.map(([id, username]) => ({ id, username, display_name: `${username} さん` }) as UserPublic);
const groups = vectors.groups.map(([id, name]) => ({ id, name, member_ids: [] }) as unknown as GroupOut);
const names = mentionNames(users, groups);

function chips(node: RichNode): RichNode[] {
  return node.type === MENTION_CHIP ? [node] : (node.content ?? []).flatMap(chips);
}

describe("mention chips in the document (richMarkdown)", () => {
  it.each(vectors.cases.map((c) => [c.name, c]))("%s: a chip for each mention sent, the Markdown unchanged", (_name, vector) => {
    const plain = markdownToDoc(vector.text);
    const chipped = chipMentions(plain, names.known);
    expect(docToMarkdown(chipped)).toBe(docToMarkdown(plain));
    const tokens = (text: string) => (text.match(/<@|<!/g) ?? []).length;
    expect(chips(chipped)).toHaveLength(tokens(vector.stored) - tokens(vector.text));
  });

  it("no chips in code, links, math or code blocks; marks around one are kept", () => {
    const md = "`@yamada` [@yamada](https://example.com) $@yamada$ **@yamada**\n```\n@yamada\n```";
    const chipped = chipMentions(markdownToDoc(md), names.known);
    const found = chips(chipped);
    expect(found.map((chip) => [chip.attrs?.md, chip.marks?.map((mark) => mark.type)])).toEqual([["@yamada", ["bold"]]]);
    expect(docToMarkdown(chipped)).toBe(docToMarkdown(markdownToDoc(md)));
  });

  it("a chip a letter now touches is stray; punctuation, Japanese and spaces leave it", () => {
    const chip = { type: MENTION_CHIP, attrs: { md: "@yamada" } };
    const text = (value: string): RichNode => ({ type: "text", text: value });
    expect(strayChips([chip, text("x")], names.known)).toEqual([0]);
    expect(strayChips([text("a"), chip], names.known)).toEqual([1]);
    expect(strayChips([text("確認 "), chip, text("さん")], names.known)).toEqual([]);
    expect(strayChips([chip, text(". "), chip], names.known)).toEqual([]);
    expect(strayChips([{ ...chip, attrs: { md: "@gone" } }], names.known)).toEqual([0]);
    // A differently marked neighbour is not part of the name (the Markdown has `**` there).
    expect(strayChips([{ type: "text", text: "x", marks: [{ type: "bold" }] }, chip], names.known)).toEqual([]);
  });

  it("splits a pick's `@name ` into its chip and the space", () => {
    expect(chipInline([{ type: "text", text: "@Yamada " }], names.known)).toEqual([{ type: MENTION_CHIP, attrs: { md: "@Yamada" } }, { type: "text", text: " " }]);
    expect(chipInline([{ type: "text", text: "@nobody " }], names.known)).toEqual([{ type: "text", text: "@nobody " }]);
  });

  it("names: a person by their display name, groups and @channel by their own", () => {
    expect(names.label("YAMADA")).toBe("yamada さん");
    expect(names.label("design")).toBe("design");
    expect(names.label("Channel")).toBe("channel");
    expect(names.known("here")).toBe(true);
    expect(names.known("nobody")).toBe(false);
    // What is sent is still the token encodeMentions makes of the text.
    expect(encodeMentions("@yamada", users, groups)).toBe(`<@${users[0]!.id}>`);
  });
});

describe("mention chips in the rich editor (M254)", () => {
  beforeAll(() => {
    const range = Range.prototype as unknown as { getClientRects?: unknown; getBoundingClientRect?: unknown };
    range.getClientRects ??= () => [];
    range.getBoundingClientRect ??= () => new DOMRect();
  });
  afterEach(() => cleanup());

  function draw(value: string, withNames = true) {
    const apiRef = createRef<RichEditorApi | null>() as { current: RichEditorApi | null };
    const onChange = vi.fn();
    render(<RichEditor value={value} onChange={onChange} ariaLabel="メッセージ" apiRef={apiRef} mentions={withNames ? names : null} />);
    const dom = document.querySelector<HTMLElement>(".rich-editor")!;
    const editor = (dom as unknown as { editor: Editor }).editor;
    return { apiRef, onChange, dom, editor };
  }
  const shown = (dom: HTMLElement) => [...dom.querySelectorAll<HTMLElement>("[data-composer-mention]")].map((el) => [el.textContent, el.title]);

  it("shows the draft's mentions by name and writes back the same Markdown", () => {
    const { dom, onChange } = draw("確認 @yamada さん、@design と @channel");
    expect(shown(dom)).toEqual([["@yamada さん", "@yamada"], ["@design", "@design"], ["@channel", "@channel"]]);
    expect(dom.textContent).toBe("確認 @yamada さん さん、@design と @channel");
    expect(onChange).not.toHaveBeenCalled();
  });

  it("a pick from the @ list goes in as a chip; a letter typed against it turns it back into text", () => {
    const { apiRef, onChange, dom, editor } = draw("");
    act(() => {
      apiRef.current!.focus();
      apiRef.current!.insertText("確認 @ya");
    });
    act(() => apiRef.current!.replaceBeforeCaret(3, "@yamada "));
    expect(onChange).toHaveBeenLastCalledWith("確認 @yamada ");
    expect(shown(dom)).toEqual([["@yamada さん", "@yamada"]]);
    // The caret is after the space: typing goes on there.
    act(() => apiRef.current!.insertText("です"));
    expect(onChange).toHaveBeenLastCalledWith("確認 @yamada です");
    // Joined to a letter, the name is no one's any more: shown as the text that is sent.
    const at = editor.state.doc.content.size - 1 - "です".length;
    act(() => void editor.chain().deleteRange({ from: at - 1, to: at }).insertContentAt(at - 1, "x").run());
    expect(onChange).toHaveBeenLastCalledWith("確認 @yamadaxです");
    expect(shown(dom)).toEqual([]);
  });

  it("without names (no list of people) mentions stay text", () => {
    const { dom } = draw("確認 @yamada", false);
    expect(shown(dom)).toEqual([]);
    expect(dom.textContent).toBe("確認 @yamada");
  });
});
