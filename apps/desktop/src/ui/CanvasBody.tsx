/**
 * A canvas rendered (CANVAS.md §4.2): the message renderer's blocks plus tasks with boxes that tick (§4.4 「チェックの
 * 切り替え」), images of the canvas (M44: ui/CanvasImage.tsx) and rules. Headings get anchors for the outline.
 * §23: each top-level block sits in a box-less wrapper (`display: contents`, so no layout changes) with `data-line`,
 * the source line it starts on, for the editor's scroll sync (canvasScrollSync.ts).
 * M149 (WIKI.md §22.5): callouts (an icon and a tinted box), toggles (closed until opened; the state is this screen's,
 * never the body's) and embedded databases (the view itself, ui/DatabaseView.tsx), their content drawn by the same
 * function (a task inside ticks its own line of the body).
 * M156 (WIKI.md §32): a callout's own colour, toggle headings, images at their width and alignment, bookmarks (a URL
 * alone in its paragraph: ui/BookmarkCard.tsx), `[[toc]]`, code blocks with 「折り返す」 and 「コピー」, highlights.
 * M223 (WIKI.md §34.13): file blocks (a line that is only `[name](attachment:<id>)`: ui/CanvasFile.tsx) and an allowed
 * provider's bookmark as its click-to-load embed (BookmarkCard → EmbedCard).
 */
import { ChevronRight, FileLock2, ListTodo } from "lucide-react";
import { type ReactNode, useSyncExternalStore } from "react";

import type { AppController } from "../state/app";
import { BookmarkCard } from "./BookmarkCard";
import { CanvasFile } from "./CanvasFile";
import { CanvasImage } from "./CanvasImage";
import { anchorLineOf } from "./canvasScrollSync";
import { outline, type OutlineEntry } from "./canvasText";
import { CodeBlockView } from "./CodeBlockView";
import { useCompact } from "./compact";
import { DatabaseView } from "./DatabaseView";
import { type Block, parseBlocksWithLines } from "./markdown";
import { BlockView, inline, type InlineOptions } from "./MessageBody";
import { PageLinkChip } from "./PageLinkChip";
import type { DateReminders } from "./DateChip";
import { cn } from "./primitives";
import { t } from "../i18n";

export const headingAnchor = (line: number) => `canvas-h-${line}`;

export function CanvasBody({ body, controller, onToggleTask, onMakeTask = null, className, dateReminders = null }: {
  body: string;
  controller: AppController;
  /** M233: a Docs page's reminders on its date chips (DocPage); null: the chips only say their dates. */
  dateReminders?: DateReminders | null;
  /** null: the boxes only show (read only). */
  onToggleTask: ((line: number, done: boolean) => void) | null;
  /** M72 (CANVAS.md §18.3): 「タスクにする」 on an open item (its line in the body); null: not offered. */
  onMakeTask?: ((line: number) => void) | null;
  className?: string;
}) {
  const store = controller.store;
  const options: InlineOptions = {
    internalBase: controller.api?.baseUrl,
    onOpenMessage: (id) => void controller.openPermalink(id),
    customEmoji: store.customEmoji,
    controller,
    groups: store.groups,
    dateReminders,
  };
  const { blocks, lines: ranges } = parseBlocksWithLines(body, { canvas: true });
  const sourceLines = body.replace(/\r\n?/g, "\n").split("\n");
  // An image keeps its element (and its fetched picture) while text above it changes: keyed by its id, not its place.
  const seen = new Map<string, number>();
  const imageKey = (id: string) => {
    const n = (seen.get(id) ?? 0) + 1;
    seen.set(id, n);
    return `img:${id}:${n}`;
  };
  /**
   * A block's key among its siblings: images by their picture, embeds by what they show (their rows stay loaded); M223:
   * files and bookmarks too (a video playing or a provider's frame stays while the text above it changes).
   */
  const keyOf = (block: Block, index: number): string | number =>
    block.kind === "image" ? imageKey(block.attachmentId) : block.kind === "file" ? imageKey(`file:${block.attachmentId}`) : block.kind === "bookmark" ? imageKey(`bookmark:${block.url}`) : block.kind === "embed" ? imageKey(`embed:${block.pageId}:${block.viewId ?? ""}`) : index;
  const children = (inner: Block[]) => inner.map((child, i) => <div key={keyOf(child, i)} className="contents">{renderBlock(child, i)}</div>);
  /** M156: the page's headings, worked out once a `[[toc]]` needs them. */
  let toc: OutlineEntry[] | undefined;

  const renderBlock = (block: Block, index: number): ReactNode => {
    if (block.kind === "task") {
      return (
        <ul className="my-1 list-none pl-0.5" role="list">
          {block.items.map((item) => (
            <li key={item.line} className={cn("group/task flex items-start gap-2", item.level > 0 && "ml-6")}>
              <input
                type="checkbox"
                checked={item.done}
                disabled={!onToggleTask}
                aria-label={item.done ? t("canvasBody.undone") : t("tasks.dialog.complete")}
                onChange={(event) => onToggleTask?.(item.line, event.target.checked)}
                className="mt-[7px] h-4 w-4 shrink-0 accent-[var(--accent)]"
              />
              <span className={cn("min-w-0", item.done && "text-muted line-through")}>{inline(item.tokens, store.users, options)}</span>
              {onMakeTask && !item.done && (
                <button
                  type="button"
                  title={t("canvasBody.makeTaskTitle")}
                  aria-label={t("actions.task")}
                  data-make-task={item.line}
                  onClick={() => onMakeTask(item.line)}
                  className="ml-auto mt-1 inline-flex h-6 shrink-0 items-center gap-1 rounded-md px-1.5 text-xs text-muted opacity-0 transition-opacity hover:bg-ink/6 hover:text-ink focus-visible:opacity-100 group-hover/task:opacity-100 pointer-coarse:opacity-70"
                >
                  <ListTodo size={14} />
                  <span className="max-md:sr-only">{t("actions.task")}</span>
                </button>
              )}
            </li>
          ))}
        </ul>
      );
    }
    if (block.kind === "image") {
      // M44: the canvas's images (attachments bound to it), fetched with the token like a message's photos. M156: at
      // the width and alignment of their fragment, the caption (the alt) under them.
      return <CanvasImage controller={controller} attachmentId={block.attachmentId} alt={block.alt} width={block.width} align={block.align} />;
    }
    // M156 (WIKI.md §32): a URL alone in its paragraph is a card; `[[toc]]` the page's headings; code with its tools.
    if (block.kind === "bookmark") return <BookmarkCard controller={controller} url={block.url} />;
    if (block.kind === "file") return <CanvasFile controller={controller} attachmentId={block.attachmentId} name={block.name} />;
    if (block.kind === "toc") return <TableOfContents entries={toc ??= outline(body)} />;
    if (block.kind === "codeblock") return <CodeBlockView text={block.text} lang={block.lang} onCopy={(text) => void controller.copyToClipboard(text, t("app.textCopied"))} />;
    if (block.kind === "heading" && block.line !== undefined) {
      const size = block.level === 1 ? "text-2xl" : block.level === 2 ? "text-xl" : block.level === 3 ? "text-lg" : "text-base"; // h4: body size, bold
      // The first block gets no space above (`first:` would match every wrapped block).
      return (
        <div id={headingAnchor(block.line)} className={cn("mb-1 scroll-mt-4 font-bold leading-tight", index === 0 ? "mt-0" : "mt-4", size)}>
          {inline(block.tokens, store.users, options)}
        </div>
      );
    }
    if (block.kind === "callout") {
      return (
        <div className="callout my-2 flex gap-2.5 rounded-lg px-3.5 py-2" data-tone={block.tone} data-callout={block.line}>
          {block.icon && (
            <span className="shrink-0 select-none text-[1.15em] leading-7" aria-hidden="true">
              {inline([{ kind: "text", text: block.icon }], store.users, options)}
            </span>
          )}
          <div className="min-w-0 flex-1">{children(block.blocks)}</div>
        </div>
      );
    }
    if (block.kind === "toggle") {
      // <details>: closed at first, opened and closed by the reader (the keyboard too); nothing is written to the body.
      // M156: a toggle heading is drawn as its heading (the outline and `[[toc]]` jump to it, opening it).
      const heading = block.heading;
      const size = heading === 1 ? "text-2xl" : heading === 2 ? "text-xl" : heading === 3 ? "text-lg" : "";
      return (
        <details className={cn("canvas-toggle group/toggle my-1", heading && (index === 0 ? "mt-0" : "mt-3"))} data-toggle={block.line} data-heading={heading ?? undefined}>
          <summary id={heading ? headingAnchor(block.line) : undefined} className={cn("flex cursor-pointer list-none items-start gap-1 rounded-md py-0.5 pr-1 hover:bg-ink/4 [&::-webkit-details-marker]:hidden", heading && "scroll-mt-4")}>
            <ChevronRight size={16} className={cn("shrink-0 text-muted transition-transform group-open/toggle:rotate-90", heading === 1 ? "mt-2.5" : heading === 2 ? "mt-2" : "mt-1.5")} aria-hidden="true" />
            <span className={cn("min-w-0", heading ? `font-bold leading-tight ${size} py-0.5` : "font-medium")} role={heading ? "heading" : undefined} aria-level={heading ?? undefined}>
              {block.title.length > 0 ? inline(block.title, store.users, options) : <span className="text-muted">{t("canvasBody.toggleUntitled")}</span>}
            </span>
          </summary>
          <div className="pl-5">{children(block.blocks)}</div>
        </details>
      );
    }
    if (block.kind === "embed") return <DatabaseEmbed controller={controller} pageId={block.pageId} viewId={block.viewId} />;
    return <BlockView block={block} users={store.users} options={options} />;
  };

  return (
    <div className={cn("body canvas-body text-[15px] leading-7", className)}>
      {blocks.map((block, index) => {
        const range = ranges[index]!;
        return (
          <div key={keyOf(block, index)} className="contents" data-line={anchorLineOf(sourceLines, range.from, range.to)}>
            {renderBlock(block, index)}
          </div>
        );
      })}
    </div>
  );
}

/**
 * M156: scrolls to the heading of a body line (`headingAnchor`), opening the toggles it is in first (a closed
 * `<details>` draws nothing to scroll to). The side outline and `[[toc]]` jump with it.
 */
export function jumpToHeading(line: number): void {
  const target = document.getElementById(headingAnchor(line));
  if (!target) return;
  for (let details = target.parentElement?.closest("details"); details; details = details.parentElement?.closest("details")) details.open = true;
  target.scrollIntoView({ block: "start", behavior: "smooth" });
}

/** M156 (WIKI.md §32): `[[toc]]` — the page's headings (canvasText.outline), indented by level; a click jumps to one. */
function TableOfContents({ entries }: { entries: readonly OutlineEntry[] }) {
  if (entries.length === 0) return <div data-toc="" className="my-2 text-sm text-muted">{t("docs.toc.empty")}</div>;
  return (
    <nav data-toc="" aria-label={t("docs.toc.label")} className="my-2 flex flex-col items-start">
      {entries.map((entry) => (
        <button
          key={entry.line}
          type="button"
          className="max-w-full truncate rounded px-1 py-0.5 text-left text-sm text-muted underline decoration-line underline-offset-4 hover:bg-ink/4 hover:text-ink"
          style={{ marginLeft: `${(entry.level - 1) * 1.125}rem` }}
          onClick={() => jumpToHeading(entry.line)}
        >
          {entry.text || t("docs.untitled")}
        </button>
      ))}
    </nav>
  );
}

/** M149: what an embed shows when its database cannot be read (gone, not shared, not a database): never its name. */
function EmbedUnavailable({ pageId }: { pageId: string }) {
  return (
    <div data-embed-unavailable={pageId} className="my-3 flex items-center gap-2 rounded-xl border border-dashed border-line px-3 py-3 text-sm text-muted" title={t("docs.unreadablePageHint")}>
      <FileLock2 size={15} className="shrink-0" aria-hidden="true" />
      {t("docs.unreadablePage")}
    </div>
  );
}

/**
 * M149 (WIKI.md §22.5): an embedded database — its view as on its own page (at most EMBED_ROWS rows, 「すべて表示」
 * opens it), editable with my rights there. A page I cannot read is a placeholder; a page that is not a database, its
 * link.
 */
export function DatabaseEmbed({ controller, pageId, viewId, hostPageId = null, onView }: {
  controller: AppController;
  pageId: string;
  viewId: string | null;
  /** M222 (WIKI.md §34.3-3): the page holding the embed and, when it is being edited, how to point it at a view. */
  hostPageId?: string | null;
  onView?: (viewId: string | null) => void;
}) {
  const hub = controller.engine?.wiki ?? null;
  useSyncExternalStore((listener) => hub?.subscribe(listener) ?? (() => {}), () => hub?.version ?? 0);
  const compact = useCompact();
  const ref = hub ? hub.resolve(pageId) : undefined;
  if (ref === null) return <EmbedUnavailable pageId={pageId} />;
  if (ref && ref.kind !== "database") return <div className="my-1"><PageLinkChip controller={controller} pageId={pageId} /></div>;
  return (
    <DatabaseView
      key={`${pageId}:${viewId ?? ""}`}
      controller={controller}
      databaseId={pageId}
      compact={compact}
      renderPeek={() => null}
      onOpenRowPage={(rowId) => controller.requestOpenPage(rowId)}
      embed={{
        viewId,
        hostPageId,
        onView: hostPageId ? onView : undefined,
        header: <PageLinkChip controller={controller} pageId={pageId} />,
        onOpenAll: () => controller.requestOpenPage(pageId),
        unavailable: <EmbedUnavailable pageId={pageId} />,
      }}
    />
  );
}
