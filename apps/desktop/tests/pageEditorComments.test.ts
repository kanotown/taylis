// @vitest-environment jsdom
/**
 * M226 (WIKI.md §34.11): page comments in the 見たまま editor (ui/pageEditorComments.ts). The marks are decorations: a
 * page opened with marks writes back exactly its body (every fixture string and the docs/ corpus, byte for byte), and
 * setting them is never an edit. The quote's words are marked (a mention by its @name), the whole block when they are
 * gone; the marks follow typing; a selection (or the caret's block) becomes a new thread's anchor.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { Editor, type JSONContent } from "@tiptap/core";
import { TextSelection } from "@tiptap/pm/state";
import type { DecorationSet } from "@tiptap/pm/view";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { CommentMark } from "../src/ui/commentAnchors";
import { createPageDocument } from "../src/ui/pageEditorDoc";
import { commentDecorations, commentsKey, commentsPlugin, type LeafText, selectionAnchor, setCommentMarks } from "../src/ui/pageEditorComments";
import { editorMarkdown, pageExtensions, type PageEditorHost, PortalRegistry, SourceMap } from "../src/ui/pageEditorSchema";

const root = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const docsDir = join(root, "docs");
const corpus = readdirSync(docsDir).filter((n) => n.endsWith(".md") && statSync(join(docsDir, n)).size < 600_000).map((n) => readFileSync(join(docsDir, n), "utf8"));

function host(): PageEditorHost {
  return {
    portals: new PortalRegistry(),
    sources: new SourceMap(),
    render: { pageLink: () => null, emoji: () => null, image: () => null, embed: () => null, bookmark: () => null, file: () => null, math: () => null, inlineMath: () => null, date: () => null, calloutIcon: () => null },
    imageBlock: () => null,
    toc: () => null,
    copyText: () => {},
    mentionLabel: () => "@Alice",
    isEmoji: (name) => name === "smile",
    pickIcon: () => {},
    editMath: () => {},
    editDate: () => {},
    save: () => {},
    link: () => {},
    focusTitle: () => {},
    turnMenu: () => {},
    text: { placeholder: "", editTable: "", raw: "Markdown", toggleOpen: "open", toggleClose: "close", checkbox: "done", changeIcon: "icon", untitledToggle: "", codeLanguage: "Language", plainText: "Plain text", copyCode: "Copy", copied: "Copied", wrapCode: "Wrap" },
    editable: () => true,
  };
}

const leafText: LeafText = (node) => (node.type.name === "mention" ? "@Alice" : node.type.name === "pageLink" ? String(node.attrs.label ?? "") : "");

let editors: Editor[] = [];
afterEach(() => {
  editors.forEach((e) => e.destroy());
  editors = [];
  document.body.innerHTML = "";
});

function open(body: string, onOpen: (id: string) => void = () => {}) {
  const element = document.createElement("div");
  document.body.append(element);
  const h = host();
  const editor = new Editor({ element, extensions: pageExtensions(h), content: createPageDocument(body, h.isEmoji) as JSONContent });
  h.sources.add(editor.state.doc);
  editor.registerPlugin(commentsPlugin(onOpen));
  editors.push(editor);
  return { editor, sources: h.sources, markdown: () => editorMarkdown(editor.state.doc, h.sources).text };
}

const decorations = (editor: Editor) => (commentsKey.getState(editor.state) as DecorationSet).find().sort((a, b) => a.from - b.from);
const marked = (editor: Editor) => decorations(editor).map((d) => editor.state.doc.textBetween(d.from, d.to, "\n", leafText));
/** The attributes a decoration draws with (its class, its thread). */
const attrsOf = (editor: Editor, threadId: string) => (decorations(editor).find((d) => (d as unknown as { type: { attrs: Record<string, string> } }).type.attrs["data-comment-thread"] === threadId) as unknown as { type: { attrs: Record<string, string> } }).type.attrs;

const BODY = ["# 研究計画", "", "We will **submit** the report by Friday.", "", "- 実験 A を来週までに終える", `- <@01234567-89ab-7cde-8f01-23456789abcd> さん、確認を`, "", "最後の段落。"].join("\n");

function mark(lineStart: number, quote: string, extra: Partial<CommentMark> = {}): CommentMark {
  return { threadId: `t-${lineStart}`, lineStart, lineEnd: lineStart, quote, prefix: "", suffix: "", ...extra };
}

describe("the marks never change the body", () => {
  it(`the docs/ corpus (${corpus.length} files) with marks on its lines writes back byte for byte, and marking is no edit`, () => {
    for (const body of corpus) {
      const { editor, sources, markdown } = open(body);
      const lines = body.split("\n");
      const marks = lines.slice(0, 400).map((line, n) => mark(n, line.replace(/[#*`>|-]/g, "").trim().slice(0, 12))).filter((m) => m.quote);
      const onUpdate = vi.fn();
      editor.on("update", onUpdate);
      setCommentMarks(editor, sources, marks, marks[0]?.threadId ?? null, leafText);
      expect(onUpdate).not.toHaveBeenCalled();
      expect(markdown() === body).toBe(true);
      if (marks.length > 0) expect(decorations(editor).length).toBeGreaterThan(0);
      editor.destroy();
    }
    editors = [];
  }, 120_000);
});

describe("marks", () => {
  it("marks the quote's words, a mention by its name, else the whole block; the active one apart", () => {
    const { editor, sources, markdown } = open(BODY);
    setCommentMarks(editor, sources, [mark(2, "submit the report"), mark(5, "@Alice さん"), mark(4, "消えた言葉")], "t-5", leafText);
    expect(marked(editor)).toEqual(["submit the report", "実験 A を来週までに終える", "@Alice さん"]);
    expect(attrsOf(editor, "t-2").class).toBe("pe-comment");
    expect(attrsOf(editor, "t-5").class).toContain("pe-comment-active");
    expect(attrsOf(editor, "t-4").class).toContain("pe-comment-block");
    expect(markdown()).toBe(BODY);
    // Drawn in the DOM as spans with the thread's id (a click on one opens it).
    expect([...editor.view.dom.querySelectorAll('[data-comment-thread="t-2"]')].map((el) => el.textContent).join("")).toBe("submit the report");
  });

  it("follows typing before them, and a click on one opens its thread", () => {
    const opened: string[] = [];
    const { editor, sources } = open(BODY, (id) => opened.push(id));
    setCommentMarks(editor, sources, [mark(2, "the report")], null, leafText);
    editor.view.dispatch(editor.state.tr.insertText("新しい", 1));
    expect(marked(editor)).toEqual(["the report"]);
    const span = editor.view.dom.querySelector('[data-comment-thread="t-2"]') as HTMLElement;
    editor.view.someProp("handleClick", (f) => f(editor.view, 0, { target: span } as unknown as MouseEvent));
    expect(opened).toEqual(["t-2"]);
  });

  it("builds nothing without marks", () => {
    const { editor, sources } = open(BODY);
    expect(commentDecorations(editor.state.doc, sources, [], null, leafText).find()).toEqual([]);
  });
});

describe("a selection as a new thread", () => {
  it("is the lines of its blocks, the words as read and the context beside them", () => {
    const { editor, sources } = open(BODY);
    const text = "We will submit the report by Friday.";
    let paragraph = 0;
    editor.state.doc.descendants((node, pos) => {
      if (node.isTextblock && node.textContent === text) paragraph = pos + 1;
      return !paragraph;
    });
    const from = paragraph + text.indexOf("submit");
    editor.view.dispatch(editor.state.tr.setSelection(TextSelection.create(editor.state.doc, from, from + "submit the report".length)));
    expect(selectionAnchor(editor, sources, leafText)).toEqual({ line_start: 2, line_end: 2, quote: "submit the report", prefix: "We will", suffix: "by Friday." });
    // The caret alone: its whole block.
    editor.view.dispatch(editor.state.tr.setSelection(TextSelection.create(editor.state.doc, from)));
    expect(selectionAnchor(editor, sources, leafText)).toMatchObject({ line_start: 2, line_end: 2, quote: text, prefix: "", suffix: "" });
    // Across two list lines, a mention read by its name.
    let first = 0;
    let second = 0;
    editor.state.doc.descendants((node, pos) => {
      if (node.type.name === "listLine" && !first) first = pos + 1;
      else if (node.type.name === "listLine") second = pos + node.nodeSize - 1;
      return true;
    });
    editor.view.dispatch(editor.state.tr.setSelection(TextSelection.create(editor.state.doc, first, second)));
    expect(selectionAnchor(editor, sources, leafText)).toMatchObject({ line_start: 4, line_end: 5, quote: "実験 A を来週までに終える @Alice さん、確認を" });
  });

  it("the last block's lines run to the end of the body", () => {
    const { editor, sources } = open("一行目\n二行目");
    editor.view.dispatch(editor.state.tr.setSelection(TextSelection.create(editor.state.doc, editor.state.doc.content.size - 2)));
    expect(selectionAnchor(editor, sources, leafText)).toMatchObject({ line_start: 1, line_end: 1, quote: "二行目" });
  });
});
