/**
 * M151 (WIKI.md §28): HTML pasted into the page editor, from Notion, Word, Google Docs and web pages, made into what the
 * editor's schema reads (ui/pageEditorSchema.ts parse rules) before ProseMirror reads it:
 *
 * - Office's leftovers go: comments (Word's conditional comments too), `<o:p>` and the other namespaced elements
 *   (`o:`, `w:`, `v:`, `m:`; shapes dropped, the rest unwrapped), `<style>`, `<meta>`, `<xml>`.
 * - Google Docs' wrapper `<b style="font-weight:normal" id="docs-internal-guid-…">` is unwrapped (it is not bold). Its
 *   spans' styles (font-weight:700, font-style:italic, text-decoration:line-through) are marks by the marks' own rules.
 * - Word's list paragraphs (`class="MsoListParagraph…"`, `mso-list:l0 level2` in the style, the bullet or number in a
 *   `<span style="mso-list:Ignore">`) become flat list lines of that kind and level; nested `ul` / `ol` (also Google
 *   Docs' `ul` right inside a `ul`, `aria-level`) become flat lines too. Checkboxes (`<input type=checkbox>`,
 *   `aria-checked`, Notion's `checkbox-on` / `checkbox-off`, a leading ☐ / ☒ / `[ ]` / `[x]`) make checklist lines.
 * - Tables (Word's `MsoTable…` with paragraphs in the cells, Google Docs', Notion's, any `<table>`): a grid of one-line
 *   cells, `colspan` / `rowspan` spread over empty cells, the `thead` / `th` row (else the first row) as the header.
 * - Notion's callouts (`<aside>`, the HTML export's `<figure class="callout">` with its `.icon`, a block whose class
 *   names a callout) become callouts with their emoji; `<details><summary>` (Notion's toggles, any page) toggles. One
 *   inside another two deep at most (deeper ones give up their frame, keeping their blocks).
 * - M156 (WIKI.md §32): a callout's Notion colour (`block-color-*`) is its `tone=`; a summary holding a heading (or with
 *   Notion's heading sizes) makes a toggle heading; `<mark>` and Notion's `highlight-*_background` are highlights (the
 *   mark's own parse rules, pageEditorSchema.ts Highlight).
 * - M230 (WIKI.md §34.26): text and background colours — Notion's `highlight-red` / `highlight-red_background`, a CSS
 *   colour near one of the nine (`pasteColor`, read by the TextColor and Highlight marks' rules) — and a Notion block's
 *   colour (`block-color-*` on a paragraph, heading, list item or quote) over its line's text.
 * - 2026-12-10 (WIKI.md §27.2): a line break inside a block (`<br>`: Notion's and Google Docs' Shift+Enter, Slack, mail,
 *   Taylis's own reading view, which draws a paragraph's lines with `<br>`; a newline where the HTML keeps them) splits
 *   the line there (`lineBreaks`). ProseMirror reads a `<br>` as a space, so pasted lines ran into one and were saved
 *   so. The dialect has no break inside a block: a paragraph becomes two, a heading's rest a paragraph, a list item's
 *   rest a paragraph under it (no extra bullet, number or box), a quote two quoted lines; a trailing `<br>` (drawn as
 *   nothing) goes; a table's cell and a toggle's title stay one line (a space), code keeps its newlines.
 *
 * Pure DOM work (no editor): tests run it on the clipboard HTML of each source (tests/fixtures/paste/).
 */

const BLOCK_TAGS = new Set(["P", "DIV", "H1", "H2", "H3", "H4", "H5", "H6", "UL", "OL", "LI", "TABLE", "BLOCKQUOTE", "PRE", "FIGURE", "ASIDE", "DETAILS", "SECTION", "ARTICLE", "HR"]);
const CHECKED_MARK = /^\s*(?:\[[xX]\]|☒|☑|✅|■)\s*/u;
const OPEN_MARK = /^\s*(?:\[ \]|☐|□)\s*/u;
/** A Word list label that numbers (`1.`, `a)`, `(1)`, `①`, `一、`): a letter alone is a bullet in a symbol font. */
const ORDERED_LABEL = /^(?:[(（]?(?:\d+|[０-９]+|[a-zA-Zａ-ｚＡ-Ｚ]{1,5}|[一二三四五六七八九十]+)[.)．）、]|[(（](?:\d+|[０-９]+|[a-zA-Z]{1,5})[)）]|\d+|[０-９]+|[①-⑳])$/u;
const EMOJI_START = /^\s*((?:\p{Extended_Pictographic}|\p{Regional_Indicator}{2})(?:️|‍(?:\p{Extended_Pictographic})|\p{Emoji_Modifier})*)\s*/u;

/** The editor's HTML for pasted HTML (`depth`: callouts / toggles around the caret). */
export function pageHtmlFromPaste(html: string, depth = 0): string {
  if (typeof DOMParser === "undefined") return html;
  const doc = new DOMParser().parseFromString(html, "text/html");
  const body = doc.body;
  cleanOffice(doc, body);
  unwrapDocsWrapper(body);
  blockColors(doc, body);
  wordLists(doc, body);
  flattenLists(doc, body);
  for (const table of Array.from(body.querySelectorAll("table"))) if (!table.parentElement?.closest("table")) gridTable(doc, table);
  containers(doc, body, depth);
  lineBreaks(doc, body);
  return body.innerHTML;
}

// --- line breaks inside a block ---------------------------------------------------------------------------------------------

/** What holds one line of text the schema reads (a `<br>` in it splits it). */
const LINE_TAGS = new Set(["P", "H1", "H2", "H3", "H4", "H5", "H6", "LI", "DD", "DT", "FIGCAPTION"]);
const HEADING_TAGS = new Set(["H1", "H2", "H3", "H4", "H5", "H6"]);
/** The innermost element a `<br>` belongs to: a line, a wrapper of blocks, or a place that keeps one line or its newlines. */
const BREAK_HOLDER = "p, h1, h2, h3, h4, h5, h6, li, dd, dt, figcaption, [data-list-line], [data-toggle-title], summary, td, th, pre, blockquote, div, section, article, aside, figure, details";
/** An inline style that keeps newlines (the browser draws each as a line break). */
const KEEPS_NEWLINES = /white-space\s*:\s*(?:pre|pre-wrap|pre-line|break-spaces)\b/i;

/** Whether a fragment draws anything: text that is not only spaces, a picture, a line break. */
function drawsSomething(fragment: DocumentFragment | Element): boolean {
  return (fragment.textContent ?? "").trim() !== "" || fragment.querySelector("img, br, input") !== null;
}

/**
 * Each line break inside a block (see the module comment) as the line split there. Runs last, on the blocks the steps
 * before made (`[data-list-line]` from lists, callouts' and toggles' blocks; tables are one-line cells by then).
 */
function lineBreaks(doc: Document, body: HTMLElement): void {
  // Newlines kept by an inline style (`white-space: pre-wrap` on a span) are drawn as breaks: made `<br>` first.
  const walker = doc.createTreeWalker(body, NodeFilter.SHOW_TEXT);
  const kept: Text[] = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node as Text;
    if (!/[\r\n]/.test(text.data) || text.parentElement?.closest("pre, code, td, th")) continue;
    let keeps = false;
    for (let el = text.parentElement; el && el !== body; el = el.parentElement) {
      if (el.hasAttribute("style") && /white-space\s*:/i.test(el.getAttribute("style") ?? "")) {
        keeps = KEEPS_NEWLINES.test(el.getAttribute("style") ?? "");
        break;
      }
    }
    if (keeps) kept.push(text);
  }
  for (const text of kept) {
    const parts = text.data.replace(/\r\n?/g, "\n").split("\n");
    const nodes: Node[] = [];
    parts.forEach((part, k) => {
      if (k > 0) nodes.push(doc.createElement("br"));
      if (part) nodes.push(doc.createTextNode(part));
    });
    text.replaceWith(...nodes);
  }
  for (const br of Array.from(body.querySelectorAll("br"))) {
    if (!br.isConnected) continue;
    const holder = br.parentElement?.closest(BREAK_HOLDER) ?? null;
    const scope = holder && body.contains(holder) ? holder : body;
    if (scope.matches("pre, td, th")) continue; // code keeps its newlines; a cell is one line (gridTable)
    if (scope.matches("[data-toggle-title], summary")) {
      br.replaceWith(doc.createTextNode(" ")); // a toggle's title is one line
      continue;
    }
    let line: Element;
    if (LINE_TAGS.has(scope.tagName) || scope.hasAttribute("data-list-line") || (scope.tagName === "DIV" && !hasBlocks(scope) && !isFrame(scope))) line = scope;
    else {
      // Loose text in a wrapper (the page, a quote, a div around blocks): its run of inline nodes around the break.
      const run = inlineRun(scope, br);
      if (!run.some((node) => (node.textContent ?? "").trim() !== "" || (node instanceof Element && node.querySelector("img, input") !== null) || (node instanceof Element && (node.tagName === "IMG" || node.tagName === "INPUT")))) {
        // Only breaks between two blocks (Google Docs puts one between a list and a table): nothing to draw.
        br.remove();
        continue;
      }
      const p = doc.createElement("p");
      scope.insertBefore(p, run[0]!);
      p.append(...run);
      line = p;
    }
    splitAt(doc, line, br);
  }
}

/** Whether an element holds blocks (then it is a wrapper, not a line). */
function hasBlocks(el: Element): boolean {
  return Array.from(el.children).some((child) => BLOCK_TAGS.has(child.tagName) || child.hasAttribute("data-list-line") || isFrame(child));
}

/** A callout's or a toggle's own elements (never split: their lines are their blocks). */
function isFrame(el: Element): boolean {
  return el.hasAttribute("data-callout") || el.hasAttribute("data-callout-body") || el.hasAttribute("data-toggle");
}

/** The inline nodes of `scope` around the one that holds `br` (up to a block on either side). */
function inlineRun(scope: Element, br: Element): Node[] {
  let top: Node = br;
  while (top.parentNode && top.parentNode !== scope) top = top.parentNode;
  const isBlock = (node: Node | null) => node instanceof Element && (BLOCK_TAGS.has(node.tagName) || node.hasAttribute("data-list-line") || isFrame(node));
  let first: Node = top;
  while (first.previousSibling && !isBlock(first.previousSibling)) first = first.previousSibling;
  const run: Node[] = [];
  for (let node: Node | null = first; node && !isBlock(node); node = node.nextSibling) run.push(node);
  return run;
}

/**
 * `line` split at `br` as Enter would split it: what is before stays in a copy of the line (its marks, its kind),
 * what is after is the next line — a paragraph after a heading or a list item. A break with nothing after it is drawn
 * as nothing and goes.
 */
function splitAt(doc: Document, line: Element, br: Element): void {
  const after = doc.createRange();
  after.setStartAfter(br);
  after.setEnd(line, line.childNodes.length);
  if (!drawsSomething(after.cloneContents())) {
    br.remove();
    return;
  }
  const before = doc.createRange();
  before.setStart(line, 0);
  before.setEndBefore(br);
  const head = line.cloneNode(false) as Element;
  head.append(before.extractContents());
  br.remove();
  line.before(head);
  if (HEADING_TAGS.has(line.tagName) || line.hasAttribute("data-list-line") || line.tagName === "LI") {
    // The rest of a heading or a list item is a paragraph (no second heading, bullet, number or box).
    const rest = doc.createElement("p");
    rest.append(...Array.from(line.childNodes));
    line.replaceWith(rest);
  }
}

// --- Office ---------------------------------------------------------------------------------------------------------------

function cleanOffice(doc: Document, body: HTMLElement): void {
  const walker = doc.createTreeWalker(body, NodeFilter.SHOW_COMMENT);
  const comments: Node[] = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) comments.push(node);
  comments.forEach((node) => node.parentNode?.removeChild(node));
  for (const el of Array.from(body.querySelectorAll("style, meta, link, title, script, xml, colgroup, caption"))) el.remove();
  // Namespaced elements (`o:p`, `w:sdt`, `v:shape`, `m:oMath`): shapes and their data go, the rest keep their text.
  for (const el of Array.from(body.getElementsByTagName("*"))) {
    if (!el.tagName.includes(":") || !el.isConnected) continue;
    if (/^(v|xml):/i.test(el.tagName)) el.remove();
    else unwrap(el);
  }
  // A Word paragraph of only a no-break space is an empty line.
  for (const p of Array.from(body.querySelectorAll("p"))) if (p.textContent?.replace(/ /g, " ").trim() === "" && !p.querySelector("img")) p.textContent = "";
}

function unwrap(el: Element): void {
  el.replaceWith(...Array.from(el.childNodes));
}

/** Google Docs puts everything in a `<b style="font-weight:normal" id="docs-internal-guid-…">`: not bold. */
function unwrapDocsWrapper(body: HTMLElement): void {
  for (const b of Array.from(body.querySelectorAll('b[id^="docs-internal-guid"]'))) unwrap(b);
}

// --- lists ---------------------------------------------------------------------------------------------------------------

/** A list line element the schema reads (`div[data-list-line]`). */
function listLine(doc: Document, kind: "bullet" | "ordered" | "task", level: number, checked = false, number: number | null = null): HTMLElement {
  const line = doc.createElement("div");
  line.setAttribute("data-list-line", "");
  line.setAttribute("data-kind", kind);
  line.setAttribute("data-level", String(Math.max(0, Math.min(level, kind === "task" ? 1 : 2))));
  if (checked) line.setAttribute("data-checked", "true");
  if (number !== null) line.setAttribute("data-number", String(number));
  return line;
}

/** A leading checkbox sign in a line's text (☐, ☒, `[ ]`, `[x]`): taken out, and whether it was ticked. */
function takeCheckSign(line: Element): boolean | null {
  const walker = line.ownerDocument.createTreeWalker(line, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.textContent ?? "";
    if (text.trim() === "") continue;
    const checked = CHECKED_MARK.exec(text);
    const open = checked ? null : OPEN_MARK.exec(text);
    if (!checked && !open) return null;
    node.textContent = text.slice((checked ?? open)![0].length);
    return !!checked;
  }
  return null;
}

/** Word's list paragraphs: `mso-list:lN levelM` in the style, the bullet or number in a `mso-list:Ignore` span. */
function wordLists(doc: Document, body: HTMLElement): void {
  for (const p of Array.from(body.querySelectorAll("p"))) {
    const style = p.getAttribute("style") ?? "";
    const list = /mso-list:\s*l\d+\s+level(\d+)/i.exec(style);
    if (!list && !/MsoListParagraph/i.test(p.className)) continue;
    const ignore = Array.from(p.querySelectorAll("span")).find((span) => /mso-list:\s*ignore/i.test(span.getAttribute("style") ?? ""));
    if (!list && !ignore) continue;
    const label = (ignore?.textContent ?? "").replace(/[ \s]+/g, " ").trim();
    // The span with the label sits in an outer span (Symbol font); both go.
    let drop: Element | undefined = ignore;
    while (drop?.parentElement && drop.parentElement !== p && drop.parentElement.textContent?.trim() === drop.textContent?.trim()) drop = drop.parentElement;
    drop?.remove();
    const level = Math.max(0, Number(list?.[1] ?? 1) - 1);
    const symbolFont = /wingdings|symbol|webdings/i.test(`${ignore?.parentElement?.getAttribute("style") ?? ""} ${ignore?.getAttribute("style") ?? ""}`);
    const ordered = !symbolFont && ORDERED_LABEL.test(label);
    const digits = /\d+|[０-９]+/.exec(label)?.[0];
    const number = ordered && digits ? Number(digits.replace(/[０-９]/g, (d) => String(d.charCodeAt(0) - 0xff10))) : null;
    const tick = label === "☐" || label === "☒" || label === "☑" ? label !== "☐" : null;
    const line = listLine(doc, tick !== null ? "task" : ordered ? "ordered" : "bullet", level, tick === true, number);
    line.append(...Array.from(p.childNodes));
    const own = tick === null ? takeCheckSign(line) : null;
    if (own !== null) {
      line.setAttribute("data-kind", "task");
      line.setAttribute("data-level", String(Math.min(level, 1)));
      if (own) line.setAttribute("data-checked", "true");
      line.removeAttribute("data-number");
    }
    p.replaceWith(line);
  }
}

/**
 * Nested `ul` / `ol` as flat list lines, the marks inside kept: a list inside an item, or right inside a list (Google
 * Docs), is a level deeper; `aria-level` (Google Docs) says the level itself.
 */
function flattenLists(doc: Document, body: HTMLElement): void {
  const flatten = (list: Element, level: number): Element[] => {
    const out: Element[] = [];
    let number = list.tagName === "OL" ? Number(list.getAttribute("start") ?? 1) || 1 : null;
    for (const item of Array.from(list.children)) {
      if (item.tagName === "UL" || item.tagName === "OL") {
        out.push(...flatten(item, level + 1));
        continue;
      }
      if (item.tagName !== "LI") continue;
      // An item holding a toggle, a callout or a table (Notion's toggle lists): its blocks, not a list line.
      if (item.querySelector(":scope > details, :scope > figure, :scope > aside, :scope > table")) {
        out.push(...Array.from(item.children));
        continue;
      }
      const ariaLevel = Number(item.getAttribute("aria-level") ?? 0);
      const at = ariaLevel > 0 ? ariaLevel - 1 : level;
      const box = item.querySelector(":scope > input[type=checkbox], :scope > p > input[type=checkbox], :scope > label > input[type=checkbox]") as HTMLInputElement | null;
      const notionBox = item.querySelector(":scope > .checkbox, :scope > div > .checkbox");
      const aria = item.getAttribute("aria-checked");
      const nested: Element[] = [];
      const line = listLine(doc, list.tagName === "OL" ? "ordered" : "bullet", at, false, number);
      for (const child of Array.from(item.childNodes)) {
        if (child instanceof Element && (child.tagName === "UL" || child.tagName === "OL")) nested.push(child);
        else if (child instanceof Element && (child.tagName === "INPUT" || child === notionBox)) continue;
        else if (child instanceof Element && (child.tagName === "P" || child.tagName === "DIV" || child.tagName === "LABEL" || child.tagName === "SPAN") && !child.querySelector("ul, ol, table")) {
          // 2026-12-10: a second paragraph of an item is a line of its own (lineBreaks), not run into the first.
          if ((child.tagName === "P" || child.tagName === "DIV") && drawsSomething(line)) line.append(doc.createElement("br"));
          line.append(...Array.from(child.childNodes).filter((n) => !(n instanceof Element && n.tagName === "INPUT")));
        } else line.append(child);
      }
      const sign = box || notionBox || aria !== null ? null : takeCheckSign(line);
      const checked = box ? box.checked || box.hasAttribute("checked") : notionBox ? notionBox.classList.contains("checkbox-on") : aria !== null ? aria === "true" : sign;
      if (box || notionBox || aria !== null || sign !== null) {
        line.setAttribute("data-kind", "task");
        line.setAttribute("data-level", String(Math.min(at, 1)));
        line.removeAttribute("data-number");
        if (checked) line.setAttribute("data-checked", "true");
      }
      if (number !== null) number++;
      out.push(line);
      for (const sub of nested) out.push(...flatten(sub, at + 1));
    }
    return out;
  };
  for (const list of Array.from(body.querySelectorAll("ul, ol"))) {
    if (!list.isConnected || list.parentElement?.closest("ul, ol")) continue;
    list.replaceWith(...flatten(list, 0));
  }
}

// --- tables --------------------------------------------------------------------------------------------------------------

/**
 * A table's cells as a grid: `colspan` / `rowspan` spread (the positions a cell covers besides its own are null), the
 * header row's index (the first `thead` / all-`th` row, else 0) and the row order with the header first. Nested tables'
 * rows are not the table's. `skipHidden` leaves out rows and cells styled `display:none` (Excel's hidden rows and
 * columns, which its plain text leaves out too). Null for a table without rows. Also the composer's pasted spreadsheet
 * ranges (ui/tablePaste.ts).
 */
export function tableGrid(table: HTMLTableElement, options: { skipHidden?: boolean } = {}): { grid: Array<Array<Element | null>>; headerIndex: number; order: number[] } | null {
  const hidden = (el: Element) => options.skipHidden === true && /display\s*:\s*none/i.test(el.getAttribute("style") ?? "");
  const rows = Array.from(table.querySelectorAll("tr")).filter((tr) => tr.closest("table") === table && !hidden(tr));
  if (rows.length === 0) return null;
  const grid: Array<Array<Element | null>> = [];
  rows.forEach((tr, r) => {
    grid[r] ??= [];
    let c = 0;
    for (const cell of Array.from(tr.children)) {
      if ((cell.tagName !== "TD" && cell.tagName !== "TH") || hidden(cell)) continue;
      while (grid[r]![c] !== undefined) c++;
      const colspan = Math.max(1, Math.min(Number(cell.getAttribute("colspan") ?? 1) || 1, 50));
      const rowspan = Math.max(1, Math.min(Number(cell.getAttribute("rowspan") ?? 1) || 1, rows.length - r));
      for (let dr = 0; dr < rowspan; dr++) {
        grid[r + dr] ??= [];
        for (let dc = 0; dc < colspan; dc++) grid[r + dr]![c + dc] = dr === 0 && dc === 0 ? cell : null;
      }
      c += colspan;
    }
  });
  // The header: the rows in `thead` or of `th` cells at the top (the first of them), else the first row.
  const headerIndex = Math.max(0, rows.findIndex((tr) => tr.parentElement?.tagName === "THEAD" || (Array.from(tr.children).length > 0 && Array.from(tr.children).every((cell) => cell.tagName === "TH"))));
  const order = [headerIndex, ...grid.keys()].filter((r, k, all) => all.indexOf(r) === k);
  return { grid, headerIndex, order };
}

/**
 * A pasted table as a grid the schema reads (`table` > `tr` > `td`): every cell one line (its paragraphs joined by
 * spaces), spans spread over empty cells, the header row first, every row as wide as the widest.
 */
function gridTable(doc: Document, table: HTMLTableElement): void {
  const cells = tableGrid(table);
  if (!cells) {
    table.remove();
    return;
  }
  const { grid, headerIndex, order } = cells;
  const width = Math.max(1, ...grid.map((row) => row.length));
  const out = doc.createElement("table");
  const tbody = doc.createElement("tbody");
  out.append(tbody);
  for (const r of order) {
    const tr = doc.createElement("tr");
    for (let c = 0; c < width; c++) {
      const td = doc.createElement("td");
      const source = grid[r]?.[c] ?? null;
      if (source) {
        const align = (source as HTMLElement).style?.textAlign || source.getAttribute("align") || alignInside(source);
        if (align === "left" || align === "center" || align === "right") td.setAttribute("align", align);
        td.append(...cellLine(doc, source));
        // The header is drawn bold anyway: its cells' own bold (Word's <b>, Google Docs' font-weight:700) goes.
        if (r === headerIndex) {
          for (const bold of Array.from(td.querySelectorAll("b, strong"))) unwrap(bold);
          for (const styled of Array.from(td.querySelectorAll<HTMLElement>("[style*='font-weight']"))) styled.style.removeProperty("font-weight");
        }
      }
      tr.append(td);
    }
    tbody.append(tr);
  }
  table.replaceWith(out);
}

/** A Word cell's alignment is on its paragraph. */
function alignInside(cell: Element): string {
  const p = cell.querySelector("p, div");
  return (p as HTMLElement | null)?.style?.textAlign || p?.getAttribute("align") || "";
}

/** A cell's content as one line: its blocks' inline content joined by spaces, nested tables as their text. */
function cellLine(doc: Document, cell: Element): Node[] {
  const out: Node[] = [];
  const space = () => {
    const last = out[out.length - 1];
    if (out.length > 0 && !(last?.nodeType === 3 && /\s$/.test(last.textContent ?? ""))) out.push(doc.createTextNode(" "));
  };
  const walk = (node: Node) => {
    if (node instanceof Element && (node.tagName === "TABLE" || node.tagName === "IMG" || node.tagName === "INPUT")) {
      if (node.tagName === "TABLE") {
        space();
        out.push(doc.createTextNode((node.textContent ?? "").replace(/\s+/g, " ").trim()));
      }
      return;
    }
    if (node instanceof Element && node.tagName === "BR") return space();
    if (node instanceof Element && (BLOCK_TAGS.has(node.tagName) || node.hasAttribute("data-list-line"))) {
      space();
      node.childNodes.forEach(walk);
      return space();
    }
    if (node instanceof Element && node.querySelector("p, div, br, ul, ol, table, li, [data-list-line]")) {
      // An inline wrapper around blocks (a span around paragraphs): its blocks, its marks lost.
      node.childNodes.forEach(walk);
      return;
    }
    out.push(node);
  };
  Array.from(cell.childNodes).forEach(walk);
  while (out.length > 0 && out[0]!.nodeType === 3 && (out[0]!.textContent ?? "").trim() === "") out.shift();
  while (out.length > 0 && out[out.length - 1]!.nodeType === 3 && (out[out.length - 1]!.textContent ?? "").trim() === "") out.pop();
  return out;
}

// --- callouts and toggles -----------------------------------------------------------------------------------------------

/** Notion's callouts and `<details>` toggles as the schema's; two deep at most (with the caret's `depth`). */
function containers(doc: Document, body: HTMLElement, depth: number): void {
  const framed = (el: Element) => el.tagName === "ASIDE" || (el.tagName === "FIGURE" && el.classList.contains("callout")) || (typeof el.className === "string" && /(^|[\s-])callout(-block)?($|\s)/.test(el.className)) || el.getAttribute("role") === "note";
  // A frame whose only content is another frame (Notion's page: a callout block around a `role="note"`) is one callout.
  const isCallout = (el: Element) => framed(el) && !(el.children.length === 1 && framed(el.children[0]!) && (el.textContent ?? "").trim() === (el.children[0]!.textContent ?? "").trim());
  const convert = (el: Element, around: number) => {
    // Decided before the inner ones are made over; those first (their frames are given up when too deep).
    const frame = isCallout(el) || el.tagName === "DETAILS";
    for (const child of Array.from(el.children)) convert(child, around + (frame ? 1 : 0));
    if (!el.isConnected || !frame) return;
    if (around >= 2) {
      // Too deep for the dialect: the blocks stay, the frame goes.
      if (el.tagName === "DETAILS") el.querySelector(":scope > summary")?.replaceWith(paragraphOf(doc, el.querySelector(":scope > summary")!));
      unwrap(el);
      return;
    }
    if (el.tagName === "DETAILS") toggleOf(doc, el);
    else calloutOf(doc, el);
  };
  for (const child of Array.from(body.children)) convert(child, depth);
}

function paragraphOf(doc: Document, el: Element): HTMLElement {
  const p = doc.createElement("p");
  p.append(...Array.from(el.childNodes));
  return p;
}

/** The blocks of a container's content: loose inline content (text, spans) put in paragraphs. */
function blocksOf(doc: Document, nodes: readonly Node[]): Node[] {
  const out: Node[] = [];
  let loose: HTMLElement | null = null;
  for (const node of nodes) {
    const block = node instanceof Element && (BLOCK_TAGS.has(node.tagName) || node.hasAttribute("data-list-line") || node.hasAttribute("data-callout") || node.hasAttribute("data-toggle"));
    if (block) {
      loose = null;
      out.push(node);
      continue;
    }
    if (node.nodeType === 3 && (node.textContent ?? "").trim() === "" && !loose) continue;
    if (node instanceof Element && node.tagName === "BR") {
      loose = null;
      continue;
    }
    if (!loose) {
      loose = doc.createElement("p");
      out.push(loose);
    }
    loose.append(node);
  }
  return out.length > 0 ? out : [doc.createElement("p")];
}

function calloutOf(doc: Document, el: Element): void {
  // The icon: Notion's `.icon` (an emoji, or an image with its emoji as alt), else an emoji the text starts with.
  let icon: string | null = null;
  const iconEl = el.querySelector(".icon, .notion-record-icon, [class*='callout-icon']");
  if (iconEl) {
    icon = (iconEl.textContent ?? "").trim() || iconEl.querySelector("img")?.getAttribute("alt")?.trim() || null;
    // The icon's own wrapper (Notion's export: a div around it) goes with it.
    let drop: Element = iconEl;
    while (drop.parentElement && drop.parentElement !== el && (drop.parentElement.textContent ?? "").trim() === (drop.textContent ?? "").trim()) drop = drop.parentElement;
    drop.remove();
  }
  if (!icon) {
    const walker = doc.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = node.textContent ?? "";
      if (text.trim() === "") continue;
      const match = EMOJI_START.exec(text);
      if (match) {
        icon = match[1]!;
        node.textContent = text.slice(match[0].length);
      }
      break;
    }
  }
  // Notion's export puts the content in one div beside the icon: its children are the blocks.
  let content = Array.from(el.childNodes);
  if (content.filter((n) => !(n.nodeType === 3 && (n.textContent ?? "").trim() === "")).length === 1 && content.find((n) => n instanceof Element)?.nodeName === "DIV") {
    const only = content.find((n) => n instanceof Element) as Element;
    if (!only.hasAttribute("data-list-line")) content = Array.from(only.childNodes);
  }
  const callout = doc.createElement("div");
  callout.setAttribute("data-callout", "");
  callout.setAttribute("data-icon", icon ?? "💡");
  // M156: Notion's colour (`block-color-blue_background`, `block-color-red`) as the callout's.
  const color = colorOf(el);
  if (color) callout.setAttribute("data-color", color);
  const inner = doc.createElement("div");
  inner.setAttribute("data-callout-body", "");
  inner.append(...blocksOf(doc, content));
  callout.append(inner);
  el.replaceWith(callout);
}

/** M156: the colours a callout may have (canvas_markdown.json `m156.tones`). */
const CALLOUT_COLORS = new Set(["gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red"]);

// --- M230: colours of pasted text -----------------------------------------------------------------------------------------

/**
 * M230: a Notion block's colour on its line (`<p class="block-color-red">`, a heading, a list item, a quote; a callout's
 * is its `tone=`): its text, up to the first block inside it, in that colour (a text colour, or a highlight for a
 * background), as the sync writes it (NOTION_SYNC.md §4.4).
 */
function blockColors(doc: Document, body: HTMLElement): void {
  for (const el of Array.from(body.querySelectorAll("p, h1, h2, h3, h4, h5, h6, li, blockquote, summary"))) {
    if (!/(?:^|\s)block-color-/.test(typeof el.className === "string" ? el.className : "") || el.closest("aside, figure.callout, .callout")) continue;
    const text = pasteColor(el, "text");
    const background = pasteColor(el, "background");
    if (!text && !background) continue;
    let wrapper: Element | null = null;
    for (const node of Array.from(el.childNodes)) {
      if (node instanceof Element && BLOCK_TAGS.has(node.tagName)) break;
      if (!wrapper) {
        wrapper = doc.createElement(text ? "span" : "mark");
        if (text) wrapper.className = "tc";
        wrapper.setAttribute("data-color", (text ?? background)!);
        el.insertBefore(wrapper, node);
      }
      wrapper.append(node);
    }
  }
}

type ColorKind = "text" | "background";

/**
 * M230 (WIKI.md §34.26): the colour (one of the nine, apps/shared/inline-format.json `color.names`) a pasted element
 * gives its text (`text`) or its text's background (`background`), else null. Read in this order: the editor's own
 * `data-color` (a `<mark>` is a background, a `span.tc` a text colour); Notion's classes (`highlight-red`,
 * `highlight-red_background`, `block-color-…`; `default` is none); a CSS `color` / `background-color` / `background`
 * or `<font color>`: Notion's own values (the palettes before and since 2023, light and dark) by name, any other colour
 * by its hue — black, white, grays and faint tints are none (Google Docs and Word put `color: #000000` and
 * `background-color: transparent` on every run).
 */
export function pasteColor(el: Element, kind: ColorKind): string | null {
  const own = el.getAttribute("data-color");
  if (own !== null && el.matches("mark, span.tc")) return CALLOUT_COLORS.has(own) && (kind === "background") === (el.tagName === "MARK") ? own : null;
  const notion = /(?:^|\s)(?:highlight|block-color)-([a-z]+?)(_background)?(?:\s|$)/.exec(typeof el.className === "string" ? el.className : "");
  if (notion) return CALLOUT_COLORS.has(notion[1]!) && (kind === "background") === !!notion[2] ? notion[1]! : null;
  // A link's own blue (Google Docs' #1155cc on the run inside every link) is no colour of the text.
  if (kind === "text" && el.closest("a")) return null;
  const style = el.getAttribute("style") ?? "";
  const value = kind === "text" ? (el.tagName === "FONT" ? el.getAttribute("color") : styleValue(style, "color")) : (styleValue(style, "background-color") ?? styleValue(style, "background"));
  return value ? cssColorName(value, kind) : null;
}

/** A declaration's value in an inline style (`color` does not match `background-color`). */
function styleValue(style: string, property: string): string | null {
  const match = new RegExp(`(?:^|;)\\s*${property}\\s*:\\s*([^;]+)`, "i").exec(style);
  return match ? match[1]!.replace(/!important/i, "").trim() : null;
}

/** Notion's colours as it draws them (light and dark; 2023's palette and the one before), by kind and name. */
const NOTION_COLORS: Record<ColorKind, Record<string, string[]>> = {
  text: {
    gray: ["#787774", "#9b9b9b", "#9b9a97", "#979a9b"], brown: ["#9f6b53", "#ba856f", "#64473a", "#937264"], orange: ["#d9730d", "#c77d48", "#ffa344"],
    yellow: ["#cb912f", "#ca9849", "#dfab01", "#ffdc49"], green: ["#448361", "#529e72", "#0f7b6c", "#4dab9a"], blue: ["#337ea9", "#379ad3", "#0b6e99", "#529cca"],
    purple: ["#9065b0", "#9d68d3", "#6940a5", "#9a6dd7"], pink: ["#c14c8a", "#d15796", "#ad1a72", "#e255a1"], red: ["#d44c47", "#df5452", "#e03e3e", "#ff7369"],
  },
  background: {
    gray: ["#f1f1ef", "#2f2f2f", "#ebeced", "#454b4e"], brown: ["#f4eeee", "#4a3228", "#e9e5e3", "#434040"], orange: ["#fbecdd", "#5c3b23", "#faebdd", "#594a3a"],
    yellow: ["#fbf3db", "#564328", "#59563b"], green: ["#edf3ec", "#243d30", "#ddedea", "#354c4b"], blue: ["#e7f3f8", "#143a4e", "#ddebf1", "#364954"],
    purple: ["#f6f3f9", "#3c2d49", "#eae4f2", "#443f57"], pink: ["#faf1f5", "#4e2c3c", "#f4dfeb", "#533b4c"], red: ["#fdebec", "#522e2a", "#fbe4e4", "#594141"],
  },
};

const CSS_NAMES: Record<string, string> = { red: "#ff0000", orange: "#ffa500", yellow: "#ffff00", green: "#008000", lime: "#00ff00", blue: "#0000ff", purple: "#800080", pink: "#ffc0cb", brown: "#a52a2a", magenta: "#ff00ff", fuchsia: "#ff00ff", cyan: "#00ffff", navy: "#000080", teal: "#008080", maroon: "#800000", olive: "#808000", gold: "#ffd700" };

/** A CSS colour as [r, g, b] (0–255), or null (transparent, faint, or not a colour this reads). */
function parseCssColor(value: string): [number, number, number] | null {
  const text = value.trim().toLowerCase();
  const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})\b/.exec(CSS_NAMES[text] ?? text);
  if (hex) {
    const h = hex[1]!.length === 3 ? hex[1]!.replace(/./g, (c) => c + c) : hex[1]!;
    return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
  }
  const rgb = /^rgba?\(\s*(\d+(?:\.\d+)?)[\s,]+(\d+(?:\.\d+)?)[\s,]+(\d+(?:\.\d+)?)(?:\s*[,/]\s*([\d.]+%?))?\s*\)/.exec(text);
  if (!rgb) return null;
  const alpha = rgb[4] === undefined ? 1 : rgb[4].endsWith("%") ? Number(rgb[4].slice(0, -1)) / 100 : Number(rgb[4]);
  if (alpha < 0.5) return null;
  return [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])].map((c) => Math.min(255, Math.round(c))) as [number, number, number];
}

/** The name of a pasted CSS colour (see pasteColor), or null. */
export function cssColorName(value: string, kind: ColorKind): string | null {
  const rgb = parseCssColor(value);
  if (!rgb) return null;
  for (const [name, list] of Object.entries(NOTION_COLORS[kind])) {
    for (const hex of list) {
      const known = parseCssColor(hex)!;
      if (known.every((c, k) => Math.abs(c - rgb[k]!) <= 6)) return name;
    }
  }
  const [r, g, b] = rgb.map((c) => c / 255) as [number, number, number];
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const light = (max + min) / 2;
  const chroma = max - min;
  const saturation = chroma === 0 ? 0 : chroma / (1 - Math.abs(2 * light - 1));
  // Grays, black and white, and the faintest tints are not colours here.
  if (saturation < 0.3 || chroma < 0.12 || (kind === "background" && light > 0.96)) return null;
  let hue = chroma === 0 ? 0 : max === r ? ((g - b) / chroma) % 6 : max === g ? (b - r) / chroma + 2 : (r - g) / chroma + 4;
  hue = (hue * 60 + 360) % 360;
  // Dark oranges and dark yellows (Google Docs' 「濃い黄色 3」 #7f6000) read as brown.
  if (hue >= 10 && hue < 52 && light < 0.33) return "brown";
  if (hue < 15 || hue >= 345) return "red";
  if (hue < 42) return "orange";
  if (hue < 70) return "yellow";
  if (hue < 165) return "green";
  if (hue < 255) return "blue";
  if (hue < 290) return "purple";
  return "pink";
}

/**
 * M156: a Notion block's colour from its class (`block-color-blue_background`, `block-color-red`), else null. Gray is
 * Notion's own callout colour (every new callout has it): no colour, so the icon decides as before.
 */
function colorOf(el: Element): string | null {
  const match = /(?:^|\s)block-color-([a-z]+?)(?:_background)?(?:\s|$)/.exec(typeof el.className === "string" ? el.className : "");
  return match && match[1] !== "gray" && CALLOUT_COLORS.has(match[1]!) ? match[1]! : null;
}

/**
 * M156: a toggle heading's level from its summary: a heading element in it (`<summary><h2>`), or Notion's export's
 * heading sizes on the summary itself (1.875em, 1.5em, 1.25em). Null for a plain toggle.
 */
function summaryHeading(summary: Element): number | null {
  const heading = summary.querySelector(":scope > h1, :scope > h2, :scope > h3, :scope > h4, :scope > h5, :scope > h6");
  if (heading) return Math.min(Number(heading.tagName.slice(1)), 3);
  const size = /font-size:\s*([\d.]+)em/i.exec(summary.getAttribute("style") ?? "");
  if (!size) return null;
  const em = Number(size[1]);
  return em >= 1.75 ? 1 : em >= 1.4 ? 2 : em >= 1.2 ? 3 : null;
}

function toggleOf(doc: Document, el: Element): void {
  const summary = el.querySelector(":scope > summary");
  const toggle = doc.createElement("div");
  toggle.setAttribute("data-toggle", "");
  const level = summary ? summaryHeading(summary) : null;
  if (level) toggle.setAttribute("data-heading", String(level));
  const title = doc.createElement("div");
  title.setAttribute("data-toggle-title", "");
  if (summary) {
    // The title is one line: a summary's blocks give their inline content.
    for (const node of Array.from(summary.childNodes)) {
      if (node instanceof Element && BLOCK_TAGS.has(node.tagName)) title.append(...Array.from(node.childNodes), doc.createTextNode(" "));
      else title.append(node);
    }
    summary.remove();
  }
  toggle.append(title, ...blocksOf(doc, Array.from(el.childNodes)));
  el.replaceWith(toggle);
}
