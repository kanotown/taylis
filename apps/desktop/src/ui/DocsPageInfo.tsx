/**
 * M224 (WIKI.md §34.3-6, §7.2): ⋯ 「ページの情報」 — the page's numbers and its record, for anyone who can read it.
 *
 * - The character and word counts are of the text as it shows (docsInfo.ts `readingText`), counted here.
 * - The rest is GET /wiki/pages/{id}/info: created and last updated (who and when), versions, the pages I can read that
 *   link here, child pages, the authors of its versions, and how many people opened it in the last 30 days and how
 *   often. Counts only: who read it is never shown (the server does not say).
 * - 「ページの記録」 is GET /wiki/pages/{id}/activity, the newest first, 50 at a time: edits (a run of one person's
 *   versions is one entry), title, icon, place, trash, lock, a database's properties and views, and (for people with
 *   full access) the sharing. A former parent I cannot read shows as 「…」.
 */
import { ArrowRight, History } from "lucide-react";
import { type ReactNode, useEffect, useMemo, useState } from "react";

import type { PageActivityItem, PageCrumb, PageInfoOut } from "../api/types";
import type { AppController } from "../state/app";
import { Avatar } from "./Avatar";
import { pageTitle, wikiCall } from "./docsActions";
import { readingText, textCounts } from "./docsInfo";
import { group3, sinceLabel } from "./format";
import { PageIcon } from "./PageIcon";
import { Button, Modal } from "./primitives";
import { t } from "../i18n";

type NameOf = (userId: string | null | undefined) => string;

/** Where a page was or went: 「最上位」, 「…」 (a page I cannot read now) or its title. */
function placeName(crumb: PageCrumb | null | undefined): string {
  if (!crumb) return t("docs.activity.topLevel");
  if (!crumb.readable) return "…";
  return pageTitle(crumb as { title: string }, t("docs.untitled"));
}

/** One entry of 「ページの記録」 as a sentence (the icons of an icon change are drawn beside it). */
export function activityText(item: PageActivityItem, nameOf: NameOf): string {
  const who = nameOf(item.actor_id);
  switch (item.kind) {
    case "created":
      return t("docs.activity.created", { who });
    case "edited":
      return item.count > 1 ? t("docs.activity.editedMany", { who, count: item.count }) : t("docs.activity.edited", { who });
    case "imported":
      return t("docs.activity.imported", { who });
    case "version_restored":
      return t("docs.activity.versionRestored", { who });
    case "revision_erased":
      return t("docs.activity.revisionErased", { who });
    case "renamed":
      return t("docs.activity.renamed", { who, before: item.title_before || t("docs.untitled"), after: item.title_after || t("docs.untitled") });
    case "icon_changed":
      return t("docs.activity.iconChanged", { who });
    case "moved":
      return t("docs.activity.moved", { who, from: placeName(item.from_parent), to: placeName(item.to_parent) });
    case "trashed":
      return item.count > 1 ? t("docs.activity.trashedMany", { who, count: item.count }) : t("docs.activity.trashed", { who });
    case "restored":
      return t("docs.activity.restored", { who });
    case "locked":
      return t("docs.activity.locked", { who });
    case "unlocked":
      return t("docs.activity.unlocked", { who });
    case "access_changed":
      return t("docs.activity.accessChanged", { who });
    case "schema_changed":
      return t("docs.activity.schemaChanged", { who });
    case "view_changed":
      return t("docs.activity.viewChanged", { who });
    default:
      return who;
  }
}

export function PageInfoDialog({ controller, pageId, title, body, onClose }: {
  controller: AppController;
  pageId: string;
  title: string;
  /** The body on screen (being edited too): what the counts are of. */
  body: string;
  onClose: () => void;
}) {
  const users = controller.store.users;
  const nameOf: NameOf = (id) => (id ? users.get(id)?.display_name ?? t("common.member") : t("common.member"));
  const counts = useMemo(() => textCounts(readingText(body, (id) => users.get(id)?.display_name ?? null)), [body, users]);
  const [info, setInfo] = useState<PageInfoOut | null | "failed">(null);
  const [items, setItems] = useState<PageActivityItem[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  useEffect(() => {
    let live = true;
    void wikiCall(controller, (api) => api.wikiPageInfo(pageId)).then((out) => { if (live) setInfo(out ?? "failed"); });
    void wikiCall(controller, (api) => api.wikiPageActivity(pageId)).then((page) => {
      if (!live) return;
      setItems(page?.items ?? []);
      setCursor(page?.next_cursor ?? null);
    });
    return () => {
      live = false;
    };
  }, [controller, pageId]);
  const more = async () => {
    if (!cursor) return;
    setLoadingMore(true);
    const page = await wikiCall(controller, (api) => api.wikiPageActivity(pageId, cursor));
    setLoadingMore(false);
    if (!page) return;
    setItems((current) => [...(current ?? []), ...page.items]);
    setCursor(page.next_cursor);
  };
  const loaded = info && info !== "failed" ? info : null;
  return (
    <Modal title={t("docs.info.title")} description={t("docs.info.description", { title })} onClose={onClose} growsDown className="max-w-lg">
      <div className="mt-4 max-h-[65dvh] space-y-5 overflow-y-auto pr-1" data-page-info={pageId}>
        <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          <Stat label={t("docs.info.chars")} value={group3(counts.chars)} name="chars" />
          <Stat label={t("docs.info.words")} value={group3(counts.words)} name="words" />
          <Stat label={t("docs.info.versions")} value={loaded ? group3(loaded.versions) : "—"} name="versions" />
          <Stat label={t("docs.info.backlinks")} value={loaded ? group3(loaded.backlinks) : "—"} name="backlinks" />
          <Stat label={t("docs.info.children")} value={loaded ? group3(loaded.children) : "—"} name="children" />
          <Stat label={t("docs.info.views", { days: loaded?.views.days ?? 30 })} value={loaded ? t("docs.info.viewsValue", { viewers: group3(loaded.views.viewers), views: group3(loaded.views.views) }) : "—"} name="views" />
        </dl>
        <p className="-mt-3 text-[11px] text-muted">{t("docs.info.countsNote")} · {t("docs.info.viewsNote")}</p>
        {info === "failed" && <p className="text-sm text-muted">{t("docs.info.loadFailed")}</p>}
        {loaded && (
          <dl className="space-y-1.5 text-sm">
            <Line label={t("docs.info.created")}>{t("docs.info.byWhen", { who: nameOf(loaded.created_by), when: sinceLabel(loaded.created_at) })}</Line>
            <Line label={t("docs.info.updated")}>{t("docs.info.byWhen", { who: nameOf(loaded.updated_by), when: sinceLabel(loaded.updated_at) })}</Line>
          </dl>
        )}
        {loaded && loaded.editors.length > 0 && (
          <section aria-label={t("docs.info.editors")}>
            <h3 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted">{t("docs.info.editors")}</h3>
            <ul className="space-y-1" data-page-editors="">
              {loaded.editors.map((editor) => (
                <li key={editor.user_id} className="flex items-center gap-2 text-sm">
                  <Avatar id={editor.user_id} name={nameOf(editor.user_id)} size={22} className="rounded-md text-[10px]" />
                  <span className="min-w-0 flex-1 truncate">{nameOf(editor.user_id)}</span>
                  <span className="shrink-0 text-xs text-muted">{t("docs.info.editorVersions", { count: editor.versions, when: sinceLabel(editor.last_edited_at) })}</span>
                </li>
              ))}
            </ul>
          </section>
        )}
        <section aria-label={t("docs.info.activity")}>
          <h3 className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted"><History size={12} /> {t("docs.info.activity")}</h3>
          {items === null ? (
            <p className="py-2 text-sm text-muted">{t("common.loading")}</p>
          ) : (
            <ol className="space-y-1.5" data-page-activity="">
              {items.map((item, index) => (
                <li key={`${item.kind}:${item.at}:${index}`} className="flex items-start gap-2 text-sm" data-activity-kind={item.kind}>
                  <span aria-hidden className="mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full bg-muted/60" />
                  <span className="min-w-0 flex-1">
                    <span className="break-words">{activityText(item, nameOf)}</span>
                    {item.kind === "icon_changed" && (
                      <span className="ml-1.5 inline-flex items-center gap-1 align-middle">
                        <PageIcon controller={controller} icon={item.icon_before} size={13} />
                        <ArrowRight size={11} className="text-muted" />
                        <PageIcon controller={controller} icon={item.icon_after} size={13} />
                      </span>
                    )}
                  </span>
                  <time dateTime={item.at} className="shrink-0 text-xs text-muted">{sinceLabel(item.at)}</time>
                </li>
              ))}
            </ol>
          )}
          {cursor && (
            <Button size="sm" variant="secondary" className="mt-2" disabled={loadingMore} onClick={() => void more()} data-activity-more="">
              {t("docs.info.more")}
            </Button>
          )}
        </section>
      </div>
    </Modal>
  );
}

function Stat({ label, value, name }: { label: string; value: string; name: string }) {
  return (
    <div className="rounded-lg border border-line px-3 py-2" data-info-stat={name}>
      <dt className="truncate text-[11px] text-muted">{label}</dt>
      <dd className="truncate text-base font-semibold tabular-nums text-ink">{value}</dd>
    </div>
  );
}

function Line({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex gap-3">
      <dt className="w-20 shrink-0 text-muted">{label}</dt>
      <dd className="min-w-0 flex-1 truncate">{children}</dd>
    </div>
  );
}
