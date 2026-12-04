/**
 * M234 (WIKI.md §34.3-15, §34.23): a Docs page's ⋯ 「書き出し」 — 「PDF（印刷）」, 「HTML」 and 「Markdown」 (the server's
 * export, as before), with 「子ページも含める」 for the first two when the page has pages below it.
 *
 * PDF: the page drawn for print (docExportHtml.ts) in a view of its own at the end of <body>, hidden on screen; while
 * printing only it shows (PRINT_ROOT_CSS), then window.print() — the browser's dialog on the Web and in Windows'
 * WebView2, the system's print panel in the macOS app (Tauri's `plugin:webview|print`, allowed in capabilities) — where
 * 「PDF として保存」 makes the file. The view stays until the print is over (`afterprint`; the macOS panel sends none, so
 * there it stays until the next export or the page closes).
 * HTML: the same drawing as one file (inline CSS, pictures as data URIs up to a cap), saved like other downloads
 * (Downloads or the save dialog in the app, the browser's download on the Web).
 * The export's code is a chunk of its own, loaded on the first export.
 */
import { FileCode, FileDown, FileText, Printer } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { t } from "../i18n";
import type { AppController } from "../state/app";
import type { ExportRoot } from "./docExportCollect";
import { MenuCheckboxItem, MenuItem, MenuSeparator, MenuSub, MenuSubContent, MenuSubTrigger } from "./primitives";

interface PrintJob {
  id: number;
  css: string;
  markup: string;
  rootId: string;
  title: string;
  release: () => void;
}

export interface DocExporter {
  busy: boolean;
  subpages: boolean;
  setSubpages: (on: boolean) => void;
  print: (root: ExportRoot) => Promise<void>;
  html: (root: ExportRoot) => Promise<void>;
  /** The print view (render it anywhere: it is a portal to <body>). */
  portal: ReactNode;
}

/** How long to wait for the print view's pictures before printing anyway. */
export const PRINT_IMAGE_WAIT_MS = 8000;

export function useDocExport(controller: AppController): DocExporter {
  const [busy, setBusy] = useState(false);
  const [subpages, setSubpages] = useState(false);
  const [job, setJob] = useState<PrintJob | null>(null);
  const seq = useRef(0);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  const run = async (root: ExportRoot, mode: "print" | "html") => {
    if (busy) return;
    setBusy(true);
    const preparing = t("docs.export.preparing");
    controller.setNotice(preparing);
    try {
      const [{ collectExport }, docExport] = await Promise.all([import("./docExportCollect"), import("./docExportHtml")]);
      const collected = await collectExport(controller, root, { mode, subpages });
      if (mode === "html") {
        const html = docExport.renderExportDocument(collected.bundle);
        collected.release();
        if (controller.notice === preparing) controller.setNotice(null);
        await controller.saveFile(docExport.exportFileName(root.title || t("docs.untitled"), "html"), new Blob([html], { type: "text/html" }));
        return;
      }
      if (!live.current) {
        collected.release();
        return;
      }
      if (controller.notice === preparing) controller.setNotice(null);
      setJob({ id: ++seq.current, css: docExport.PRINT_ROOT_CSS, markup: docExport.renderExportMarkup(collected.bundle), rootId: docExport.PRINT_ROOT_ID, title: root.title || t("docs.untitled"), release: collected.release });
    } catch (error) {
      if (controller.notice === preparing) controller.setNotice(null);
      controller.setError(error);
    } finally {
      if (live.current) setBusy(false);
    }
  };

  // A new job: its pictures loaded (or a while passed), the document named after the page (a browser's PDF file name),
  // then the print dialog. The job's pictures are freed when the next one comes or the page closes.
  useEffect(() => {
    if (!job) return;
    let cancelled = false;
    const before = document.title;
    const done = () => {
      document.title = before;
    };
    const after = () => {
      done();
      setJob((current) => (current === job ? null : current));
    };
    window.addEventListener("afterprint", after);
    void (async () => {
      await picturesReady(document.getElementById(job.rootId), PRINT_IMAGE_WAIT_MS);
      if (cancelled) return;
      document.title = job.title;
      try {
        // Tauri on macOS: a promise (the native print panel); elsewhere undefined (a browser's dialog blocks until closed).
        const result: unknown = window.print();
        if (result && typeof (result as Promise<unknown>).then === "function") await result;
      } catch (error) {
        done();
        if (!cancelled) controller.setError(error);
      }
    })();
    return () => {
      cancelled = true;
      window.removeEventListener("afterprint", after);
      done();
      job.release();
    };
  }, [job, controller]);

  const portal = job
    ? createPortal(
        <div id={job.rootId} data-print-job={job.id}>
          <style>{job.css}</style>
          <div dangerouslySetInnerHTML={{ __html: job.markup }} />
        </div>,
        document.body,
      )
    : null;

  return { busy, subpages, setSubpages, print: (root) => run(root, "print"), html: (root) => run(root, "html"), portal };
}

/** Every <img> of the print view loaded or failed, or `ms` passed. */
async function picturesReady(root: HTMLElement | null, ms: number): Promise<void> {
  if (!root) return;
  const pending = [...root.querySelectorAll("img")].filter((img) => !img.complete).map((img) => new Promise<void>((resolve) => {
    img.addEventListener("load", () => resolve(), { once: true });
    img.addEventListener("error", () => resolve(), { once: true });
  }));
  if (pending.length === 0) return;
  await Promise.race([Promise.all(pending), new Promise<void>((resolve) => setTimeout(resolve, ms))]);
}

/** ⋯ 「書き出し」 › PDF（印刷）・HTML・Markdown, and 「子ページも含める」 (PDF and HTML) when the page has subpages. */
export function DocExportMenu({ exporter, root, hasChildren, onMarkdown }: { exporter: DocExporter; root: () => ExportRoot; hasChildren: boolean; onMarkdown: () => void }) {
  return (
    <MenuSub>
      <MenuSubTrigger data-export-menu="" disabled={exporter.busy}>
        <FileDown size={14} /> {t("docs.export.menu")}
      </MenuSubTrigger>
      <MenuSubContent>
        <MenuItem onSelect={() => void exporter.print(root())} disabled={exporter.busy} data-export="pdf"><Printer size={14} /> {t("docs.export.pdf")}</MenuItem>
        <MenuItem onSelect={() => void exporter.html(root())} disabled={exporter.busy} data-export="html"><FileCode size={14} /> {t("docs.export.html")}</MenuItem>
        <MenuItem onSelect={onMarkdown} data-export="markdown"><FileText size={14} /> {t("docs.export.markdown")}</MenuItem>
        {hasChildren && (
          <>
            <MenuSeparator />
            <MenuCheckboxItem checked={exporter.subpages} onCheckedChange={(on) => exporter.setSubpages(on)} onSelect={(event) => event.preventDefault()} data-export-subpages="">
              {t("docs.export.subpages")}
            </MenuCheckboxItem>
          </>
        )}
      </MenuSubContent>
    </MenuSub>
  );
}
