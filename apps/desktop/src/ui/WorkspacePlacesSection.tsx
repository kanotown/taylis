/**
 * M258 (docs/MOBILE_UI.md §35.6): administration → 「設定」 → 「アイコン列の既定」. Where Desktop / Web puts each place for the
 * people who never placed it themselves: in the icon rail, as a sidebar row, or only under 「その他」. Each person's own
 * choice of a place stays theirs; their 「元に戻す」 comes back to this. Only the spots that differ from the app's own default
 * are saved, so a place nobody changed here follows the app when a later version moves it. A server before M258 has no
 * `default_desktop_places` in the settings: the section is not shown.
 */
import { LayoutGrid } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import type { AdminWorkspaceSettingsOut } from "../api/types";
import type { AppController } from "../state/app";
import { pressable } from "./actions";
import { AI_JOBS_PLACE_KEY, appDefaultSpot, DM_PLACE_KEY, type PlaceSpot, RELATED_PLACE_KEY, TIMES_PLACE_KEYS } from "./desktopPlaces";
import { desktopNavKeys, fullNavItems, navLabel, shownNavItems } from "./navItems";
import { PLACE_SPOTS } from "./PlacesRail";
import { Button, cn } from "./primitives";
import { t } from "../i18n";

/** The places an administrator can place, in the rail's order, with their names. */
function placeRows(controller: AppController): Array<{ key: string; label: string }> {
  const store = controller.store;
  const implemented = desktopNavKeys(!!store.attendance, pressable(store.actions).length > 0, !!store.lending);
  const rows = [{ key: DM_PLACE_KEY, label: t("places.dms") }];
  for (const item of shownNavItems(fullNavItems(null), "desktop", implemented)) rows.push({ key: item.key, label: navLabel(item.key) });
  for (const key of TIMES_PLACE_KEYS) rows.push({ key, label: key === "times-feed" ? t("sidebar.timesFeed") : t("places.myTimes") });
  if (store.aiStatus?.available) {
    rows.push({ key: RELATED_PLACE_KEY, label: t("nav.related") });
    rows.push({ key: AI_JOBS_PLACE_KEY, label: t("nav.aiJobs") });
  }
  return rows;
}

function spotsOf(settings: AdminWorkspaceSettingsOut): Record<string, PlaceSpot> {
  return Object.fromEntries((settings.default_desktop_places?.items ?? []).map((item) => [item.key, item.place]));
}

export function WorkspacePlacesSection({ controller, settings, onSaved }: {
  controller: AppController;
  settings: AdminWorkspaceSettingsOut;
  onSaved: (settings: AdminWorkspaceSettingsOut) => void;
}) {
  const [draft, setDraft] = useState<Record<string, PlaceSpot>>(() => spotsOf(settings));
  const [busy, setBusy] = useState(false);
  const stored = settings.default_desktop_places;
  // The draft starts again only when the saved spots change (saved here, put back, another administrator's save), not
  // whenever the settings object does: a choice not saved yet stays (2026-12-20: CI caught the first one lost).
  const storedKey = JSON.stringify(stored ?? null);
  const seen = useRef(storedKey);
  useEffect(() => {
    if (seen.current === storedKey) return;
    seen.current = storedKey;
    setDraft(spotsOf(settings));
  }, [storedKey, settings]);

  if (stored === undefined) return null; // a server before M258
  const rows = placeRows(controller);
  const spot = (key: string) => draft[key] ?? appDefaultSpot(key);
  const pick = (key: string, value: PlaceSpot) =>
    setDraft((current) => {
      const next = { ...current };
      if (value === appDefaultSpot(key)) delete next[key];
      else next[key] = value;
      return next;
    });
  const before = spotsOf(settings);
  // Keys this app does not show (a newer client's, AI off here) are kept as they were.
  const kept = Object.entries(before).filter(([key]) => !rows.some((row) => row.key === key));
  const changed = JSON.stringify(Object.entries(draft).sort()) !== JSON.stringify(Object.entries(before).sort());

  const save = async (items: Array<{ key: string; place: PlaceSpot }>) => {
    const api = controller.api;
    if (!api) return;
    setBusy(true);
    try {
      onSaved(await api.adminUpdateWorkspaceSettings({ default_desktop_places: { items } }));
    } catch (error) {
      controller.setError(error);
    } finally {
      setBusy(false);
    }
  };
  // 2026-12-20 (§35.7) 「全員の配置を既定に戻す」: how many placed something themselves, confirmed, then everyone's go.
  const resetEveryone = async () => {
    const api = controller.api;
    if (!api) return;
    setBusy(true);
    try {
      const { count } = await api.adminResetDesktopPlaces(true);
      if (count === 0) {
        controller.setNotice(t("workspace.placesResetNone"));
        return;
      }
      if (!window.confirm(t("workspace.placesResetConfirm", { count }))) return;
      const done = await api.adminResetDesktopPlaces(false);
      controller.setNotice(t("workspace.placesResetDone", { count: done.count }));
    } catch (error) {
      controller.setError(error);
    } finally {
      setBusy(false);
    }
  };
  const items = [
    ...rows.flatMap((row) => {
      const place = draft[row.key];
      return place ? [{ key: row.key, place }] : [];
    }),
    ...kept.map(([key, place]) => ({ key, place })),
  ];

  return (
    <section aria-label={t("workspace.places")} className="space-y-2 rounded-xl border border-line px-3 py-2" data-workspace-places-section="">
      <div className="flex items-center gap-2">
        <LayoutGrid size={18} className="shrink-0 text-muted" />
        <h3 className="min-w-0 flex-1 text-sm">{t("workspace.places")}</h3>
      </div>
      <p className="text-xs text-muted">{t("workspace.placesNote")}</p>
      <ul className="divide-y divide-line rounded-lg border border-line">
        {rows.map((row) => (
          <li key={row.key} data-default-place={row.key} className="flex min-h-[36px] items-center gap-2 px-2 py-1 text-sm">
            <span className={cn("min-w-0 flex-1 truncate", spot(row.key) === "hidden" && "text-muted")}>{row.label}</span>
            <select
              aria-label={t("places.where", { item: row.label })}
              value={spot(row.key)}
              disabled={busy}
              onChange={(e) => pick(row.key, e.target.value as PlaceSpot)}
              className="h-7 shrink-0 rounded-md border border-line bg-canvas px-1.5 text-xs"
            >
              {PLACE_SPOTS.map(([value, name]) => (
                <option key={value} value={value}>
                  {t(name)}
                </option>
              ))}
            </select>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap justify-end gap-2">
        <Button size="sm" variant="secondary" className="mr-auto" disabled={busy || changed} title={changed ? t("workspace.placesResetSaveFirst") : undefined} onClick={() => void resetEveryone()}>
          {t("workspace.placesReset")}
        </Button>
        <Button size="sm" variant="secondary" disabled={busy || (!stored && !changed)} onClick={() => void save([])}>
          {t("workspace.placesAppDefault")}
        </Button>
        <Button size="sm" disabled={busy || !changed} onClick={() => void save(items)}>
          {t("common.save")}
        </Button>
      </div>
    </section>
  );
}
