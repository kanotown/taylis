// @vitest-environment jsdom
/**
 * M226 (WIKI.md §34.11): how the clients find a comment's words — the shared vectors (apps/shared/comment-anchors.json:
 * `loose`, `locate`), pieces of text mapped back, the block of a line, the marks of open threads; the reading view's
 * selection as a new thread's anchor and its marks (ui/commentMarks.ts) over a CanvasBody-like DOM.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it, vi } from "vitest";

import { anchorText, blockAtLine, commentMarks, EMOJI_NAME, locate, locateInPieces, loose, squash } from "../src/ui/commentAnchors";
import { clearMarks, drawMarks, HIGHLIGHT, HIGHLIGHT_ACTIVE, markRange, selectionAnchor, textPieces, topBlocks } from "../src/ui/commentMarks";
import { parseBlocksWithLines } from "../src/ui/markdown";

const shared = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "shared", "comment-anchors.json");
const vectors = JSON.parse(readFileSync(shared, "utf8")) as {
  emoji_name: string;
  loose: { in: string; out: string }[];
  locate: { text: string; quote: string; prefix: string; suffix: string; found: string | null; found_at?: number }[];
};

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("the shared vectors (apps/shared/comment-anchors.json)", () => {
  it("names emoji with the shared pattern", () => {
    expect(EMOJI_NAME.source).toBe(vectors.emoji_name);
  });

  it.each(vectors.loose)("loose($in)", (c) => {
    expect(loose(c.in)).toBe(c.out);
  });

  it.each(vectors.locate)("locate($quote in $text)", (c) => {
    const found = locate(c.text, c.quote, c.prefix, c.suffix);
    if (c.found === null) {
      expect(found).toBeNull();
      return;
    }
    expect(found).not.toBeNull();
    expect(c.text.slice(found!.start, found!.end)).toBe(c.found);
    if (c.found_at !== undefined) expect(found!.start).toBe(c.found_at);
  });
});

describe("pieces, blocks and marks", () => {
  it("finds a quote across pieces and maps it back (an end on a boundary stays in the piece before it)", () => {
    const pieces = [{ text: "We will ", at: "a" }, { text: "submit", at: "b" }, { text: " the report by Friday.", at: "c" }];
    const found = locateInPieces(pieces, "submit the report");
    expect(found).toEqual({ start: { at: "b", offset: 0, index: 1 }, end: { at: "c", offset: 11, index: 2 } });
    const tail = locateInPieces(pieces, "will submit");
    expect(tail?.end).toEqual({ at: "b", offset: 6, index: 1 });
    expect(locateInPieces(pieces, "nowhere")).toBeNull();
  });

  it("an astral character is kept whole", () => {
    const text = "𠮷野家で🎉会議";
    const found = locate(text, "𠮷野家")!;
    expect(text.slice(found.start, found.end)).toBe("𠮷野家");
  });

  it("the block of a line is the last that starts at or before it", () => {
    const ranges = [{ from: 0, to: 1 }, { from: 2, to: 5 }, { from: 6, to: 7 }];
    expect(blockAtLine(ranges, 0)).toBe(0);
    expect(blockAtLine(ranges, 1)).toBe(0);
    expect(blockAtLine(ranges, 4)).toBe(1);
    expect(blockAtLine(ranges, 99)).toBe(2);
  });

  it("marks open threads whose words are there; never resolved, orphaned or whole-page ones", () => {
    const anchor = { line_start: 3, line_end: 4, quote: "q", prefix: "p", suffix: "s", state: "ok", rev_id: "r" };
    const marks = commentMarks([
      { id: "t1", resolved_at: null, anchor },
      { id: "t2", resolved_at: "2026-12-04T00:00:00Z", anchor },
      { id: "t3", resolved_at: null, anchor: { ...anchor, state: "orphaned" } },
      { id: "t4", resolved_at: null, anchor: null },
    ]);
    expect(marks).toEqual([{ threadId: "t1", lineStart: 3, lineEnd: 4, quote: "q", prefix: "p", suffix: "s" }]);
  });

  it("squashes what is sent: the quote cut to 500, the context to 64 beside it", () => {
    expect(squash("  a \n\n b\tc ")).toBe("a b c");
    const sent = anchorText("x".repeat(600), `${"b".repeat(100)} end`, `start ${"a".repeat(100)}`);
    expect(sent.quote).toHaveLength(500);
    expect(sent.prefix.endsWith(" end")).toBe(true);
    expect(sent.prefix).toHaveLength(64);
    expect(sent.suffix.startsWith("start ")).toBe(true);
    expect(sent.suffix).toHaveLength(64);
  });
});

/** A body drawn the way CanvasBody draws its top-level blocks: one `[data-line]` wrapper each. */
function drawBody(body: string): { root: HTMLElement; lines: ReturnType<typeof parseBlocksWithLines>["lines"] } {
  const { blocks, lines } = parseBlocksWithLines(body, { canvas: true });
  const root = document.createElement("div");
  root.className = "body canvas-body";
  const source = body.split("\n");
  blocks.forEach((_block, index) => {
    const wrapper = document.createElement("div");
    wrapper.className = "contents";
    wrapper.setAttribute("data-line", String(lines[index]!.from));
    const p = document.createElement("p");
    // A stand-in for the rendered text: the lines without their Markdown signs, a button that is not text.
    p.textContent = source.slice(lines[index]!.from, lines[index]!.to).join(" ").replace(/[#*`-]/g, "").trim();
    const button = document.createElement("button");
    button.textContent = "コピー";
    wrapper.append(p, button);
    root.append(wrapper);
  });
  document.body.append(root);
  return { root, lines };
}

const BODY = "# 計画\n\nWe will **submit** the report by Friday.\n\n- 実験 A を終える\n- 実験 B\n\n最後";

describe("the reading view (commentMarks.ts)", () => {
  it("a selection becomes the lines of its blocks, the words and their context (never a button's text)", () => {
    const { root, lines } = drawBody(BODY);
    const blocks = topBlocks(root);
    expect(blocks).toHaveLength(lines.length);
    const text = blocks[1]!.querySelector("p")!.firstChild as Text;
    const start = text.data.indexOf("submit");
    const range = document.createRange();
    range.setStart(text, start);
    range.setEnd(text, start + "submit the report".length);
    const selection = document.getSelection()!;
    selection.removeAllRanges();
    selection.addRange(range);
    const anchor = selectionAnchor(root, lines, selection);
    // The lines of its block as parsed (the server narrows them to the quote's); a button's text is not read.
    expect(anchor).toEqual({ line_start: lines[1]!.from, line_end: lines[1]!.to - 1, quote: "submit the report", prefix: "We will", suffix: "by Friday." });
    expect(textPieces(blocks.slice(1, 2)).map((p) => p.text)).toEqual(["We will submit the report by Friday."]);
    selection.removeAllRanges();
    expect(selectionAnchor(root, lines, selection)).toBeNull();
  });

  it("marks the quote in the block of its line, else the whole block; the active one apart", () => {
    const { root, lines } = drawBody(BODY);
    const mark = { threadId: "t1", lineStart: 2, lineEnd: 2, quote: "submit the report", prefix: "", suffix: "" };
    expect(markRange(root, lines, mark)!.toString()).toBe("submit the report");
    const gone = { ...mark, threadId: "t2", lineStart: 4, lineEnd: 4, quote: "消えた言葉" };
    expect(squash(markRange(root, lines, gone)!.toString())).toBe("実験 A を終える 実験 B");

    // With CSS highlights: two highlights, the ranges of each (nothing written into the page).
    const sets = new Map<string, Range[]>();
    vi.stubGlobal("CSS", { highlights: { set: (name: string, value: { ranges: Range[] }) => sets.set(name, value.ranges), delete: (name: string) => sets.delete(name) } });
    vi.stubGlobal("Highlight", class { ranges: Range[]; constructor(...ranges: Range[]) { this.ranges = ranges; } });
    const html = root.innerHTML;
    const owner = {};
    const drawn = drawMarks(owner, root, lines, [mark, gone], "t2");
    expect(drawn.map((d) => d.threadId)).toEqual(["t1", "t2"]);
    expect(sets.get(HIGHLIGHT)!.map((r) => squash(r.toString()))).toEqual(["submit the report", "実験 A を終える 実験 B"]);
    expect(sets.get(HIGHLIGHT_ACTIVE)!.map((r) => squash(r.toString()))).toEqual(["実験 A を終える 実験 B"]);
    expect(root.innerHTML).toBe(html);
    clearMarks(owner);
    expect(sets.size).toBe(0);
  });

  it("without CSS highlights the block's first element is tinted instead", () => {
    const { root, lines } = drawBody(BODY);
    const owner = {};
    drawMarks(owner, root, lines, [{ threadId: "t1", lineStart: 2, lineEnd: 2, quote: "submit", prefix: "", suffix: "" }], "t1");
    const tinted = root.querySelectorAll("[data-comment-block]");
    expect(tinted).toHaveLength(1);
    expect(tinted[0]!.getAttribute("data-comment-block")).toBe("active");
    clearMarks(owner, root);
    expect(root.querySelectorAll("[data-comment-block]")).toHaveLength(0);
  });
});
