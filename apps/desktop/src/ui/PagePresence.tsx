/**
 * M157 (WIKI.md §33): who else is on this Docs page — their pictures in the page's bar (three, then 「+N」), an editor's
 * with a small pencil, and each one's name and 「閲覧中 / 編集中」 in the tooltip. This device says it is on the page
 * (`viewing`, or `editing` while its editor is open) through the engine; the server tells only those who can read the
 * page. Volatile: an entry goes 45 s after its last refresh (re-checked every second). M228 (WIKI.md §34.19): the other
 * editors' carets (`usePageEditors`), drawn by the 見たまま editor — where they are, never live co-editing (§22.10).
 */
import { Pencil } from "lucide-react";
import { useEffect, useId, useMemo, useState, useSyncExternalStore } from "react";

import type { AppController } from "../state/app";
import type { PagePerson, WikiPresenceState } from "../sync/wikiPresence";
import { Avatar } from "./Avatar";
import { t } from "../i18n";

/** This screen shows the page (as `state`) while mounted; null (offline copy, gone) says nothing. */
export function usePagePresence(controller: AppController, pageId: string, state: WikiPresenceState | null): void {
  const holder = useId();
  const engine = controller.engine;
  useEffect(() => {
    // (A screen's stand-in engine may have no socket at all.)
    if (!engine || !state || typeof engine.setPagePresence !== "function") return;
    engine.setPagePresence(pageId, holder, state);
    return () => engine.setPagePresence(pageId, holder, null);
  }, [engine, pageId, holder, state]);
}

/**
 * M228: the others editing this page now, with their carets. The screen draws again only when one of them comes, goes or
 * moves (a signature of the store), and when the soonest entry would expire.
 */
export function usePageEditors(controller: AppController, pageId: string): readonly PagePerson[] {
  const store = controller.store;
  const [now, setNow] = useState(() => Date.now());
  const editorsAt = (at: number) => store.pagePresence(pageId, at).filter((p) => p.state === "editing" && p.userId !== store.me?.id);
  const signature = useSyncExternalStore(
    (listener) => store.subscribe(listener),
    () => editorsAt(now).map((p) => `${p.userId}:${p.caret ? `${p.caret.line}.${p.caret.column}` : "-"}`).join(" "),
  );
  useEffect(() => {
    if (!signature) return;
    const next = store.pagePeople.nextExpiry(pageId, Date.now());
    if (next === null) return;
    const timer = setTimeout(() => setNow(Date.now()), Math.max(0, next - Date.now()) + 50);
    return () => clearTimeout(timer);
  }, [signature, now, store, pageId]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  return useMemo(() => editorsAt(now), [signature]);
}

export function PagePeople({ controller, pageId }: { controller: AppController; pageId: string }) {
  const store = controller.store;
  useSyncExternalStore((listener) => store.subscribe(listener), () => store.version);
  const [now, setNow] = useState(() => Date.now());
  const people = store.pagePresence(pageId, now).filter((p) => p.userId !== store.me?.id);
  useEffect(() => {
    if (people.length === 0) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [people.length]);
  if (people.length === 0) return null;
  const nameOf = (id: string) => store.users.get(id)?.display_name ?? t("common.member");
  const lines = people.map((p) => t(p.state === "editing" ? "docs.presence.editing" : "docs.presence.viewing", { name: nameOf(p.userId) }));
  const shown = people.slice(0, 3);
  return (
    <div className="flex shrink-0 items-center px-1" title={lines.join("\n")} aria-label={`${t("docs.presence.label")}: ${lines.join(t("common.listSeparator"))}`} role="group" data-page-people={people.length}>
      <span className="flex items-center -space-x-1.5">
        {shown.map((p) => (
          <span key={p.userId} className="relative inline-flex" data-page-person={p.userId} data-state={p.state}>
            <Avatar id={p.userId} name={nameOf(p.userId)} size={22} className="rounded-full ring-2 ring-canvas" />
            {p.state === "editing" && (
              <span aria-hidden className="absolute -bottom-0.5 -right-0.5 flex h-3 w-3 items-center justify-center rounded-full bg-accent text-white ring-1 ring-canvas">
                <Pencil size={7} strokeWidth={3} />
              </span>
            )}
          </span>
        ))}
        {people.length > shown.length && (
          <span className="relative inline-flex h-[22px] min-w-[22px] items-center justify-center rounded-full bg-panel-2 px-1 text-[10px] font-semibold ring-2 ring-canvas">
            {t("docs.presence.more", { count: people.length - shown.length })}
          </span>
        )}
      </span>
    </div>
  );
}
