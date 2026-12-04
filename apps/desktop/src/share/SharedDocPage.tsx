/**
 * M236 (docs/WIKI.md §34.3-17, §34.25): the public page of a Docs page's link 「リンクで公開」, `/s/p.<token>` — what someone
 * outside the workspace reads without signing in. The page (its cover, icon, title and body with every block of the canvas
 * dialect) is drawn by the same static markup as M234's export (ui/docExportHtml.ts) in the reader's light or dark:
 * embeds as their link (no frames), pictures and files by the signed addresses the server gave (an hour), toggles open.
 * With the subpages: the path from the shared page (never above it) and the pages below it the link shows, each at
 * `#p=<id>` so the browser's back button works. A password link shows only the password field until it is unlocked.
 *
 * What the server left out never reaches this page: embedded databases, comments, who made or changed the page, where it
 * is in the workspace and its sharing; a link to a page the link does not show is its label as text.
 */
import { ChevronRight, FileText, Loader2 } from "lucide-react";
import { type MouseEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ApiError, describeError } from "../api/errors";
import type { SharedPageOut, SharedWikiInfoOut } from "../api/types";
import { intlLocale, t } from "../i18n";
import { DOC_CSS, DOC_THEMED_CSS, type ExportBundle, type ExportFile, renderPageArticle } from "../ui/docExportHtml";
import { loadKatex } from "../ui/MathView";
import { ShareApi } from "./api";
import { PasswordForm } from "./SharePage";

type Katex = NonNullable<ExportBundle["katex"]>;

/** The pictures drawn in the page (anything else is a card with its download). */
const PICTURES = new Set(["image/png", "image/jpeg", "image/gif", "image/webp"]);
/** The server signs the files' addresses for an hour: a page shown longer than this is read again when looked at. */
export const REFRESH_AFTER_MS = 45 * 60 * 1000;

/** The page shown: `#p=<id>` (a page below the shared one), else the shared page. */
export function pageFromHash(hash: string): string | null {
  const match = /^#p=([0-9a-f-]{36})$/i.exec(hash);
  return match ? match[1]!.toLowerCase() : null;
}

/** The server's answer as M234's bundle: the page, its files by their signed addresses, the pages the link shows. */
export function bundleOf(page: SharedPageOut, origin: string, katex: Katex | null): ExportBundle {
  const files = new Map<string, ExportFile>();
  const downloads = new Map<string, string>();
  for (const file of page.files) {
    const id = file.id.toLowerCase();
    downloads.set(id, file.download_url);
    files.set(
      id,
      PICTURES.has(file.content_type.toLowerCase())
        ? { state: "inline", filename: file.filename, contentType: file.content_type, size: file.size_bytes, src: file.url }
        : { state: "card", filename: file.filename, contentType: file.content_type, size: file.size_bytes, reason: "file" },
    );
  }
  const shown = new Map<string, { title: string; icon: string | null; kind: "page" }>();
  for (const ref of [...page.pages, ...page.children, ...page.breadcrumbs]) shown.set(ref.id.toLowerCase(), { title: ref.title, icon: ref.icon ?? null, kind: "page" });
  return {
    baseUrl: origin,
    pages: [
      {
        id: page.id,
        parentId: null,
        kind: "page",
        title: page.title,
        icon: page.icon ?? null,
        body: page.body,
        coverId: page.cover_attachment_id ?? null,
        coverOffset: page.cover_offset,
        font: page.font,
        smallText: page.small_text,
        updatedBy: null,
        updatedAt: null,
        depth: 0,
      },
    ],
    skippedPages: 0,
    files,
    tables: new Map(),
    pageRefs: shown,
    users: new Map(Object.entries(page.users)),
    groups: new Map(Object.entries(page.groups)),
    customEmoji: new Map(),
    linkTitles: new Map(),
    katex,
    pageHref: (id) => (shown.has(id.toLowerCase()) || id.toLowerCase() === page.id.toLowerCase() ? `#p=${id.toLowerCase()}` : null),
    fileHref: (id) => downloads.get(id.toLowerCase()) ?? null,
  };
}

type Phase =
  | { kind: "loading" }
  | { kind: "error"; message: string; gone: boolean }
  | { kind: "password"; info: SharedWikiInfoOut }
  | { kind: "open"; info: SharedWikiInfoOut };

export function SharedDocPage({ api }: { api: ShareApi }) {
  const [phase, setPhase] = useState<Phase>({ kind: "loading" });
  const load = useCallback(async () => {
    try {
      const info = await api.pageInfo();
      setPhase(info.password_required && !info.unlocked ? { kind: "password", info } : { kind: "open", info });
    } catch (error) {
      setPhase({ kind: "error", message: describeError(error), gone: error instanceof ApiError && (error.status === 404 || error.status === 410) });
    }
  }, [api]);
  useEffect(() => {
    void load();
  }, [load]);
  const workspace = phase.kind === "password" || phase.kind === "open" ? phase.info.workspace_name : "";

  return (
    <div className="flex min-h-dvh flex-col bg-canvas text-ink">
      <header className="border-b border-line">
        <div className="mx-auto flex h-12 max-w-5xl items-center gap-2 px-4">
          <strong className="truncate text-sm">{workspace || "Taylis"}</strong>
          <span className="text-sm text-muted">{t("share.page.header")}</span>
        </div>
      </header>
      <main className="w-full flex-1">
        {phase.kind === "loading" && <div className="flex justify-center py-16 text-muted"><Loader2 size={22} className="animate-spin" aria-label={t("common.loading")} /></div>}
        {phase.kind === "error" && <Problem gone={phase.gone} message={phase.message} onRetry={() => void load()} />}
        {phase.kind === "password" && (
          <div className="px-4">
            <PasswordForm unlock={(password) => api.unlockPage(password)} onUnlocked={() => void load()} />
          </div>
        )}
        {phase.kind === "open" && phase.info.root_id && <SharedPages api={api} info={phase.info} rootId={phase.info.root_id} />}
      </main>
      <footer className="border-t border-line">
        <p className="mx-auto max-w-5xl px-4 py-3 text-xs text-muted">{t("share.page.footer", { workspace: workspace || "Taylis" })}</p>
      </footer>
    </div>
  );
}

function Problem({ gone, message, onRetry }: { gone: boolean; message: string; onRetry?: () => void }) {
  return (
    <div role="alert" data-share-error="" className="mx-auto max-w-md px-4 py-16 text-center">
      <p className="text-base font-semibold">{gone ? t("share.goneTitle") : t("share.errorTitle")}</p>
      <p className="mt-2 text-sm text-muted">{message}</p>
      {!gone && onRetry && <button type="button" className="mt-4 rounded-lg border border-line px-4 py-1.5 text-sm hover:bg-ink/6" onClick={onRetry}>{t("common.retry")}</button>}
    </div>
  );
}

type Shown =
  | { kind: "loading" }
  | { kind: "error"; message: string; status: number | null }
  | { kind: "page"; page: SharedPageOut; katex: Katex | null; at: number };

function SharedPages({ api, info, rootId }: { api: ShareApi; info: SharedWikiInfoOut; rootId: string }) {
  const [pageId, setPageId] = useState(() => pageFromHash(window.location.hash) ?? rootId.toLowerCase());
  const [shown, setShown] = useState<Shown>({ kind: "loading" });
  useEffect(() => {
    const onHash = () => {
      const next = pageFromHash(window.location.hash);
      // Only `#p=…` moves between pages (a heading's anchor is scrolled to by the click itself).
      if (next) setPageId(next);
      else if (window.location.hash === "") setPageId(rootId.toLowerCase());
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [rootId]);

  const read = useCallback(async (id: string) => {
    try {
      const page = await api.page(id);
      const katex = /\$/.test(page.body) ? await loadKatex().catch(() => null) : null;
      setShown({ kind: "page", page, katex, at: Date.now() });
    } catch (error) {
      setShown({ kind: "error", message: describeError(error), status: error instanceof ApiError ? error.status : null });
    }
  }, [api]);
  useEffect(() => {
    setShown({ kind: "loading" });
    void read(pageId);
    window.scrollTo?.(0, 0);
  }, [pageId, read]);
  // The files' addresses work for an hour: a page left open is read again when it is looked at after a while.
  const last = useRef(0);
  last.current = shown.kind === "page" ? shown.at : last.current;
  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === "visible" && last.current && Date.now() - last.current > REFRESH_AFTER_MS) void read(pageId);
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [pageId, read]);

  const page = shown.kind === "page" ? shown.page : null;
  useEffect(() => {
    document.title = page ? `${page.title || t("docs.untitled")} – ${info.workspace_name || "Taylis"}` : t("share.page.pageTitle");
  }, [page, info.workspace_name]);
  const markup = useMemo(() => (shown.kind === "page" ? renderPageArticle(bundleOf(shown.page, window.location.origin, shown.katex)) : ""), [shown]);

  // A heading's anchor (the `[[toc]]`) scrolls without changing `#p=…`.
  const onClick = (event: MouseEvent<HTMLDivElement>) => {
    const link = (event.target as Element).closest?.("a[href^='#']");
    const href = link?.getAttribute("href") ?? "";
    if (!href.startsWith("#page-")) return;
    event.preventDefault();
    document.getElementById(href.slice(1))?.scrollIntoView?.({ behavior: "smooth", block: "start" });
  };

  if (shown.kind === "loading") return <div className="flex justify-center py-16 text-muted"><Loader2 size={22} className="animate-spin" aria-label={t("common.loading")} /></div>;
  if (shown.kind === "error") {
    if (shown.status === 404 && pageId !== rootId.toLowerCase()) {
      return (
        <div role="alert" data-share-error="" className="mx-auto max-w-md px-4 py-16 text-center">
          <p className="text-base font-semibold">{t("share.page.missingTitle")}</p>
          <p className="mt-2 text-sm text-muted">{t("share.page.missingText")}</p>
          <a href="#" className="mt-4 inline-block text-sm text-accent underline" onClick={(event) => { event.preventDefault(); history.pushState(null, "", window.location.pathname); setPageId(rootId.toLowerCase()); }}>{t("share.page.backToTop")}</a>
        </div>
      );
    }
    return <Problem gone={shown.status === 410 || shown.status === 404} message={shown.message} onRetry={() => void read(pageId)} />;
  }
  const current = shown.page;
  // The same column as the page's text (`.page`: 48rem, or 72rem full width; 1.5rem margins, 1rem on a phone).
  const column = `${current.full_width ? "max-w-6xl" : "max-w-3xl"} px-4 sm:px-6`;
  return (
    <div data-shared-page={current.id}>
      <style>{DOC_CSS + DOC_THEMED_CSS}</style>
      {current.breadcrumbs.length > 0 && (
        <nav aria-label={t("share.page.path")} className={`mx-auto flex flex-wrap items-center gap-1 pt-4 text-xs text-muted ${column}`} data-shared-crumbs="">
          {current.breadcrumbs.map((crumb) => (
            <span key={crumb.id} className="inline-flex items-center gap-1">
              <a href={`#p=${crumb.id.toLowerCase()}`} className="hover:text-ink hover:underline">{crumb.icon ? `${crumb.icon} ` : ""}{crumb.title || t("docs.untitled")}</a>
              <ChevronRight size={12} aria-hidden />
            </span>
          ))}
        </nav>
      )}
      <div className={`taylis-doc themed${current.full_width ? " wide" : ""}`} onClick={onClick} dangerouslySetInnerHTML={{ __html: markup }} />
      {current.children.length > 0 && (
        <nav aria-label={t("docs.children")} className={`mx-auto pb-8 ${column}`} data-shared-children="">
          <h2 className="mb-1 border-t border-line pt-4 text-xs font-semibold uppercase tracking-wide text-muted">{t("docs.children")}</h2>
          <ul className="space-y-0.5">
            {current.children.map((child) => (
              <li key={child.id}>
                <a href={`#p=${child.id.toLowerCase()}`} className="inline-flex items-center gap-2 rounded-md px-1.5 py-1 text-sm hover:bg-ink/6">
                  {child.icon ? <span aria-hidden>{child.icon}</span> : <FileText size={14} className="text-muted" aria-hidden />}
                  <span>{child.title || t("docs.untitled")}</span>
                </a>
              </li>
            ))}
          </ul>
        </nav>
      )}
      <p className={`mx-auto pb-6 text-xs text-muted ${column}`} data-shared-meta="">
        {[t("share.page.updated", { at: new Intl.DateTimeFormat(intlLocale(), { dateStyle: "medium" }).format(new Date(current.updated_at)) }), current.expires_at ? t("share.until", { at: new Intl.DateTimeFormat(intlLocale(), { dateStyle: "medium", timeStyle: "short" }).format(new Date(current.expires_at)) }) : null]
          .filter(Boolean)
          .join(" · ")}
      </p>
    </div>
  );
}
