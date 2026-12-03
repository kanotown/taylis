/**
 * M156 (WIKI.md §32): what the 見たまま page editor draws for an image block (its caption field, the handles that resize
 * it, its alignment) and for `[[toc]]` (the headings of the document being edited, live). Both are drawn by React into
 * the atoms' elements (pageEditorSchema.ts portalView, `data-pe-own` marks what takes its own events).
 */
import type { Editor } from "@tiptap/core";
import type { Node as PMNode } from "@tiptap/pm/model";
import { AlignCenter, AlignLeft, AlignRight, Shrink } from "lucide-react";
import { type MouseEvent as ReactMouseEvent, type ReactNode, useEffect, useRef, useState } from "react";

import type { ImageAlign } from "./markdown";
import type { ImageAttrs, ImageLayout } from "./pageEditorSchema";
import { cn } from "./primitives";
import { t } from "../i18n";

/** The narrowest an image may be made (percent of the text column), as the dialect reads `#w=`. */
const MIN_WIDTH = 10;

/**
 * An image block in the editor: the picture at its width and alignment, a handle on each side to drag its width (in
 * percent of the column, 10–100), small buttons for its alignment and its own size, and 「キャプションを追加」 under it
 * (the alt). Each change is one change of the node's attributes (written as `#w=…&align=…` and the alt).
 */
export function ImageBlock({ attrs, editable, image, onChange, onDone }: {
  attrs: ImageAttrs;
  editable: boolean;
  image: (layout: ImageLayout) => ReactNode;
  onChange: (next: Partial<ImageAttrs>) => void;
  /** Enter in the caption: the caret goes on under the image. */
  onDone: () => void;
}) {
  const block = useRef<HTMLDivElement>(null);
  const frame = useRef<HTMLDivElement>(null);
  const [dragWidth, setDragWidth] = useState<number | null>(null);
  const [draft, setDraft] = useState(attrs.alt);
  const editing = useRef(false);
  useEffect(() => {
    if (!editing.current) setDraft(attrs.alt);
  }, [attrs.alt]);
  const width = dragWidth ?? attrs.width;
  const align = attrs.align;

  const commitCaption = () => {
    editing.current = false;
    const value = draft.replace(/\s*\n\s*/g, " ");
    if (value !== attrs.alt) onChange({ alt: value });
  };

  const resize = (side: "left" | "right") => (event: ReactMouseEvent) => {
    const box = block.current?.getBoundingClientRect();
    const own = frame.current?.getBoundingClientRect();
    if (!box || !own || box.width <= 0 || event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    let last = attrs.width ?? Math.round((own.width / box.width) * 100);
    const move = (e: MouseEvent) => {
      const dx = (e.clientX - startX) * (side === "right" ? 1 : -1) * (align === "center" ? 2 : 1);
      last = Math.max(MIN_WIDTH, Math.min(100, Math.round(((own.width + dx) / box.width) * 100)));
      setDragWidth(last);
    };
    const up = () => {
      document.removeEventListener("mousemove", move);
      document.removeEventListener("mouseup", up);
      setDragWidth(null);
      if (last !== attrs.width) onChange({ width: last });
    };
    document.addEventListener("mousemove", move);
    document.addEventListener("mouseup", up);
  };

  const alignButton = (value: ImageAlign, icon: ReactNode, label: string) => {
    const pressed = (align ?? "left") === value;
    return (
      <button
        type="button"
        data-pe-own=""
        aria-label={label}
        title={label}
        aria-pressed={pressed}
        className={cn("grid h-6 w-6 place-items-center rounded-md border border-line bg-canvas/90 text-muted shadow-sm hover:text-ink", pressed && "text-ink")}
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => onChange({ align: value === "left" ? null : value })}
      >
        {icon}
      </button>
    );
  };

  return (
    <div ref={block} className={cn("flex flex-col", align === "center" ? "items-center" : align === "right" ? "items-end" : "items-start")} data-image-block="">
      <div ref={frame} className="pe-image-frame" style={width ? { width: `${width}%` } : undefined} data-width={width ?? undefined}>
        {image({ width: width ? 100 : null, align: null, caption: false })}
        {editable && (
          <>
            <span data-pe-own="" data-side="left" className="pe-image-handle" role="separator" aria-label={t("docs.image.resize")} onMouseDown={resize("left")} />
            <span data-pe-own="" data-side="right" className="pe-image-handle" role="separator" aria-label={t("docs.image.resize")} onMouseDown={resize("right")} />
            <div data-pe-own="" className="pe-image-tools" role="toolbar" aria-label={t("docs.image.tools")}>
              {alignButton("left", <AlignLeft size={13} />, t("docs.image.alignLeft"))}
              {alignButton("center", <AlignCenter size={13} />, t("docs.image.alignCenter"))}
              {alignButton("right", <AlignRight size={13} />, t("docs.image.alignRight"))}
              {attrs.width !== null && (
                <button
                  type="button"
                  data-pe-own=""
                  aria-label={t("docs.image.originalSize")}
                  title={t("docs.image.originalSize")}
                  className="grid h-6 w-6 place-items-center rounded-md border border-line bg-canvas/90 text-muted shadow-sm hover:text-ink"
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => onChange({ width: null })}
                >
                  <Shrink size={13} />
                </button>
              )}
            </div>
          </>
        )}
        {editable ? (
          <input
            data-pe-own=""
            className={cn("pe-image-caption", align === "center" && "text-center", align === "right" && "text-right")}
            value={draft}
            placeholder={t("docs.image.captionPlaceholder")}
            aria-label={t("docs.image.caption")}
            onFocus={() => (editing.current = true)}
            onChange={(event) => setDraft(event.target.value)}
            onBlur={commitCaption}
            onKeyDown={(event) => {
              if (event.nativeEvent.isComposing || event.key === "Process") return;
              if (event.key === "Enter") {
                event.preventDefault();
                commitCaption();
                onDone();
              } else if (event.key === "Escape") {
                event.preventDefault();
                setDraft(attrs.alt);
                editing.current = false;
                onDone();
              }
            }}
          />
        ) : (
          attrs.alt && <span className={cn("-mt-1 mb-2 block text-xs text-muted", align === "center" && "text-center", align === "right" && "text-right")}>{attrs.alt}</span>
        )}
      </div>
    </div>
  );
}

/** A heading of the document as `[[toc]]` lists it: its level, text and position. */
export interface EditorHeading {
  level: number;
  text: string;
  pos: number;
}

/** The headings of the editor's document (canvasText.outline's, of the document: in callouts and toggles, toggle headings). */
export function editorHeadings(doc: PMNode): EditorHeading[] {
  const out: EditorHeading[] = [];
  doc.descendants((node, pos) => {
    if (node.type.name === "heading") {
      if (node.textContent.trim()) out.push({ level: Number(node.attrs.level) || 1, text: node.textContent.trim(), pos });
      return false;
    }
    if (node.type.name === "toggle" && node.attrs.heading) {
      const title = node.firstChild?.textContent.trim() ?? "";
      if (title) out.push({ level: Number(node.attrs.heading), text: title, pos });
      return true;
    }
    return node.type.name === "doc" || node.type.name === "callout" || node.type.name === "toggle";
  });
  return out;
}

/** `[[toc]]` in the editor: the headings as they are edited (each change, at the next frame); a click scrolls to one. */
export function EditorToc({ editor }: { editor: () => Editor | null }) {
  const [headings, setHeadings] = useState<EditorHeading[]>(() => {
    const current = editor();
    return current ? editorHeadings(current.state.doc) : [];
  });
  useEffect(() => {
    const current = editor();
    if (!current) return;
    let frame = 0;
    const update = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => setHeadings(editorHeadings(current.state.doc)));
    };
    update();
    current.on("update", update);
    return () => {
      cancelAnimationFrame(frame);
      current.off("update", update);
    };
  }, [editor]);
  const jump = (pos: number) => {
    const current = editor();
    const dom = current?.view.nodeDOM(pos);
    if (!(dom instanceof HTMLElement)) return;
    // Closed toggles around it open first (their chevron, as a click would).
    for (let toggle = dom.parentElement?.closest(".pe-toggle:not([data-open])"); toggle; toggle = toggle.parentElement?.closest(".pe-toggle:not([data-open])")) (toggle.querySelector(":scope > .pe-toggle-chevron") as HTMLElement | null)?.click();
    dom.scrollIntoView({ block: "start", behavior: "smooth" });
  };
  if (headings.length === 0) return <div className="my-2 text-sm text-muted">{t("docs.toc.empty")}</div>;
  return (
    <nav aria-label={t("docs.toc.label")} className="my-2 flex flex-col items-start" data-pe-own="">
      {headings.map((heading) => (
        <button
          key={heading.pos}
          type="button"
          className="max-w-full truncate rounded px-1 py-0.5 text-left text-sm text-muted underline decoration-line underline-offset-4 hover:bg-ink/4 hover:text-ink"
          style={{ marginLeft: `${(heading.level - 1) * 1.125}rem` }}
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => jump(heading.pos)}
        >
          {heading.text}
        </button>
      ))}
    </nav>
  );
}
