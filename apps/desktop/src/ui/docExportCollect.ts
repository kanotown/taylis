/**
 * M234 (WIKI.md §34.3-15, §34.23): what an export needs from the server, gathered with the existing endpoints (no
 * endpoint of its own: the server draws nothing): the pages below the page (GET /wiki/pages/{id}, their `children`,
 * depth first, at most EXPORT_LIMITS.maxPages), each page's pictures (the display size when the server has one, else
 * the original — up to a size per picture and for the whole export; a larger one is a card with its name and size),
 * the files' names and sizes, the embedded databases' current rows (the embed's view, its first EXPORT_LIMITS.embedRows
 * rows), the titles of the pages linked to (a page I cannot read stays unnamed), custom emoji pictures and KaTeX when
 * a page has math. A read that fails leaves its part out (a placeholder, never an error for the whole export).
 */
import { blobLimitFor, ResponseTooLargeError } from "../api/blobLimits";
import type { AttachmentOut, PageFont, PageItem, PageOut } from "../api/types";
import { intlLocale, t } from "../i18n";
import type { AppController } from "../state/app";
import { isHeif, viewerPictures } from "./attachmentLayout";
import { propName } from "./DbCells";
import { localZone } from "./docsActions";
import { type ExportBundle, type ExportEmoji, type ExportFile, type ExportPage, type ExportPageRef, type ExportTable, type PageKind, tableKey } from "./docExportHtml";
import { imagePath } from "./emojiImageCache";
import { type Block, parseBlocks, type Token } from "./markdown";
import { loadKatex } from "./MathView";
import { attachmentRefId, pageRefId, parsePageLink } from "./permalink";
import { cellText, columnsOf } from "./wikiDb";

export type ExportMode = "html" | "print";

export const EXPORT_LIMITS = {
  /** Pages in one export (the page and the pages below it). */
  maxPages: 100,
  /** An embedded database's rows (WIKI.md §34.3-15: the first 50). */
  embedRows: 50,
  /** A database page's own rows (the server's largest page). */
  databaseRows: 1000,
  /** The HTML file: a picture larger than this is a card; the pictures together at most `total` (base64 adds a third). */
  html: { perImage: 5 * 1024 * 1024, total: 20 * 1024 * 1024 },
  /** Printing holds the pictures only while the print view is open. */
  print: { perImage: 50 * 1024 * 1024, total: Number.POSITIVE_INFINITY },
  /** Requests at once. */
  concurrency: 4,
} as const;

/** The page as the screen has it (its body may hold edits not saved yet). */
export interface ExportRoot {
  id: string;
  parentId: string | null;
  kind: PageKind;
  title: string;
  icon: string | null;
  body: string;
  coverId: string | null;
  coverOffset: number;
  font: PageFont;
  smallText: boolean;
  updatedBy: string | null;
  updatedAt: string | null;
}

export interface Collected {
  bundle: ExportBundle;
  /** Frees what printing held (object URLs). */
  release: () => void;
}

export async function collectExport(controller: AppController, root: ExportRoot, options: { mode: ExportMode; subpages: boolean }): Promise<Collected> {
  const api = controller.api;
  const store = controller.store;
  const limits = EXPORT_LIMITS[options.mode];
  const objectUrls: string[] = [];
  const users = new Map<string, string>();
  for (const user of store.users.values()) users.set(user.id, user.display_name);
  const groups = new Map<string, string>();
  for (const group of store.groups?.values() ?? []) groups.set(group.id, group.name);
  const nameOf = (id: string | null) => (id ? users.get(id) ?? t("common.member") : null);

  // --- the pages -----------------------------------------------------------------------------------------------------
  const pages: ExportPage[] = [{ ...root, updatedBy: nameOf(root.updatedBy), depth: 0 }];
  let skippedPages = 0;
  if (options.subpages && api) {
    const read = (id: string) => api.wikiPage(id).catch(() => null);
    const walk = async (children: readonly PageItem[], parentId: string, depth: number): Promise<void> => {
      const usable = children.filter((child) => (child.kind === "page" || child.kind === "database") && !child.deleted_at && !child.is_template);
      for (let at = 0; at < usable.length; at += EXPORT_LIMITS.concurrency) {
        if (pages.length >= EXPORT_LIMITS.maxPages) {
          skippedPages += usable.length - at;
          return;
        }
        const batch = usable.slice(at, at + Math.min(EXPORT_LIMITS.concurrency, EXPORT_LIMITS.maxPages - pages.length));
        skippedPages += Math.min(EXPORT_LIMITS.concurrency, usable.length - at) - batch.length;
        const read_ = await Promise.all(batch.map((child) => read(child.id)));
        for (const page of read_) {
          if (!page) continue; // gone or no longer mine to read
          if (pages.length >= EXPORT_LIMITS.maxPages) {
            skippedPages += 1;
            continue;
          }
          pages.push(pageOf(page, parentId, depth, nameOf));
          await walk(page.children ?? [], page.id, depth + 1);
        }
      }
    };
    const top = await read(root.id);
    if (top) await walk(top.children ?? [], root.id, 1);
  }

  // --- what the bodies point at --------------------------------------------------------------------------------------
  const found = { pictures: new Set<string>(), files: new Set<string>(), refs: new Set<string>(), embeds: new Map<string, { pageId: string; viewId: string | null }>(), bookmarks: new Set<string>(), math: false, emoji: new Set<string>() };
  const base = api?.baseUrl ?? "";
  const tokens = (list: readonly Token[]) => {
    for (const token of list) {
      if (token.kind === "math") found.math = true;
      else if (token.kind === "link") {
        const pageId = pageRefId(token.url) ?? (base ? parsePageLink(base, token.url) : null);
        if (pageId) found.refs.add(pageId);
        const fileId = attachmentRefId(token.url);
        if (fileId) found.files.add(fileId);
      } else if (token.kind === "color") tokens(token.tokens); // M230: what a text colour holds
    }
  };
  const scan = (blocks: readonly Block[]) => {
    for (const block of blocks) {
      switch (block.kind) {
        case "heading":
          tokens(block.tokens);
          break;
        case "paragraph":
          block.lines.forEach(tokens);
          break;
        case "list":
        case "task":
          block.items.forEach((item) => tokens(item.tokens));
          break;
        case "table":
          block.header.forEach(tokens);
          block.rows.forEach((row) => row.forEach(tokens));
          break;
        case "quote":
        case "callout":
          scan(block.blocks);
          break;
        case "toggle":
          tokens(block.title);
          scan(block.blocks);
          break;
        case "math":
          found.math = true;
          break;
        case "image":
          found.pictures.add(block.attachmentId.toLowerCase());
          break;
        case "file":
          found.files.add(block.attachmentId.toLowerCase());
          found.pictures.add(block.attachmentId.toLowerCase()); // drawn when it is a picture
          break;
        case "bookmark": {
          found.bookmarks.add(block.url);
          const pageId = base ? parsePageLink(base, block.url) : null;
          if (pageId) found.refs.add(pageId);
          break;
        }
        case "embed":
          found.refs.add(block.pageId.toLowerCase());
          found.embeds.set(tableKey(block.pageId, block.viewId), { pageId: block.pageId.toLowerCase(), viewId: block.viewId });
          break;
        default:
          break;
      }
    }
  };
  for (const page of pages) {
    scan(parseBlocks(page.body, { canvas: true }));
    if (page.coverId) found.pictures.add(page.coverId.toLowerCase());
    for (const text of [page.body, page.icon ?? ""]) for (const match of text.matchAll(/:([^:\s]{1,64}):/g)) if (store.customEmoji.has(match[1]!)) found.emoji.add(match[1]!);
  }

  // --- files and pictures --------------------------------------------------------------------------------------------
  const metas = new Map<string, AttachmentOut | null>();
  const allFiles = [...new Set([...found.files, ...found.pictures])];
  await eachLimited(allFiles, async (id) => {
    metas.set(id, await controller.attachmentMeta(id).catch(() => null));
  });
  const budget = { used: 0 };
  const toSrc = async (blob: Blob, type: string): Promise<string> => {
    if (options.mode === "print") {
      const url = URL.createObjectURL(blob);
      objectUrls.push(url);
      return url;
    }
    return blobToDataUri(blob, type);
  };
  const files = new Map<string, ExportFile>();
  await eachLimited(allFiles, async (id) => {
    const meta = metas.get(id);
    if (!meta) {
      files.set(id, { state: "unavailable" });
      return;
    }
    const info = { filename: meta.filename, contentType: meta.content_type, size: meta.size_bytes };
    if (!found.pictures.has(id) || !meta.content_type.toLowerCase().startsWith("image/")) {
      files.set(id, { state: "card", ...info, reason: "file" });
      return;
    }
    if (!api) {
      files.set(id, { state: "card", ...info, reason: "failed" });
      return;
    }
    let tooLarge = false;
    for (const kind of viewerPictures(meta)) {
      // A HEIC original draws nowhere but Safari: its display size or thumbnail only.
      if (kind === "content" && isHeif(meta.content_type)) continue;
      if (kind === "content" && meta.size_bytes > limits.perImage) {
        tooLarge = true;
        continue;
      }
      try {
        const path = `/api/v1/attachments/${meta.id}/${kind}`;
        const blob = await api.fetchBlob(path, undefined, kind === "content" ? Math.min(blobLimitFor(meta.size_bytes), limits.perImage) : limits.perImage);
        if (blob.size > limits.perImage || budget.used + blob.size > limits.total) {
          tooLarge = true;
          break;
        }
        budget.used += blob.size;
        const type = blob.type.toLowerCase().startsWith("image/") ? blob.type : meta.content_type;
        files.set(id, { state: "inline", ...info, src: await toSrc(blob, type) });
        return;
      } catch (error) {
        if (error instanceof ResponseTooLargeError) tooLarge = true;
      }
    }
    files.set(id, { state: "card", ...info, reason: tooLarge ? "too_large" : "failed" });
  });

  // --- databases -----------------------------------------------------------------------------------------------------
  const tables = new Map<string, ExportTable | null>();
  const readTable = async (databaseId: string, viewId: string | null, limit: number): Promise<ExportTable | null> => {
    if (!api) return null;
    try {
      const database = await api.wikiDatabase(databaseId, viewId);
      const view = database.views.find((v) => v.id === viewId) ?? database.views[0];
      if (!view) return null;
      const props = columnsOf(database.properties, view.columns ?? []).filter((column) => !column.hidden).map((column) => column.prop);
      const out = await api.queryWikiRows(databaseId, { view_id: view.id, limit, grouped: false, covers: false, tz: localZone() });
      const refs = new Map(out.refs.map((ref) => [ref.id, ref]));
      const ctx = { locale: intlLocale(), names: (id: string) => users.get(id) ?? t("common.member"), refs, hidden: t("docs.db.hiddenRows"), untitled: t("docs.untitled") };
      return { databaseId, viewName: view.name || null, columns: props.map(propName), rows: out.rows.map((row) => props.map((prop) => cellText(prop, row, ctx))), total: out.total };
    } catch {
      return null; // gone, not mine to read, offline: its placeholder
    }
  };
  await eachLimited([...found.embeds.entries()], async ([key, embed]) => {
    tables.set(key, await readTable(embed.pageId, embed.viewId, EXPORT_LIMITS.embedRows));
  });
  await eachLimited(pages.filter((page) => page.kind === "database"), async (page) => {
    page.table = await readTable(page.id, null, EXPORT_LIMITS.databaseRows);
  });
  // A database row: its properties above its body, as the reader shows them.
  if (root.kind === "row" && api) {
    try {
      const detail = await api.wikiRow(root.id);
      const refs = new Map(detail.refs.map((ref) => [ref.id, ref]));
      const ctx = { locale: intlLocale(), names: (id: string) => users.get(id) ?? t("common.member"), refs, hidden: t("docs.db.hiddenRows"), untitled: t("docs.untitled") };
      pages[0]!.properties = detail.database.properties.filter((prop) => prop.type !== "title").map((prop) => [propName(prop), cellText(prop, detail.row, ctx)]);
    } catch {
      // The properties are left out; the body still exports.
    }
  }

  // --- the pages linked to -------------------------------------------------------------------------------------------
  const pageRefs = new Map<string, ExportPageRef | null>();
  const hub = controller.engine?.wiki ?? null;
  const unknown: string[] = [];
  for (const id of found.refs) {
    const page = pages.find((p) => p.id.toLowerCase() === id) ?? hub?.page(id);
    if (page) pageRefs.set(id, { title: page.title, icon: page.icon, kind: page.kind });
    else unknown.push(id);
  }
  if (api) {
    for (let at = 0; at < unknown.length; at += 200) {
      const ids = unknown.slice(at, at + 200);
      const got = await api.resolveWikiPages(ids).catch(() => []);
      for (const ref of got) pageRefs.set(ref.id.toLowerCase(), { title: ref.title, icon: ref.icon, kind: ref.kind });
    }
  }
  for (const id of unknown) if (!pageRefs.has(id)) pageRefs.set(id, null);

  // --- custom emoji, bookmarks' titles, math ------------------------------------------------------------------------
  const customEmoji = new Map<string, ExportEmoji>();
  await eachLimited([...found.emoji], async (name) => {
    const emoji = store.customEmoji.get(name);
    if (!emoji) return;
    let src: string | null = null;
    if (emoji.kind !== "text" && api) {
      try {
        const blob = await api.fetchBlob(imagePath("emoji", emoji.id, emoji.image_version), undefined, 2 * 1024 * 1024);
        src = await blobToDataUri(blob, blob.type.startsWith("image/") ? blob.type : emoji.content_type ?? "image/png");
      } catch {
        src = null;
      }
    }
    customEmoji.set(name, { emoji, src });
  });
  const linkTitles = new Map<string, string>();
  for (const url of found.bookmarks) {
    const title = controller.linkPreviews?.get(url)?.title;
    if (title) linkTitles.set(url, title);
  }
  const katex = found.math ? await loadKatex().catch(() => null) : null;

  const bundle: ExportBundle = { baseUrl: base, pages, skippedPages, files, tables, pageRefs, users, groups, customEmoji, linkTitles, katex };
  return { bundle, release: () => objectUrls.splice(0).forEach((url) => URL.revokeObjectURL(url)) };
}

function pageOf(page: PageOut, parentId: string, depth: number, nameOf: (id: string | null) => string | null): ExportPage {
  return {
    id: page.id,
    parentId,
    kind: page.kind,
    title: page.title,
    icon: page.icon,
    body: page.body,
    coverId: page.cover_attachment_id ?? null,
    coverOffset: page.cover_offset ?? 50,
    font: page.font ?? "default",
    smallText: !!page.small_text,
    updatedBy: nameOf(page.updated_by),
    updatedAt: page.updated_at,
    depth,
  };
}

/** `run` over `items`, EXPORT_LIMITS.concurrency at a time (in their order). */
async function eachLimited<T>(items: readonly T[], run: (item: T) => Promise<void>): Promise<void> {
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const item = items[next++]!;
      await run(item);
    }
  };
  await Promise.all(Array.from({ length: Math.min(EXPORT_LIMITS.concurrency, items.length) }, worker));
}

/** A picture's bytes as a `data:` URI (in chunks: a large picture would overflow the call stack in one). */
export async function blobToDataUri(blob: Blob, type: string): Promise<string> {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let binary = "";
  for (let at = 0; at < bytes.length; at += 0x8000) binary += String.fromCharCode(...bytes.subarray(at, at + 0x8000));
  const mime = /^image\/[a-z0-9.+-]+$/i.test(type) ? type.toLowerCase() : "application/octet-stream";
  return `data:${mime};base64,${btoa(binary)}`;
}
