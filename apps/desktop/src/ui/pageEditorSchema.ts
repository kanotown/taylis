/**
 * M150 (WIKI.md §22.6, §27): the 見たまま page editor's nodes, marks, keys and input rules (TipTap 3). The node types
 * are one to one with the blocks ui/pageMarkdown.ts reads; every block node carries its source attributes (`src`,
 * `sig`, `eol`, never drawn, dropped when a node is split off or made anew). Kept apart from PageEditor.tsx so tests
 * can build the editor without React; both are in the editor's lazy chunk.
 *
 * Drawn by the page (React, through portals the host renders: ui/PageEditor.tsx): page links, emoji, images, embedded
 * databases, display math's preview and callout icons. Lists are flat lines (`listLine`: bullet / ordered / task, level
 * 0–2) with their markers worked out as the renderer does (pageMarkdown.listRun) and put on their elements.
 *
 * M151 (WIKI.md §28): tables are rows of cells edited in place (ui/pageEditorTable.ts; 「表を編集」 still opens the
 * table dialog), ⌘⇧↑ / ⌘⇧↓ move blocks (ui/pageEditorBlocks.ts).
 * M154 (WIKI.md §30.1): Esc selects blocks (ui/pageEditorSelection.ts); ↑ on the first line and ← at the very start
 * go to the page's title; Backspace at the very start does nothing.
 * M155 (WIKI.md §30.2): Enter inside a heading leaves the rest as a paragraph (at its start: an empty line above it);
 * Shift+Enter is Enter (the dialect has no line break inside a block); ⌘/ opens the 「変換」 list (the host).
 */
import { Extension, InputRule, type JSONContent, Mark, markInputRule, Node, textblockTypeInputRule, wrappingInputRule, type Editor, type NodeViewRenderer } from "@tiptap/core";
import { Blockquote } from "@tiptap/extension-blockquote";
import { CodeBlock, type CodeBlockOptions } from "@tiptap/extension-code-block";
import { Document } from "@tiptap/extension-document";
import { Heading } from "@tiptap/extension-heading";
import { Paragraph } from "@tiptap/extension-paragraph";
import { Text } from "@tiptap/extension-text";
import { UndoRedo } from "@tiptap/extensions/undo-redo";
import { Fragment, type Node as PMNode, type NodeType, Slice } from "@tiptap/pm/model";
import { NodeSelection, Plugin, PluginKey, Selection, TextSelection, type Transaction } from "@tiptap/pm/state";
import { AddMarkStep, RemoveMarkStep, ReplaceStep } from "@tiptap/pm/transform";
import { Decoration, DecorationSet } from "@tiptap/pm/view";
import type { ReactNode } from "react";

import { CODE_LANGUAGES } from "./codeLanguages";
import { calloutTone, type ImageAlign, listMarker } from "./markdown";
import { stepBlocks } from "./pageEditorBlocks";
import { BlockSelectionKeys } from "./pageEditorSelection";
import { stepCell, tableShape, verticalCell } from "./pageEditorTable";
import { fileLine, imageFragmentText, listRun, pageToDoc, type RichNode, serializePage, type SourceView } from "./pageMarkdown";
import { pasteColor } from "./pagePaste";
import { InlineCode, OnlyBold, OnlyItalic, OnlyLink, OnlyStrike } from "./RichEditor";

/** What the React side keeps of the editor's DOM: an element and what to draw into it (createPortal). */
export class PortalRegistry {
  private readonly items = new Map<string, { dom: HTMLElement; node: ReactNode }>();
  private readonly listeners = new Set<() => void>();
  version = 0;

  set(key: string, dom: HTMLElement, node: ReactNode): void {
    this.items.set(key, { dom, node });
    this.emit();
  }

  delete(key: string): void {
    if (this.items.delete(key)) this.emit();
  }

  entries(): Array<[string, { dom: HTMLElement; node: ReactNode }]> {
    return [...this.items.entries()];
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  private emit(): void {
    this.version += 1;
    for (const listener of this.listeners) listener();
  }
}

/** What the nodes ask of the page around the editor. */
export interface PageEditorHost {
  portals: PortalRegistry;
  /** The originals of the document as read (M151: blocks moved keep their source where it reads the same). */
  sources: SourceMap;
  render: {
    pageLink(id: string, label: string): ReactNode;
    emoji(md: string): ReactNode;
    /** M156: `layout` — the width and alignment it is drawn at, and whether its caption (the alt) is drawn under it. */
    image(attachmentId: string, alt: string, layout?: ImageLayout): ReactNode;
    /** M222: `setView` (an editable page) points the embed at another view (`#view=`; null: the database's first). */
    embed(pageId: string, viewId: string | null, setView?: (viewId: string | null) => void): ReactNode;
    /** M156: a bookmark's card (a URL alone in its paragraph); M223: an allowed provider's click-to-load embed. */
    bookmark(url: string): ReactNode;
    /** M223: a file block (`[name](attachment:<id>)` on its line), drawn by its type. */
    file(attachmentId: string, name: string): ReactNode;
    math(tex: string): ReactNode;
    /** M151: inline math (KaTeX; TeX it cannot read shows as text in the error colour). */
    inlineMath(tex: string): ReactNode;
    /** M233: a date mention's chip (its words for the reader, a bell when I have a reminder on it). */
    date(value: string): ReactNode;
    calloutIcon(icon: string | null): ReactNode;
  };
  /** M156: an image block with its caption field, resize handles and alignment (the page editor draws it). */
  imageBlock(attrs: ImageAttrs, getPos: () => number | undefined): ReactNode;
  /** M156: the table of contents of the document being edited. */
  toc(): ReactNode;
  /** M222: an embed's view (`#view=<id>`; null: none, the database's first view), written with the next save (left out: an embed keeps its view). */
  setEmbedView?(getPos: () => number | undefined, viewId: string | null): void;
  /** M156: a code block's text copied (its 「コピー」 button). */
  copyText(text: string): void;
  /** `@name` of a mention (its Markdown: `<@id>`, `<@group:id>`, `<!channel>`). */
  mentionLabel(md: string): string;
  /** Whether `:name:` is an emoji the renderer draws. */
  isEmoji(name: string): boolean;
  pickIcon(pos: number, anchor: HTMLElement): void;
  /** M151: the TeX of the inline math at `pos`, in its box. */
  editMath(pos: number): void;
  /** M233: the date chip at `pos` clicked: its panel (the date and time, my reminders on it). */
  editDate(pos: number): void;
  /** ⌘S: save now. */
  save(): void;
  /** ⌘K: the link of the selection. */
  link(): void;
  /** M154: ↑ on the body's first line (or ← at its very start): the caret to the end of the page's title. */
  focusTitle(): void;
  /** M155: ⌘/ — the 「変換」 list for the caret's block (or the selected blocks). */
  turnMenu(): void;
  text: { placeholder: string; editTable: string; raw: string; toggleOpen: string; toggleClose: string; checkbox: string; changeIcon: string; untitledToggle: string; codeLanguage: string; plainText: string; copyCode: string; copied: string; wrapCode: string };
  /** Whether the editor may change things (false: read only). */
  editable(): boolean;
}

/** M156: how an image is drawn (its fragment `#w=60&align=center` and its caption). */
export interface ImageLayout {
  width: number | null;
  align: ImageAlign | null;
  /** Whether the caption (the alt) is drawn under it (the editor draws its own field instead). */
  caption: boolean;
}

/** M156: an image node's attributes. */
export interface ImageAttrs {
  attachmentId: string;
  alt: string;
  width: number | null;
  align: ImageAlign | null;
}

// --- source attributes ------------------------------------------------------------------------------------------------

const sourceAttrs = () => ({
  src: { default: null, rendered: false, keepOnSplit: false },
  sig: { default: null, rendered: false, keepOnSplit: false },
  eol: { default: "\n", rendered: false, keepOnSplit: false },
});
const lineAttrs = () => ({ ...sourceAttrs(), markers: { default: "", rendered: false, keepOnSplit: false } });
const containerAttrs = () => ({
  ...sourceAttrs(),
  openSrc: { default: null, rendered: false, keepOnSplit: false },
  openEol: { default: "\n", rendered: false, keepOnSplit: false },
  closeSrc: { default: null, rendered: false, keepOnSplit: false },
});
/** A node's attributes without the tie to any text it was read from (a new line, a pasted block). */
export function untied(attrs: Record<string, unknown>): Record<string, unknown> {
  const out = { ...attrs };
  for (const key of ["src", "sig", "openSrc", "closeSrc"]) if (key in out) out[key] = null;
  if ("markers" in out) out.markers = "";
  if ("eol" in out) out.eol = "\n";
  if ("openEol" in out) out.openEol = "\n";
  return out;
}

let viewCounter = 0;
const nextKey = () => `pe${(++viewCounter).toString(36)}`;

/**
 * An atom drawn by React into its element (a portal); events inside it are its own (`ownEvents`: all, none, or M156
 * those inside the elements marked `data-pe-own`: an image's caption field and handles).
 */
function portalView(host: PageEditorHost, tag: "span" | "div", className: string, draw: (node: PMNode, getPos: () => number | undefined) => ReactNode, ownEvents: boolean | "marked" = true): NodeViewRenderer {
  return ({ node, getPos }) => {
    const dom = document.createElement(tag);
    dom.className = className;
    dom.contentEditable = "false";
    const key = nextKey();
    let current = node;
    host.portals.set(key, dom, draw(node, getPos));
    return {
      dom,
      update(next) {
        if (next.type !== current.type) return false;
        if (next.attrs === current.attrs || next.eq(current)) return true;
        current = next;
        host.portals.set(key, dom, draw(next, getPos));
        return true;
      },
      destroy() {
        host.portals.delete(key);
      },
      stopEvent: (event) => {
        if (event.type.startsWith("drag") || event.type === "drop") return false;
        if (ownEvents === "marked") return event.target instanceof Element && !!event.target.closest("[data-pe-own]");
        return ownEvents;
      },
      ignoreMutation: () => true,
    };
  };
}

// --- block nodes --------------------------------------------------------------------------------------------------------

const PageParagraph = Paragraph.extend({ addAttributes: lineAttrs });

const PageHeading = Heading.extend({
  addAttributes() {
    return { ...this.parent?.(), ...lineAttrs() };
  },
}).configure({ levels: [1, 2, 3, 4] });

/** A list line: `kind` bullet / ordered / task, `level` 0–2 (tasks 0–1), `number` the number a numbered run starts at. */
export const ListLine = Node.create<{ host: PageEditorHost }>({
  name: "listLine",
  group: "block",
  content: "inline*",
  defining: true,
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: () => ({
    kind: { default: "bullet", parseHTML: (el) => el.getAttribute("data-kind") ?? "bullet", renderHTML: (attrs) => ({ "data-kind": attrs.kind }) },
    level: { default: 0, parseHTML: (el) => Number(el.getAttribute("data-level") ?? 0) || 0, renderHTML: (attrs) => ({ "data-level": attrs.level }) },
    number: { default: null, keepOnSplit: false, parseHTML: (el) => (el.getAttribute("data-number") ? Number(el.getAttribute("data-number")) : null), renderHTML: (attrs) => (attrs.number != null ? { "data-number": attrs.number } : {}) },
    checked: { default: false, keepOnSplit: false, parseHTML: (el) => el.getAttribute("data-checked") === "true", renderHTML: (attrs) => (attrs.checked ? { "data-checked": "true" } : {}) },
    ...lineAttrs(),
  }),
  parseHTML: () => [{ tag: "div[data-list-line]" }],
  renderHTML: ({ HTMLAttributes }) => ["div", { ...HTMLAttributes, "data-list-line": "" }, 0],
  addNodeView() {
    const host = this.options.host;
    return ({ node, getPos, editor }) => {
      const dom = document.createElement("div") as ListLineElement;
      dom.setAttribute("data-list-line", "");
      const marker = document.createElement("span");
      marker.className = "pe-marker";
      marker.contentEditable = "false";
      const content = document.createElement("div");
      content.className = "pe-line-text";
      dom.append(marker, content);
      let current = node;
      listElements.set(node, dom);
      let box: HTMLInputElement | null = null;
      /** The marker, drawn level and group start the list plugin worked out for this line (as the renderer draws it). */
      let shown = { marker: "•", level: node.attrs.level as number, groupStart: false };
      const place = () => {
        dom.setAttribute("data-level", String(shown.level));
        dom.style.setProperty("--pe-level", String(shown.level));
        dom.toggleAttribute("data-group-start", shown.groupStart);
        if (current.attrs.kind !== "task") marker.textContent = shown.marker;
      };
      dom.pageListMarker = (next) => {
        if (next.marker === shown.marker && next.level === shown.level && next.groupStart === shown.groupStart) return;
        shown = next;
        place();
      };
      const draw = (next: PMNode) => {
        dom.setAttribute("data-kind", next.attrs.kind);
        if (next.attrs.kind === "task") {
          if (!box) {
            marker.textContent = "";
            box = document.createElement("input");
            box.type = "checkbox";
            box.setAttribute("aria-label", host.text.checkbox);
            box.addEventListener("mousedown", (event) => event.preventDefault());
            box.addEventListener("click", (event) => {
              event.preventDefault();
              const pos = getPos();
              if (pos === undefined || !host.editable()) return;
              const at = editor.state.doc.nodeAt(pos);
              if (!at) return;
              editor.view.dispatch(editor.state.tr.setNodeMarkup(pos, undefined, { ...at.attrs, checked: !at.attrs.checked }));
            });
            marker.append(box);
          }
          box.checked = !!next.attrs.checked;
          dom.toggleAttribute("data-done", !!next.attrs.checked);
        } else {
          box?.remove();
          box = null;
          dom.removeAttribute("data-done");
        }
        place();
      };
      draw(node);
      return {
        dom,
        contentDOM: content,
        update(next) {
          if (next.type !== current.type) return false;
          const before = current;
          current = next;
          listElements.set(next, dom);
          if (next.attrs !== before.attrs) draw(next);
          return true;
        },
        stopEvent: (event) => event.target instanceof globalThis.Node && marker.contains(event.target),
        ignoreMutation: (mutation) => mutation.type !== "selection" && ((mutation.type === "attributes" && mutation.target === dom) || marker.contains(mutation.target)),
      };
    };
  },
});

/** A quote holds lines and list lines (apps/shared/lists.json `quoted`). */
const PageQuote = Blockquote.extend({
  content: "(paragraph | listLine)+",
  addAttributes: sourceAttrs,
});

/**
 * A code block. M156 (WIKI.md §32): a bar above it with its language (a select: the fence's language, written when it
 * is changed), 「折り返す」 (this screen only, never written) and 「コピー」 (its text).
 */
const PageCode = CodeBlock.extend<CodeBlockOptions & { host: PageEditorHost }>({
  addOptions() {
    return { ...this.parent!(), host: null as unknown as PageEditorHost };
  },
  addAttributes() {
    return { ...this.parent?.(), ...sourceAttrs() };
  },
  addNodeView() {
    const host = this.options.host;
    return ({ node, getPos, editor }) => {
      const dom = document.createElement("div");
      dom.className = "pe-code";
      const bar = document.createElement("div");
      bar.className = "pe-code-bar";
      bar.contentEditable = "false";
      const select = document.createElement("select");
      select.className = "pe-code-language";
      select.setAttribute("aria-label", host.text.codeLanguage);
      const wrap = document.createElement("button");
      wrap.type = "button";
      wrap.className = "pe-code-button";
      wrap.textContent = host.text.wrapCode;
      wrap.setAttribute("aria-pressed", "false");
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "pe-code-button";
      copy.textContent = host.text.copyCode;
      bar.append(select, wrap, copy);
      const pre = document.createElement("pre");
      pre.spellcheck = false;
      const code = document.createElement("code");
      pre.append(code);
      dom.append(bar, pre);
      let current = node;
      const options = (language: string | null) => {
        select.replaceChildren();
        const known = CODE_LANGUAGES.some((entry) => entry.id === language);
        const entries = [{ id: "", label: host.text.plainText }, ...CODE_LANGUAGES, ...(language && !known ? [{ id: language, label: language }] : [])];
        for (const entry of entries) {
          const option = document.createElement("option");
          option.value = entry.id;
          option.textContent = entry.label;
          select.append(option);
        }
        select.value = language ?? "";
      };
      options(node.attrs.language ?? null);
      select.disabled = !host.editable();
      select.addEventListener("change", () => {
        const pos = getPos();
        if (pos === undefined || !host.editable()) return;
        const at = editor.state.doc.nodeAt(pos);
        if (!at) return;
        editor.view.dispatch(editor.state.tr.setNodeMarkup(pos, undefined, { ...at.attrs, language: select.value || null }));
      });
      wrap.addEventListener("mousedown", (event) => event.preventDefault());
      wrap.addEventListener("click", () => {
        const on = !dom.hasAttribute("data-wrap");
        dom.toggleAttribute("data-wrap", on);
        wrap.setAttribute("aria-pressed", String(on));
      });
      copy.addEventListener("mousedown", (event) => event.preventDefault());
      copy.addEventListener("click", () => {
        host.copyText(current.textContent);
        copy.textContent = host.text.copied;
        setTimeout(() => (copy.textContent = host.text.copyCode), 1200);
      });
      return {
        dom,
        contentDOM: code,
        update(next) {
          if (next.type !== current.type) return false;
          if (next.attrs.language !== current.attrs.language) options(next.attrs.language ?? null);
          current = next;
          return true;
        },
        stopEvent: (event) => event.target instanceof globalThis.Node && bar.contains(event.target),
        ignoreMutation: (mutation) => mutation.type !== "selection" && ((mutation.type === "attributes" && mutation.target === dom) || bar.contains(mutation.target)),
      };
    };
  },
}).configure({ defaultLanguage: null, HTMLAttributes: { spellcheck: "false" } });

/** Display math: its TeX edited as text, the formula drawn under it. */
export const MathBlock = Node.create<{ host: PageEditorHost }>({
  name: "mathBlock",
  group: "block",
  content: "text*",
  marks: "",
  code: true,
  defining: true,
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: sourceAttrs,
  parseHTML: () => [{ tag: "div[data-math-block]", preserveWhitespace: "full", contentElement: "pre" }],
  renderHTML: () => ["div", { "data-math-block": "" }, ["pre", 0]],
  addNodeView() {
    const host = this.options.host;
    return ({ node }) => {
      const dom = document.createElement("div");
      dom.className = "pe-math";
      dom.setAttribute("data-math-block", "");
      const pre = document.createElement("pre");
      pre.spellcheck = false;
      const preview = document.createElement("div");
      preview.className = "pe-math-preview";
      preview.contentEditable = "false";
      dom.append(pre, preview);
      const key = nextKey();
      let current = node;
      host.portals.set(key, preview, host.render.math(node.textContent));
      return {
        dom,
        contentDOM: pre,
        update(next) {
          if (next.type !== current.type) return false;
          if (next.textContent !== current.textContent) host.portals.set(key, preview, host.render.math(next.textContent));
          current = next;
          return true;
        },
        destroy: () => host.portals.delete(key),
        ignoreMutation: (mutation) => mutation.type !== "selection" && preview.contains(mutation.target),
      };
    };
  },
});

/** Markdown the editor keeps as typed (what it cannot show as itself), edited as text. */
export const RawMarkdown = Node.create<{ host: PageEditorHost }>({
  name: "rawMarkdown",
  group: "block",
  content: "text*",
  marks: "",
  code: true,
  defining: true,
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: sourceAttrs,
  parseHTML: () => [{ tag: "pre[data-raw-markdown]", preserveWhitespace: "full" }],
  renderHTML() {
    return ["pre", { "data-raw-markdown": "", class: "pe-raw", "data-label": this.options.host?.text.raw ?? "Markdown", spellcheck: "false" }, 0];
  },
});

export const HorizontalRule = Node.create({
  name: "horizontalRule",
  group: "block",
  atom: true,
  selectable: true,
  addAttributes: sourceAttrs,
  parseHTML: () => [{ tag: "hr" }],
  renderHTML: () => ["div", { class: "pe-hr", "data-rule": "" }, ["hr"]],
});

export const PageImage = Node.create<{ host: PageEditorHost }>({
  name: "image",
  group: "block",
  atom: true,
  selectable: true,
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  // M156: the width (10–100 %) and alignment of its fragment, and the pieces of it the editor does not know.
  addAttributes: () => ({ attachmentId: { default: "" }, alt: { default: "" }, width: { default: null }, align: { default: null }, extra: { default: "" }, ...sourceAttrs() }),
  parseHTML: () => [{
    tag: "div[data-page-image]",
    getAttrs: (el) => {
      const width = Number(el.getAttribute("data-width"));
      const align = el.getAttribute("data-align");
      return { attachmentId: el.getAttribute("data-page-image") ?? "", alt: el.getAttribute("data-alt") ?? "", width: width >= 10 && width <= 100 ? Math.round(width) : null, align: align === "left" || align === "center" || align === "right" ? align : null };
    },
  }],
  renderHTML: ({ node }) => ["div", { "data-page-image": node.attrs.attachmentId, "data-alt": node.attrs.alt, ...(node.attrs.width ? { "data-width": String(node.attrs.width) } : {}), ...(node.attrs.align ? { "data-align": node.attrs.align } : {}) }],
  renderText: ({ node }) => `![${node.attrs.alt}](attachment:${node.attrs.attachmentId}${imageFragmentText(node.attrs)})`,
  addNodeView() {
    const host = this.options.host;
    // M156: the caption's field and the handles take their own events; a click elsewhere selects the image.
    return portalView(host, "div", "pe-atom pe-image", (node, getPos) => host.imageBlock({ attachmentId: node.attrs.attachmentId, alt: node.attrs.alt, width: node.attrs.width ?? null, align: node.attrs.align ?? null }, getPos), "marked");
  },
});

/** M156 (WIKI.md §32): a URL alone in its paragraph, drawn as a link card; its line is the URL. */
export const Bookmark = Node.create<{ host: PageEditorHost }>({
  name: "bookmark",
  group: "block",
  atom: true,
  selectable: true,
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: () => ({ url: { default: "" }, ...sourceAttrs() }),
  parseHTML: () => [{ tag: "div[data-bookmark]", getAttrs: (el) => ({ url: el.getAttribute("data-bookmark") ?? "" }) }],
  renderHTML: ({ node }) => ["div", { "data-bookmark": node.attrs.url }, node.attrs.url],
  renderText: ({ node }) => node.attrs.url,
  addNodeView() {
    const host = this.options.host;
    // M223: the embed's 「▶ 読み込む」 and links take their own events (`data-pe-own`); a click elsewhere selects it.
    return portalView(host, "div", "pe-atom pe-bookmark", (node) => host.render.bookmark(node.attrs.url), "marked");
  },
});

/** M223 (WIKI.md §34.13): a file of the page on a line of its own, `[name](attachment:<id>)`, drawn by its type. */
export const PageFile = Node.create<{ host: PageEditorHost }>({
  name: "file",
  group: "block",
  atom: true,
  selectable: true,
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: () => ({ attachmentId: { default: "" }, name: { default: "" }, ...sourceAttrs() }),
  parseHTML: () => [{ tag: "div[data-page-file]", getAttrs: (el) => ({ attachmentId: el.getAttribute("data-page-file") ?? "", name: el.getAttribute("data-name") ?? "" }) }],
  renderHTML: ({ node }) => ["div", { "data-page-file": node.attrs.attachmentId, "data-name": node.attrs.name }, node.attrs.name],
  renderText: ({ node }) => fileLine(node.attrs),
  addNodeView() {
    const host = this.options.host;
    // The players and buttons in it take their own events (`data-pe-own`); a click elsewhere selects the block.
    return portalView(host, "div", "pe-atom pe-file", (node) => host.render.file(node.attrs.attachmentId, node.attrs.name), "marked");
  },
});

/** M156 (WIKI.md §32): `[[toc]]`, the page's headings (live as they are edited). */
export const TableOfContents = Node.create<{ host: PageEditorHost }>({
  name: "toc",
  group: "block",
  atom: true,
  selectable: true,
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: sourceAttrs,
  parseHTML: () => [{ tag: "div[data-toc]" }],
  renderHTML: () => ["div", { "data-toc": "" }],
  renderText: () => "[[toc]]",
  addNodeView() {
    const host = this.options.host;
    return portalView(host, "div", "pe-atom pe-toc", () => host.toc(), "marked");
  },
});

export const PageEmbed = Node.create<{ host: PageEditorHost }>({
  name: "embed",
  group: "block",
  atom: true,
  selectable: true,
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: () => ({ pageId: { default: "" }, viewId: { default: null }, label: { default: "" }, ...sourceAttrs() }),
  parseHTML: () => [{ tag: "div[data-page-embed]", getAttrs: (el) => ({ pageId: el.getAttribute("data-page-embed") ?? "", viewId: el.getAttribute("data-view") || null, label: el.getAttribute("data-label") ?? "" }) }],
  renderHTML: ({ node }) => ["div", { "data-page-embed": node.attrs.pageId, "data-view": node.attrs.viewId ?? "", "data-label": node.attrs.label }],
  renderText: ({ node }) => `![${node.attrs.label}](page:${node.attrs.pageId}${node.attrs.viewId ? `#view=${node.attrs.viewId}` : ""})`,
  addNodeView() {
    const host = this.options.host;
    return portalView(host, "div", "pe-atom pe-embed", (node, getPos) => host.render.embed(node.attrs.pageId, node.attrs.viewId, host.setEmbedView ? (viewId) => host.setEmbedView?.(getPos, viewId) : undefined));
  },
});

/**
 * M151: a table edited in place — rows of cells, each cell one line of inline content (GFM cells hold no line breaks),
 * the first row the header. A column's alignment is on each of its cells (drawn by the cell itself, so a long table
 * draws nothing more on a change); the header's cells say what is written. 「表を編集」 (the table dialog) still works.
 */
export const PageTable = Node.create({
  name: "table",
  group: "block",
  content: "tableRow+",
  isolating: true,
  addAttributes: sourceAttrs,
  parseHTML: () => [{ tag: "table" }],
  renderHTML: () => ["div", { class: "pe-table", "data-page-table": "" }, ["table", ["tbody", 0]]],
});

export const TableRow = Node.create({
  name: "tableRow",
  content: "tableCell+",
  parseHTML: () => [{ tag: "tr" }],
  renderHTML: () => ["tr", 0],
});

export const TableCell = Node.create({
  name: "tableCell",
  content: "inline*",
  isolating: true,
  addAttributes: () => ({
    align: {
      default: null,
      parseHTML: (el) => (["left", "center", "right"].includes(el.style.textAlign) ? el.style.textAlign : ["left", "center", "right"].includes(el.getAttribute("align") ?? "") ? el.getAttribute("align") : null),
      renderHTML: (attrs) => (attrs.align ? { style: `text-align: ${attrs.align}` } : {}),
    },
  }),
  parseHTML: () => [{ tag: "td" }, { tag: "th" }],
  renderHTML: () => ["td", 0],
});

/** A callout (`::: callout 💡`): its icon (a button that changes it) and its blocks. */
export const Callout = Node.create<{ host: PageEditorHost }>({
  name: "callout",
  group: "block",
  content: "block+",
  defining: true,
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: () => ({
    icon: { default: "💡", parseHTML: (el) => el.getAttribute("data-icon") || null, renderHTML: (attrs) => ({ "data-icon": attrs.icon ?? "" }) },
    // M156: the colour written after the icon (`tone=blue`), null: the icon's.
    color: { default: null, parseHTML: (el) => (CALLOUT_COLORS.has(el.getAttribute("data-color") ?? "") ? el.getAttribute("data-color") : null), renderHTML: (attrs) => (attrs.color ? { "data-color": attrs.color } : {}) },
    ...containerAttrs(),
  }),
  parseHTML: () => [{ tag: "div[data-callout]", contentElement: "[data-callout-body]" }],
  renderHTML: ({ HTMLAttributes }) => ["div", { ...HTMLAttributes, "data-callout": "" }, ["div", { "data-callout-body": "" }, 0]],
  addNodeView() {
    const host = this.options.host;
    return ({ node, getPos }) => {
      const dom = document.createElement("div");
      dom.className = "callout pe-callout";
      dom.setAttribute("data-callout", "");
      const icon = document.createElement("button");
      icon.type = "button";
      icon.className = "pe-callout-icon";
      icon.contentEditable = "false";
      icon.setAttribute("aria-label", host.text.changeIcon);
      icon.title = host.text.changeIcon;
      icon.addEventListener("mousedown", (event) => event.preventDefault());
      icon.addEventListener("click", () => {
        const pos = getPos();
        if (pos !== undefined && host.editable()) host.pickIcon(pos, icon);
      });
      const body = document.createElement("div");
      body.className = "pe-callout-body";
      dom.append(icon, body);
      const key = nextKey();
      let current = node;
      const draw = (next: PMNode) => {
        dom.setAttribute("data-tone", next.attrs.color ?? calloutTone(next.attrs.icon ?? null));
        host.portals.set(key, icon, host.render.calloutIcon(next.attrs.icon ?? null));
      };
      draw(node);
      return {
        dom,
        contentDOM: body,
        update(next) {
          if (next.type !== current.type) return false;
          if (next.attrs.icon !== current.attrs.icon || next.attrs.color !== current.attrs.color) draw(next);
          current = next;
          return true;
        },
        destroy: () => host.portals.delete(key),
        stopEvent: (event) => event.target instanceof globalThis.Node && icon.contains(event.target),
        ignoreMutation: (mutation) => mutation.type !== "selection" && ((mutation.type === "attributes" && mutation.target === dom) || icon.contains(mutation.target)),
      };
    };
  },
});

/** A toggle's title (the opener line's text). */
export const ToggleTitle = Node.create({
  name: "toggleTitle",
  content: "inline*",
  defining: true,
  parseHTML: () => [{ tag: "div[data-toggle-title]" }],
  renderHTML: () => ["div", { "data-toggle-title": "", class: "pe-toggle-title" }, 0],
});

/** Which toggles are open on this screen (never written to the body): by the node's tie, else open. */
const openToggles = new Map<string, boolean>();

/** A toggle (`::: toggle 見出し`): its title and its blocks, which show while it is open. */
export const Toggle = Node.create<{ host: PageEditorHost }>({
  name: "toggle",
  group: "block",
  content: "toggleTitle block+",
  defining: true,
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  // M156: `heading` 1–3 for a toggle heading (`::: toggle ## 見出し`), drawn as that heading.
  addAttributes: () => ({
    heading: { default: null, parseHTML: (el) => (["1", "2", "3"].includes(el.getAttribute("data-heading") ?? "") ? Number(el.getAttribute("data-heading")) : null), renderHTML: (attrs) => (attrs.heading ? { "data-heading": String(attrs.heading) } : {}) },
    ...containerAttrs(),
  }),
  parseHTML: () => [{ tag: "div[data-toggle]" }],
  renderHTML: ({ HTMLAttributes }) => ["div", { ...HTMLAttributes, "data-toggle": "" }, 0],
  addNodeView() {
    const host = this.options.host;
    return ({ node }) => {
      const dom = document.createElement("div");
      dom.className = "pe-toggle";
      dom.setAttribute("data-toggle", "");
      if (node.attrs.heading) dom.setAttribute("data-heading", String(node.attrs.heading));
      const chevron = document.createElement("button");
      chevron.type = "button";
      chevron.className = "pe-toggle-chevron";
      chevron.contentEditable = "false";
      const body = document.createElement("div");
      body.className = "pe-toggle-body";
      dom.append(chevron, body);
      const id = typeof node.attrs.sig === "string" ? node.attrs.sig : nextKey();
      // Read from the page: closed as the page shows it; made here: open to be written in.
      let open = openToggles.get(id) ?? node.attrs.src == null;
      const draw = () => {
        dom.toggleAttribute("data-open", open);
        chevron.setAttribute("aria-expanded", String(open));
        chevron.setAttribute("aria-label", open ? host.text.toggleClose : host.text.toggleOpen);
      };
      chevron.addEventListener("mousedown", (event) => event.preventDefault());
      chevron.addEventListener("click", () => {
        open = !open;
        openToggles.set(id, open);
        draw();
      });
      draw();
      let current = node;
      return {
        dom,
        contentDOM: body,
        update(next) {
          if (next.type !== current.type) return false;
          if (next.attrs.heading !== current.attrs.heading) {
            if (next.attrs.heading) dom.setAttribute("data-heading", String(next.attrs.heading));
            else dom.removeAttribute("data-heading");
          }
          current = next;
          return true;
        },
        stopEvent: (event) => event.target instanceof globalThis.Node && chevron.contains(event.target),
        ignoreMutation: (mutation) => mutation.type !== "selection" && (mutation.target === dom || chevron.contains(mutation.target)),
      };
    };
  },
});

/** M156: the colours a callout's `data-color` may name (pasted HTML, the editor's own copies). */
const CALLOUT_COLORS = new Set(["gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red"]);

/**
 * M230 (WIKI.md §34.26): the marks that hold text alone and exclude one another (the dialect's marks do not nest); a
 * text colour may lie over any of them but a highlight (one colour to a run, as in Notion).
 */
const FORMAT_MARKS = "bold italic strike code link highlight";
const PageBold = OnlyBold.extend({ excludes: FORMAT_MARKS });
const PageItalic = OnlyItalic.extend({ excludes: FORMAT_MARKS });
const PageStrike = OnlyStrike.extend({ excludes: FORMAT_MARKS });
const PageInlineCode = InlineCode.extend({ excludes: FORMAT_MARKS });
const PageLinkMark = OnlyLink.extend({ excludes: FORMAT_MARKS });

/**
 * M156 (WIKI.md §32): `==text==`, one marker colour. Like the other marks it holds text alone (the dialect's marks do not
 * nest); ⌘⇧H and `==text==` typed make one. Pasted `<mark>` and Notion's background colours (`highlight-*_background`)
 * are read as one. M230: `color` (one of the nine, null for the marker) is a background colour `=={red}text==`; pasted
 * Notion backgrounds and CSS backgrounds near a colour keep their colour (pagePaste.pasteColor).
 */
export const Highlight = Mark.create({
  name: "highlight",
  excludes: `${FORMAT_MARKS} textColor`,
  addAttributes: () => ({
    color: {
      default: null,
      parseHTML: (el) => pasteColor(el, "background"),
      renderHTML: (attrs) => (attrs.color ? { "data-color": attrs.color } : {}),
    },
  }),
  parseHTML: () => [
    // M230: Notion's export writes a text colour as `<mark class="highlight-red">` too: that is TextColor's.
    { tag: "mark", getAttrs: (el) => (pasteColor(el, "text") ? false : null) },
    { tag: "span[class*='_background']", getAttrs: (el) => (/(?:^|\s)(?:highlight|block-color)-[a-z]+_background(?:\s|$)/.test(el.className) ? null : false) },
    // M230: a CSS background near one of the nine (Google Docs, Word, a web page), not white nor the page's grays.
    { tag: "span[style]", getAttrs: (el) => (pasteColor(el, "background") ? null : false) },
  ],
  renderHTML: ({ HTMLAttributes }) => ["mark", { ...HTMLAttributes, class: HTMLAttributes["data-color"] ? "pe-highlight hl" : "pe-highlight" }, 0],
  addKeyboardShortcuts() {
    return { "Mod-Shift-h": () => this.editor.commands.toggleMark(this.name) };
  },
  addInputRules() {
    return [markInputRule({ find: /(?:^|[^=\\])(==(?![\s=])([^=\n]*[^\s=\\])==)$/, type: this.type })];
  },
});

/**
 * M230 (WIKI.md §34.26): a text colour `{red}…{/}` (`color`: one of the nine). It lies over the other marks and the
 * atoms (mentions, page links, chips, formulas); a highlight takes it away (one colour to a run). Pasted Notion text
 * colours (`highlight-red`, `color: …`) and CSS colours near one of the nine keep it.
 */
export const TextColor = Mark.create({
  name: "textColor",
  excludes: "textColor highlight",
  addAttributes: () => ({
    color: {
      default: "gray",
      parseHTML: (el) => el.getAttribute("data-color") ?? pasteColor(el, "text") ?? "gray",
      renderHTML: (attrs) => ({ "data-color": attrs.color }),
    },
  }),
  parseHTML: () => [
    { tag: "span.tc[data-color]" },
    { tag: "mark[class*='highlight-']", getAttrs: (el) => (pasteColor(el, "text") ? null : false) },
    { tag: "span[class*='highlight-']", getAttrs: (el) => (pasteColor(el, "text") ? null : false) },
    { tag: "span[style]", getAttrs: (el) => (pasteColor(el, "text") ? null : false) },
    { tag: "font[color]", getAttrs: (el) => (pasteColor(el, "text") ? null : false) },
  ],
  renderHTML: ({ HTMLAttributes }) => ["span", { ...HTMLAttributes, class: "tc" }, 0],
});

// --- inline atoms ---------------------------------------------------------------------------------------------------------

export const Mention = Node.create<{ host: PageEditorHost }>({
  name: "mention",
  group: "inline",
  inline: true,
  atom: true,
  selectable: true,
  marks: "",
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: () => ({ md: { default: "" }, kind: { default: "user" }, id: { default: "" } }),
  parseHTML: () => [{ tag: "span[data-mention]", getAttrs: (el) => ({ md: el.getAttribute("data-mention") ?? "", kind: el.getAttribute("data-kind") ?? "user", id: el.getAttribute("data-id") ?? "" }) }],
  renderHTML: ({ node }) => ["span", { "data-mention": node.attrs.md, "data-kind": node.attrs.kind, "data-id": node.attrs.id, class: "mention" }, node.attrs.md],
  renderText: ({ node }) => node.attrs.md,
  addNodeView() {
    const host = this.options.host;
    return ({ node }) => {
      const dom = document.createElement("span");
      dom.className = "mention";
      dom.contentEditable = "false";
      dom.textContent = host.mentionLabel(node.attrs.md);
      return { dom, ignoreMutation: () => true };
    };
  },
});

export const PageLink = Node.create<{ host: PageEditorHost }>({
  name: "pageLink",
  group: "inline",
  inline: true,
  atom: true,
  selectable: true,
  marks: "",
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: () => ({ id: { default: "" }, label: { default: "" } }),
  parseHTML: () => [{ tag: "span[data-page-link-atom]", getAttrs: (el) => ({ id: el.getAttribute("data-page-link-atom") ?? "", label: el.textContent ?? "" }) }],
  renderHTML: ({ node }) => ["span", { "data-page-link-atom": node.attrs.id }, node.attrs.label],
  renderText: ({ node }) => `[${node.attrs.label}](page:${node.attrs.id})`,
  addNodeView() {
    const host = this.options.host;
    return portalView(host, "span", "pe-inline-atom", (node) => host.render.pageLink(node.attrs.id, node.attrs.label));
  },
});

export const Emoji = Node.create<{ host: PageEditorHost }>({
  name: "emoji",
  group: "inline",
  inline: true,
  atom: true,
  selectable: false,
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: () => ({ md: { default: "" } }),
  parseHTML: () => [{ tag: "span[data-emoji]", getAttrs: (el) => ({ md: el.getAttribute("data-emoji") ?? "" }) }],
  renderHTML: ({ node }) => ["span", { "data-emoji": node.attrs.md }, node.attrs.md],
  renderText: ({ node }) => node.attrs.md,
  addNodeView() {
    const host = this.options.host;
    return portalView(host, "span", "pe-inline-atom", (node) => host.render.emoji(node.attrs.md), false);
  },
  addInputRules() {
    const host = this.options.host;
    return [
      new InputRule({
        find: /:([a-z0-9][a-z0-9_+-]{0,31}):$/,
        handler: ({ state, range, match }) => {
          if (!host.isEmoji(match[1]!) || state.selection.$from.parent.type.spec.code) return null;
          state.tr.replaceWith(range.from, range.to, this.type.create({ md: match[0] }));
        },
      }),
    ];
  },
});

/**
 * M233 (WIKI.md §34.24, inline-format.json `date_mention`): a date mention, an atom that keeps its Markdown (`md`,
 * `<@date:value>`) and is written back as it is. It takes no marks (a chip inside emphasis would be text). A click, or
 * Enter on it selected, opens its panel (the host: the date, the time, my reminders on it).
 */
export const DateMentionNode = Node.create<{ host: PageEditorHost }>({
  name: "dateMention",
  group: "inline",
  inline: true,
  atom: true,
  selectable: true,
  marks: "",
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: () => ({ md: { default: "" }, value: { default: "" } }),
  parseHTML: () => [{ tag: "span[data-date-mention]", getAttrs: (el) => {
    const value = el.getAttribute("data-date-mention") ?? "";
    return { value, md: `<@date:${value}>` };
  } }],
  renderHTML: ({ node }) => ["span", { "data-date-mention": node.attrs.value, class: "mention" }, node.attrs.md],
  renderText: ({ node }) => node.attrs.md,
  addNodeView() {
    const host = this.options.host;
    return ({ node, getPos }) => {
      const dom = document.createElement("span");
      dom.className = "pe-inline-atom pe-date";
      dom.contentEditable = "false";
      dom.setAttribute("data-date-mention", String(node.attrs.value));
      const key = nextKey();
      let current = node;
      host.portals.set(key, dom, host.render.date(String(node.attrs.value)));
      dom.addEventListener("mousedown", (event) => event.preventDefault());
      dom.addEventListener("click", () => {
        const pos = getPos();
        if (pos !== undefined) host.editDate(pos);
      });
      return {
        dom,
        update(next) {
          if (next.type !== current.type) return false;
          if (next.attrs.value !== current.attrs.value) {
            dom.setAttribute("data-date-mention", String(next.attrs.value));
            host.portals.set(key, dom, host.render.date(String(next.attrs.value)));
          }
          current = next;
          return true;
        },
        destroy: () => host.portals.delete(key),
        stopEvent: (event) => event.type === "mousedown" || event.type === "click",
        ignoreMutation: () => true,
      };
    };
  },
});

/** M151: a table's rows kept as wide as its header (pageEditorTable.tableShape). */
const TableShape = Extension.create({
  name: "pageTableShape",
  addProseMirrorPlugins: () => [tableShape()],
});

/**
 * M151: TeX math within a line, an atom drawn with KaTeX (`display`: written `$$…$$`). A click, or Enter on it
 * selected (the arrows select it), opens its TeX in a small box; `$x$` typed makes one. Its TeX is written back
 * between its dollars as it is.
 */
export const InlineMathNode = Node.create<{ host: PageEditorHost }>({
  name: "inlineMath",
  group: "inline",
  inline: true,
  atom: true,
  selectable: true,
  marks: "",
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addAttributes: () => ({ tex: { default: "" }, display: { default: false } }),
  parseHTML: () => [{ tag: "span[data-math]", getAttrs: (el) => ({ tex: (el.textContent ?? "").replace(/^\$+|\$+$/g, ""), display: el.getAttribute("data-display") === "true" }) }],
  renderHTML: ({ node }) => ["span", { "data-math": "", ...(node.attrs.display ? { "data-display": "true" } : {}) }, node.attrs.tex],
  renderText: ({ node }) => (node.attrs.display ? `$$${node.attrs.tex}$$` : `$${node.attrs.tex}$`),
  addNodeView() {
    const host = this.options.host;
    return ({ node, getPos }) => {
      const dom = document.createElement("span");
      dom.className = "pe-inline-math";
      dom.contentEditable = "false";
      dom.setAttribute("data-inline-math", "");
      const key = nextKey();
      let current = node;
      host.portals.set(key, dom, host.render.inlineMath(node.attrs.tex));
      dom.addEventListener("mousedown", (event) => event.preventDefault());
      dom.addEventListener("click", () => {
        const pos = getPos();
        if (pos !== undefined && host.editable()) host.editMath(pos);
      });
      return {
        dom,
        update(next) {
          if (next.type !== current.type) return false;
          if (next.attrs.tex !== current.attrs.tex) host.portals.set(key, dom, host.render.inlineMath(next.attrs.tex));
          current = next;
          return true;
        },
        destroy: () => host.portals.delete(key),
        stopEvent: (event) => event.type === "mousedown" || event.type === "click",
        ignoreMutation: () => true,
      };
    };
  },
  addInputRules() {
    // Pandoc's rule as the renderer reads it: a non-space after the opening `$` and before the closing one.
    return [
      new InputRule({
        find: /(?:^|[^\\$])(\$([^\s$](?:[^$\n]*[^\s$\\])?)\$)$/,
        handler: ({ state, range, match }) => {
          const $from = state.doc.resolve(range.from);
          if ($from.parent.type.spec.code || state.selection.$from.marks().some((mark) => mark.type.name === "code")) return null;
          const from = range.from + (match[0].length - match[1]!.length);
          state.tr.replaceWith(from, range.to, this.type.create({ tex: match[2] }));
        },
      }),
    ];
  },
});

// --- list markers, keys and input rules -----------------------------------------------------------------------------------

/** A list line's element: the list plugin tells it its marker and drawn level. */
type ListLineElement = HTMLDivElement & { pageListMarker?: (shown: { marker: string; level: number; groupStart: boolean }) => void };
/** Each list line's element by the node it shows now (`view.nodeDOM` per line would walk the page each time). */
const listElements = new WeakMap<PMNode, ListLineElement>();

const listKey = new PluginKey<number>("pageListMarkers");

/**
 * Every run of list lines with the markers (• ◦ ▪, 1. a. i.) and drawn levels the renderer gives them. M155: `groupStart`
 * marks a top-level line whose kind differs from the top-level line before it (the reader draws a new list there,
 * 0.125rem apart: MessageBody.listGroups).
 */
export function listMarkers(doc: PMNode): Array<{ node: PMNode; pos: number; marker: string; level: number; groupStart: boolean }> {
  const out: Array<{ node: PMNode; pos: number; marker: string; level: number; groupStart: boolean }> = [];
  const scan = (parent: PMNode, start: number) => {
    let run: Array<{ node: PMNode; pos: number }> = [];
    const flush = () => {
      if (run.length === 0) return;
      const marks = listRun(run.map(({ node }) => ({ kind: node.attrs.kind, level: node.attrs.level, number: node.attrs.number })));
      let topKind: string | null = null;
      run.forEach(({ node, pos }, k) => {
        const mark = marks[k]!;
        const kind = node.attrs.kind as string;
        const groupStart = mark.level === 0 && topKind !== null && topKind !== kind;
        if (mark.level === 0) topKind = kind;
        out.push({ node, pos, level: mark.level, groupStart, marker: kind === "task" ? "" : listMarker(kind === "ordered", mark.level, mark.number) });
      });
      run = [];
    };
    parent.forEach((child, offset) => {
      const pos = start + offset;
      if (child.type.name === "listLine") {
        run.push({ node: child, pos });
        return;
      }
      flush();
      if (child.type.name === "blockquote" || child.type.name === "callout" || child.type.name === "toggle") scan(child, pos + 1);
    });
    flush();
  };
  scan(doc, 0);
  return out;
}

/**
 * The list lines' markers, put on their elements after every change of the blocks (not decorations: thousands of
 * node decorations at the top level make every key slow on a long page; WIKI.md §27). Typing inside a line changes
 * no marker, so nothing runs then.
 */
const ListMarkers = Extension.create({
  name: "pageListMarkers",
  addProseMirrorPlugins: () => [
    new Plugin<number>({
      key: listKey,
      state: {
        init: () => 0,
        apply: (tr, changes) => (!tr.docChanged || withinLines(tr) ? changes : changes + 1),
      },
      view: (view) => {
        let seen = -1;
        const mark = () => {
          seen = listKey.getState(view.state) ?? 0;
          for (const { node, marker, level, groupStart } of listMarkers(view.state.doc)) listElements.get(node)?.pageListMarker?.({ marker, level, groupStart });
        };
        mark();
        return {
          update: () => {
            if ((listKey.getState(view.state) ?? 0) !== seen) mark();
          },
        };
      },
    }),
  ],
});

/** Whether a transaction only changed text and marks inside lines (no block made, removed, split or retyped). */
function withinLines(tr: Transaction): boolean {
  return tr.steps.every((step, index) => {
    if (step instanceof AddMarkStep || step instanceof RemoveMarkStep) return true;
    if (!(step instanceof ReplaceStep)) return false;
    const doc = tr.docs[index]!;
    const json = step.toJSON() as { from: number; to: number };
    const $from = doc.resolve(json.from);
    const $to = doc.resolve(json.to);
    const slice = step.slice;
    return $from.parent.isTextblock && $from.sameParent($to) && slice.openStart === 0 && slice.openEnd === 0 && (slice.content.childCount === 0 || slice.content.firstChild!.isInline);
  });
}

/**
 * The placeholder of the empty line the caret is on (the stock extension walks the whole document on every change,
 * which a long page feels on every key).
 */
const CaretPlaceholder = Extension.create<{ host: PageEditorHost }>({
  name: "pagePlaceholder",
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addProseMirrorPlugins() {
    const host = this.options.host;
    return [
      new Plugin({
        props: {
          decorations: (state) => {
            const { selection } = state;
            const { $from } = selection;
            const parent = $from.parent;
            if (!selection.empty || parent.content.size > 0 || (parent.type.name !== "paragraph" && parent.type.name !== "toggleTitle")) return null;
            const text = parent.type.name === "paragraph" ? host.text.placeholder : host.text.untitledToggle;
            return DecorationSet.create(state.doc, [Decoration.node($from.before(), $from.after(), { class: "is-empty", "data-placeholder": text })]);
          },
        },
      }),
    ];
  },
});

/** The deepest a list line may go here: one past the line before (a list line), at most 2 (tasks 1). */
function maxLevel(editor: Editor, kind: string): number {
  const { $from } = editor.state.selection;
  const index = $from.index($from.depth - 1);
  const parent = $from.node($from.depth - 1);
  const before = index > 0 ? parent.child(index - 1) : null;
  const cap = kind === "task" ? 1 : 2;
  if (!before || before.type.name !== "listLine") return 0;
  return Math.min(cap, (before.attrs.level as number) + 1);
}

/**
 * 2026-12-10 (WIKI.md §27.2): a line break the browser would put in itself (`insertLineBreak`: Shift+Enter where no key
 * handler sees it — Chrome on Android, a hardware keyboard on a phone — and ⌥ / Ctrl + Return on a Mac) is the page's
 * Enter. Left to the browser it was a `<br>`, which ProseMirror reads back as a space: the line break vanished and the
 * joined line was saved. Never during an IME composition.
 */
const LineBreakInput = (editor: Editor) =>
  new Plugin({
    key: new PluginKey("pageLineBreak"),
    props: {
      handleDOMEvents: {
        beforeinput: (view, event) => {
          const input = event as InputEvent;
          if (input.inputType !== "insertLineBreak" || view.composing || input.isComposing) return false;
          input.preventDefault();
          // On iOS ProseMirror lets an Enter key through and runs Enter itself 200 ms later unless the DOM changed: it
          // must not run a second time (an internal of prosemirror-view, checked before it is touched).
          const internal = (view as unknown as { input?: { lastIOSEnter?: unknown } }).input;
          if (internal && typeof internal.lastIOSEnter === "number") internal.lastIOSEnter = 0;
          // A table's cell holds one line (GFM): nothing there.
          if (view.state.selection.$from.parent.type.name !== "tableCell") editor.commands.keyboardShortcut("Enter");
          return true;
        },
      },
    },
  });

/** Enter, Backspace, Tab on list lines and lines; ⌘S / ⌘K. */
const PageKeys = Extension.create<{ host: PageEditorHost }>({
  name: "pageKeys",
  priority: 1000,
  addOptions: () => ({ host: null as unknown as PageEditorHost }),
  addProseMirrorPlugins() {
    return [LineBreakInput(this.editor)];
  },
  addKeyboardShortcuts() {
    const editor = this.editor;
    const host = this.options.host;
    const lineHere = () => {
      const { $from } = editor.state.selection;
      return $from.parent;
    };
    const moveStep = (direction: -1 | 1) => {
      if (!host.editable()) return true;
      const tr = stepBlocks(editor.state, direction, host.sources, { emoji: host.isEmoji });
      if (tr) editor.view.dispatch(tr);
      return true;
    };
    const enter = () => {
      // M151: inline math selected (the arrows select it): its TeX.
      const { selection } = editor.state;
      if (selection instanceof NodeSelection && selection.node.type.name === "inlineMath") {
        host.editMath(selection.from);
        return true;
      }
      // M233: a date chip selected: its panel.
      if (selection instanceof NodeSelection && selection.node.type.name === "dateMention") {
        host.editDate(selection.from);
        return true;
      }
      // M151: in a table, the cell below (a cell holds one line).
      const below = verticalCell(editor.state, 1);
      if (below) {
        editor.view.dispatch(below);
        return true;
      }
      const { state } = editor;
      const { $from, empty } = state.selection;
      const node = $from.parent;
      if (node.type.name === "toggleTitle") {
        // Into the toggle's first block.
        const after = $from.after();
        return editor.chain().setTextSelection(after + 1).run();
      }
      if (node.type.name === "listLine") {
        if (empty && node.content.size === 0) {
          // An empty item ends the list (a nested one goes up a level first).
          if (node.attrs.level > 0) return editor.commands.updateAttributes("listLine", { level: node.attrs.level - 1 });
          return editor.commands.setNode("paragraph");
        }
        const tr = state.tr.deleteSelection();
        const at = tr.mapping.map($from.pos);
        tr.split(at, 1, [{ type: node.type, attrs: { ...untied(node.attrs), eol: node.attrs.eol || "\n", checked: false, number: null } }]);
        editor.view.dispatch(tr.scrollIntoView());
        return true;
      }
      if (node.type.name === "paragraph" && empty && node.content.size === 0 && $from.depth > 1) {
        // An empty last line in a quote, callout or toggle leaves it: the caret goes to a new line under it.
        const container = $from.node($from.depth - 1);
        const index = $from.index($from.depth - 1);
        if (index === container.childCount - 1 && container.type.name !== "doc") {
          const tr = state.tr;
          const after = $from.after($from.depth - 1);
          if (container.childCount > 1) tr.delete($from.before(), $from.after());
          const at = tr.mapping.map(after);
          tr.insert(at, state.schema.nodes.paragraph!.create());
          tr.setSelection(TextSelection.create(tr.doc, at + 1));
          editor.view.dispatch(tr.scrollIntoView());
          return true;
        }
      }
      if (node.type.name === "paragraph" || node.type.name === "heading") {
        const heading = node.type.name === "heading";
        if (heading && empty && $from.parentOffset === 0 && node.content.size > 0) {
          // M155: at the start of a heading, an empty line above it; the heading stays as it is (Notion).
          const tr = state.tr.insert($from.before(), state.schema.nodes.paragraph!.create({ eol: node.attrs.eol || "\n" }));
          tr.setSelection(TextSelection.create(tr.doc, $from.pos + 2));
          editor.view.dispatch(tr.scrollIntoView());
          return true;
        }
        // A new line without the old one's tie or hidden markers; what follows the caret in a heading is a paragraph
        // (M155: in its middle too, not a second heading; at its end as before).
        const type = heading ? state.schema.nodes.paragraph! : node.type;
        const tr = state.tr.deleteSelection();
        const at = tr.mapping.map($from.pos);
        tr.split(at, 1, [{ type, attrs: type === node.type ? { ...untied(node.attrs), eol: node.attrs.eol || "\n" } : { eol: node.attrs.eol || "\n" } }]);
        editor.view.dispatch(tr.scrollIntoView());
        return true;
      }
      return false;
    };
    return {
      Enter: enter,
      Backspace: () => {
        const { $from, empty } = editor.state.selection;
        if (!empty || $from.parentOffset !== 0) return false;
        const node = lineHere();
        if (node.type.name === "listLine") {
          if (node.attrs.level > 0) return editor.commands.updateAttributes("listLine", { level: node.attrs.level - 1 });
          return editor.commands.setNode("paragraph");
        }
        if (node.type.name === "heading") return editor.commands.setNode("paragraph");
        // M154: at the very start of the page there is nothing to join with (the browser must not touch the DOM).
        return $from.depth === 1 && $from.pos === Selection.atStart(editor.state.doc).from;
      },
      // M154: ↑ on the first line of the page (the first block all the way in), ← at its very start: the title.
      ArrowUp: () => {
        const { selection } = editor.state;
        if (!(selection instanceof TextSelection) || !selection.empty) return false;
        const { $from } = selection;
        for (let d = 0; d < $from.depth; d++) if ($from.index(d) !== 0) return false;
        if (!editor.view.endOfTextblock("up")) return false;
        host.focusTitle();
        return true;
      },
      ArrowLeft: () => {
        const { selection, doc } = editor.state;
        if (!(selection instanceof TextSelection) || !selection.empty || selection.from !== Selection.atStart(doc).from) return false;
        host.focusTitle();
        return true;
      },
      "Shift-Enter": () => {
        const above = verticalCell(editor.state, -1);
        if (above) editor.view.dispatch(above);
        if (above || lineHere().type.name === "tableCell") return true;
        // M155: the dialect has no line break inside a block: Shift+Enter is Enter (the page's Enter, then the editor's).
        return enter() || editor.commands.keyboardShortcut("Enter");
      },
      Tab: () => {
        const cell = stepCell(editor.state, 1);
        if (cell) {
          editor.view.dispatch(cell);
          return true;
        }
        const node = lineHere();
        if (node.type.name !== "listLine") return false;
        const max = maxLevel(editor, node.attrs.kind);
        if (node.attrs.level < max) editor.commands.updateAttributes("listLine", { level: node.attrs.level + 1 });
        return true;
      },
      "Shift-Tab": () => {
        const cell = stepCell(editor.state, -1);
        if (cell) {
          editor.view.dispatch(cell);
          return true;
        }
        const node = lineHere();
        if (node.type.name !== "listLine") return false;
        if (node.attrs.level > 0) editor.commands.updateAttributes("listLine", { level: node.attrs.level - 1 });
        return true;
      },
      // M151: the caret's block (or the selected blocks) one step up / down.
      "Mod-Shift-ArrowUp": () => moveStep(-1),
      "Mod-Shift-ArrowDown": () => moveStep(1),
      "Mod-s": () => {
        host.save();
        return true;
      },
      "Mod-k": () => {
        host.link();
        return true;
      },
      // M155: the 「変換」 list for the caret's block (the selected blocks).
      "Mod-/": () => {
        host.turnMenu();
        return true;
      },
    };
  },
  addInputRules() {
    const type = (name: string) => this.editor.schema.nodes[name] as NodeType;
    const lineRule = (find: RegExp, attrs: (match: RegExpMatchArray) => Record<string, unknown>) =>
      new InputRule({
        find,
        handler: ({ state, range, match }) => {
          const $from = state.doc.resolve(range.from);
          const parent = $from.parent;
          if (parent.type.name !== "paragraph" && parent.type.name !== "listLine") return null;
          // Only at the start of the line (the rule's text is all there is before the caret).
          if ($from.parentOffset !== 0) return null;
          const inQuote = $from.depth > 1 && $from.node($from.depth - 1).type.name === "blockquote";
          const next = attrs(match);
          if (inQuote && next.kind === "task") return null;
          // A bullet made a checklist item (or back) keeps its level.
          if (parent.type.name === "listLine") next.level = Math.min(parent.attrs.level, next.kind === "task" ? 1 : 2);
          state.tr.delete(range.from, range.to).setBlockType(range.from, range.from, type("listLine"), { ...next, eol: parent.attrs.eol ?? "\n" });
        },
      });
    return [
      lineRule(/^\s*[-*•]\s$/, () => ({ kind: "bullet", level: 0 })),
      lineRule(/^(\d{1,3})\.\s$/, (match) => ({ kind: "ordered", level: 0, number: Number(match[1]) })),
      lineRule(/^\[([ xX]?)\]\s$/, (match) => ({ kind: "task", level: 0, checked: /x/i.test(match[1] ?? "") })),
      wrappingInputRule({ find: /^\s*>\s$/, type: type("blockquote") }),
      textblockTypeInputRule({ find: /^\$\$\s$/, type: type("mathBlock") }),
      new InputRule({
        // `---` (or `—-` after smart dashes) on a line of its own: a rule, the caret on a new line under it.
        find: /^(?:---|—-|___\s|\*\*\*\s)$/,
        handler: ({ state, range }) => {
          const $from = state.doc.resolve(range.from);
          if ($from.parent.type.name !== "paragraph" || $from.parent.content.size !== range.to - range.from) return null;
          const start = $from.before();
          const end = $from.after();
          const tr = state.tr.replaceWith(start, end, [type("horizontalRule").create(), type("paragraph").create()]);
          tr.setSelection(TextSelection.create(tr.doc, start + 2));
        },
      }),
    ];
  },
});

// --- the editor's extensions -----------------------------------------------------------------------------------------------

/** The page editor's extensions (`host`: the page around it). */
export function pageExtensions(host: PageEditorHost) {
  return [
    Document,
    Text,
    PageParagraph,
    PageHeading,
    ListLine.configure({ host }),
    PageQuote,
    PageCode.configure({ host }),
    MathBlock.configure({ host }),
    RawMarkdown.configure({ host }),
    HorizontalRule,
    PageImage.configure({ host }),
    PageEmbed.configure({ host }),
    Bookmark.configure({ host }),
    PageFile.configure({ host }),
    TableOfContents.configure({ host }),
    PageTable,
    TableRow,
    TableCell,
    TableShape,
    Callout.configure({ host }),
    ToggleTitle,
    Toggle.configure({ host }),
    Mention.configure({ host }),
    PageLink.configure({ host }),
    Emoji.configure({ host }),
    PageBold,
    PageItalic,
    PageStrike,
    Highlight,
    TextColor,
    PageInlineCode,
    InlineMathNode.configure({ host }),
    DateMentionNode.configure({ host }),
    PageLinkMark.configure({
      openOnClick: false,
      autolink: true,
      linkOnPaste: true,
      defaultProtocol: "https",
      isAllowedUri: (url) => /^(?:https?:\/\/|attachment:)/i.test(url),
      shouldAutoLink: (url) => /^https?:\/\//i.test(url),
    }),
    ListMarkers,
    BlockSelectionKeys.configure({ untie: untied, editable: () => host.editable() }),
    PageKeys.configure({ host }),
    UndoRedo,
    CaretPlaceholder.configure({ host }),
  ];
}

// --- the editor's document and Markdown ------------------------------------------------------------------------------------

/** The originals of a document just read: each node with a tie, by its tie (the writer's "untouched" test). */
export class SourceMap {
  private readonly nodes = new Map<string, PMNode>();

  /** Remembers the tied nodes under `node` (a document read, or blocks a merge brought in). */
  add(node: PMNode): void {
    const walk = (n: PMNode) => {
      const sig = n.attrs.sig;
      if (typeof sig === "string") this.nodes.set(sig, n);
      if (!n.isLeaf && !n.type.spec.code) n.forEach(walk);
    };
    walk(node);
  }

  clear(): void {
    this.nodes.clear();
  }

  /** Whether `node` is still exactly what was read (identity first: an untouched node is the same object). */
  original(node: PMNode): boolean {
    const sig = node.attrs.sig;
    if (typeof sig !== "string") return false;
    const read = this.nodes.get(sig);
    return !!read && (read === node || read.eq(node));
  }

  view(): SourceView<PMNode> {
    return {
      type: (node) => node.type.name,
      attrs: (node) => node.attrs,
      children: (node) => {
        const out: PMNode[] = [];
        node.forEach((child) => out.push(child));
        return out;
      },
      inline: (node) => (node.content.toJSON() as RichNode[] | null) ?? [],
      text: (node) => node.textContent,
      original: (node) => this.original(node),
    };
  }
}

/** The Markdown of the editor's document (untouched blocks as they were read). */
export function editorMarkdown(doc: PMNode, sources: SourceMap): { text: string; starts: number[] } {
  return serializePage(doc, sources.view());
}

/**
 * What a copy puts on the clipboard as text: the Markdown of the slice. Whole blocks are the nodes of the document, so
 * untouched ones are written as they were read (M154: blocks selected and copied keep their bytes); text cut out of a
 * line is a new paragraph in the canonical form.
 */
export function sliceMarkdown(editor: Editor, slice: Slice, sources: SourceMap): string {
  const { schema } = editor;
  const content = slice.content.childCount > 0 && slice.content.firstChild?.isInline ? schema.nodes.paragraph!.create(null, slice.content) : slice.content;
  return editorMarkdown(schema.topNodeType.create(null, content), sources).text;
}

/** Text pasted into the page editor: read as page Markdown (new blocks, tied to nothing). */
export function markdownSlice(editor: Editor, text: string, isEmoji: (name: string) => boolean): Slice {
  const doc = pageToDoc(text.replace(/\r\n?/g, "\n"), { emoji: isEmoji });
  const untie = (node: RichNode): RichNode => ({ ...node, ...(node.attrs ? { attrs: untied(node.attrs) } : {}), ...(node.content ? { content: node.content.map(untie) } : {}) });
  const nodes = (doc.content ?? []).map(untie).map((node) => editor.schema.nodeFromJSON(node as JSONContent));
  const first = nodes[0];
  const last = nodes[nodes.length - 1];
  return new Slice(Fragment.fromArray(nodes), first?.isTextblock ? 1 : 0, last?.isTextblock ? 1 : 0);
}
