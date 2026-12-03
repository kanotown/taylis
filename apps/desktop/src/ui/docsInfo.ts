/**
 * M224 (WIKI.md §34.3-6): pure rules of 「⌘K のページ」 and 「ページの情報」.
 *
 * - ⌘K finds Docs pages in the tree on this device (no server call) by the shared jump-match rule
 *   (apps/shared/jump-match.json, as the conversations and the phones' 「移動・検索」): by the title as it shows (an untitled
 *   page by 「無題」), at most 8, each with where it is (its ancestors here, root first).
 * - The character and word counts of 「ページの情報」 are of the text a reader sees: without the task markers and boxes, the
 *   container lines (`::: callout` … `:::`), `[[toc]]`, a callout's colour word, a toggle heading's #s, the highlight's
 *   `==`, the Markdown signs (as the server's `reading_text` and the previews), a mention as its name.
 */
import type { PageItem } from "../api/types";
import { ancestorIds } from "../sync/wikiTree";
import { stripTaskMarkers } from "./canvasMarkers";
import { pageTitle } from "./docsActions";
import { rankItems } from "./jumpMatch";
import { plainText } from "./markdown";

export const JUMP_PAGE_LIMIT = 8;
/** ⌘K with nothing typed: this many of my recent pages. */
export const SWITCHER_RECENT = 5;
/** The sidebar's 「最近」 until 「もっと見る」. */
export const SIDEBAR_RECENT = 5;

export interface PageHit {
  page: PageItem;
  /** The titles of its ancestors here, root first, 「 / 」 between ("" at the top level). */
  path: string;
}

/** Where a page is: its ancestors' titles in the tree here (one I cannot read is not there, and ends the chain). */
export function pagePath(pages: ReadonlyMap<string, PageItem>, pageId: string, untitled: string): string {
  return ancestorIds(pages, pageId).map((id) => pageTitle(pages.get(id), untitled)).join(" / ");
}

/** ⌘K: the pages of the tree whose title matches, by the jump-match rule (never a database row or a template). */
export function jumpPages(query: string, pages: ReadonlyMap<string, PageItem>, untitled: string, limit = JUMP_PAGE_LIMIT): PageHit[] {
  if (!query.trim()) return [];
  const items = [...pages.values()]
    .filter((page) => page.kind !== "row" && !page.is_template && !page.deleted_at)
    .map((page) => {
      const title = pageTitle(page, untitled);
      return { id: page.id, title, names: [title], page };
    });
  return rankItems(query, items).slice(0, limit).map(({ page }) => ({ page, path: pagePath(pages, page.id, untitled) }));
}

const OPENER = /^:::[ \t]*(callout|toggle)(?:[ \t]+(.*?))?[ \t]*$/;
const CLOSE = /^:::[ \t]*$/;
const TOC = /^\[\[toc\]\][ \t]*$/;
const FENCE = /^\s*(```|~~~)/;
// A checklist item's box (`- [ ] `, `1. [x] `): not text.
const CHECKBOX = /^(\s*(?:[-*+•]|\d{1,3}\.)\s+)\[[ xX]\]\s+/;
const HIGHLIGHT = /==(?![\s=])((?:\\.|[^=\n\\])*?(?:\\.|[^\s=\\]))==/g;

/** The body as a reader sees it, one paragraph per line (mentions as `<@id>`: see `readingText`). */
function withoutSigns(body: string): string {
  const out: string[] = [];
  let fence: string | null = null;
  for (const line of stripTaskMarkers(body).split("\n")) {
    const opened = FENCE.exec(line);
    if (fence !== null) {
      if (opened && opened[1] === fence) fence = null;
      else out.push(line);
      continue;
    }
    if (opened) {
      fence = opened[1]!;
      continue;
    }
    const container = OPENER.exec(line);
    if (container) {
      const rest = (container[2] ?? "").trim();
      const shown = container[1] === "callout" ? rest.replace(/(?:^|[ \t]+)tone=[a-z]+$/, "").trim() : rest.replace(/^#{1,3}[ \t]+(?=\S)/, "");
      if (shown) out.push(shown);
      continue;
    }
    if (CLOSE.test(line) || TOC.test(line)) continue;
    out.push(line.replace(CHECKBOX, "$1").replace(HIGHLIGHT, "$1"));
  }
  return out.join("\n");
}

/** The text of a body as a reader sees it, mentions by their names (`nameOf` an unknown one: 「@」 alone). */
export function readingText(body: string, nameOf: (userId: string) => string | null = () => null): string {
  return plainText(withoutSigns(body), Number.MAX_SAFE_INTEGER)
    .replace(/<@group:([0-9a-fA-F-]{36})>/g, "@")
    .replace(/<@([0-9a-fA-F-]{36})>/g, (_, id: string) => `@${nameOf(id) ?? ""}`)
    .replace(/<!(\w+)>/g, "@$1");
}

type Segmenter = { segment(text: string): Iterable<{ segment: string; isWordLike?: boolean }> };
type SegmenterClass = new (locale: string, options: { granularity: "grapheme" | "word" }) => Segmenter;

function segmenter(granularity: "grapheme" | "word"): Segmenter | null {
  const Ctor = (Intl as unknown as { Segmenter?: SegmenterClass }).Segmenter;
  return Ctor ? new Ctor("ja", { granularity }) : null;
}

/**
 * Characters (what shows as one, without spaces and line breaks) and words (Intl.Segmenter's words: a Japanese
 * sentence is split by its dictionary, English by spaces; without it, the runs between spaces).
 */
export function textCounts(text: string): { chars: number; words: number } {
  const graphemes = segmenter("grapheme");
  let chars = 0;
  if (graphemes) {
    for (const { segment } of graphemes.segment(text)) if (segment.trim()) chars += 1;
  } else {
    for (const ch of text) if (ch.trim()) chars += 1;
  }
  const words = segmenter("word");
  let count = 0;
  if (words) {
    for (const part of words.segment(text)) if (part.isWordLike) count += 1;
  } else {
    count = text.split(/\s+/).filter(Boolean).length;
  }
  return { chars, words: count };
}
