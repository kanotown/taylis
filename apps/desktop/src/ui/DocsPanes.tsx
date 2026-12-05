/**
 * M239 (MOBILE_UI.md §34.4): the Docs page's right-hand panes (comments, a database row's peek). Each is dragged by its
 * left edge (double-click resets; the width is kept on this device, docsLayout.ts) and stands beside the page while the
 * page keeps DOCS_PANE_PAGE_MIN next to it; below that it floats over the page's right side instead of squeezing it.
 */
import { createContext, type HTMLAttributes, type KeyboardEvent, type PointerEvent, type ReactNode, useCallback, useEffect, useRef, useState } from "react";

import { t } from "../i18n";
import { clampPaneWidth, defaultDocsPaneWidth, DOCS_PANE_MAX, DOCS_PANE_MIN, docsOverlayWidth, docsPaneMode, type DocsPaneKind, storedDocsPaneWidth, writeDocsPaneWidth } from "./docsLayout";
import { cn } from "./primitives";

/**
 * What a page offers the panes opened inside it: where a database row's peek goes (a box-less element in the page's
 * row beside the content) and the page's width (`area`, 0 until measured) less what stands beside it already.
 */
export interface DocsPaneHost {
  host: HTMLElement | null;
  area: number;
  reserved: number;
}

export const DocsPaneContext = createContext<DocsPaneHost | null>(null);

/** An element's width, kept up to date (0 until laid out, and where there is no ResizeObserver: a test's DOM). */
export function useWidth<T extends HTMLElement>(): [(node: T | null) => void, number] {
  const [width, setWidth] = useState(0);
  const observer = useRef<ResizeObserver | null>(null);
  const ref = useCallback((node: T | null) => {
    observer.current?.disconnect();
    observer.current = null;
    if (!node) return;
    const measure = () => setWidth(Math.round(node.getBoundingClientRect().width));
    measure();
    if (typeof ResizeObserver === "undefined") return;
    observer.current = new ResizeObserver(measure);
    observer.current.observe(node);
  }, []);
  useEffect(() => () => observer.current?.disconnect(), []);
  return [ref, width];
}

/** Drags a width by a separator: `dir` 1 grows to the right (a left column), -1 to the left (a right-hand pane). */
export function startWidthDrag(event: PointerEvent<HTMLElement>, start: number, dir: 1 | -1, clamp: (value: number) => number, onMove: (value: number) => void, onEnd: (value: number) => void) {
  if (event.button !== 0) return;
  event.preventDefault();
  const startX = event.clientX;
  let width = start;
  const move = (e: globalThis.PointerEvent) => {
    width = clamp(start + dir * (e.clientX - startX));
    onMove(width);
  };
  const up = () => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
    onEnd(width);
  };
  document.body.style.cursor = "col-resize";
  document.body.style.userSelect = "none";
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
}

/** ← / → on a focused separator: 16 px a press (Shift: 64), Home / End to the bounds; null: not one of those keys. */
export function separatorStep(event: Pick<KeyboardEvent, "key" | "shiftKey">, width: number, min: number, max: number, dir: 1 | -1): number | null {
  const step = event.shiftKey ? 64 : 16;
  if (event.key === "ArrowRight") return width + dir * step;
  if (event.key === "ArrowLeft") return width - dir * step;
  if (event.key === "Home") return dir === 1 ? min : max;
  if (event.key === "End") return dir === 1 ? max : min;
  return null;
}

export function DocsSidePane({ kind, area, reserved = 0, label, children, className, ...rest }: {
  kind: DocsPaneKind;
  /** The page's width (DocPage's section); 0: not measured, beside the page. */
  area: number;
  /** Another pane already beside the page (its width). */
  reserved?: number;
  label: string;
  children: ReactNode;
} & Omit<HTMLAttributes<HTMLElement>, "children">) {
  // The width I dragged it to, else its default (a peek's follows the page: defaultDocsPaneWidth).
  const [stored, setStored] = useState(() => storedDocsPaneWidth(kind));
  const width = stored ?? defaultDocsPaneWidth(kind, area);
  const mode = docsPaneMode(area, width, reserved);
  const shown = mode === "overlay" ? docsOverlayWidth(area, width) : width;
  const save = (value: number | null) => {
    const next = value === null ? null : clampPaneWidth(value, kind);
    setStored(next);
    writeDocsPaneWidth(kind, next);
  };
  return (
    <aside
      aria-label={label}
      data-docs-pane={kind}
      data-pane-mode={mode}
      {...rest}
      className={cn(
        "flex min-h-0 flex-col bg-canvas",
        mode === "overlay" ? "absolute inset-y-0 right-0 z-30 border-l border-line shadow-xl" : "relative shrink-0 border-l border-line",
        className,
      )}
      style={{ width: shown }}
    >
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label={t("docs.layout.paneWidth")}
        aria-valuemin={DOCS_PANE_MIN}
        aria-valuemax={DOCS_PANE_MAX}
        aria-valuenow={width}
        tabIndex={0}
        title={t("main.resizeHint")}
        onPointerDown={(event) => startWidthDrag(event, shown, -1, (value) => clampPaneWidth(value, kind), setStored, save)}
        onDoubleClick={() => save(null)}
        onKeyDown={(event) => {
          const next = separatorStep(event, width, DOCS_PANE_MIN, DOCS_PANE_MAX, -1);
          if (next === null) return;
          event.preventDefault();
          save(next);
        }}
        data-pane-resize=""
        className="absolute -left-1 top-0 z-20 h-full w-2 cursor-col-resize outline-none transition-colors hover:bg-accent/40 focus-visible:bg-accent/40 active:bg-accent/60"
      />
      {children}
    </aside>
  );
}
