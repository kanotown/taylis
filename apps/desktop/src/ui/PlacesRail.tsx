/**
 * The places rail (2026-10-12, docs/MOBILE_UI.md §18): the sidebar's menu items (スレッド, 通知, ファイル,
 * キャンバス, ドキュメント, カレンダー…) as a narrow column of icons left of the conversation list, so the list starts with the
 * channels (Slack). Each icon names itself in a tooltip on hover and keyboard focus, carries its unread badge and is
 * highlighted while its page is open. Each place stands where I put it (UserMe.desktop_places, §18.2): in the rail (as
 * many as fit its height, in my order), as a sidebar row, or only under 「その他」. The customise menu 「項目の配置」 moves
 * them and hides the rail; the order (nav_items', shared with the phones) is set by dragging an icon onto another
 * (2026-10-13) or in 設定 → 表示 → 「サイドバーの項目」. One tab stop; ↑ / ↓ / Home / End move between the icons. An icon's
 * right-click menu (2026-10-24, also Shift+F10) moves it to the sidebar or hides it, and up or down.
 *
 * 2026-12-19 (MOBILE_UI.md §35): each icon carries its name under it (at most two lines, never three), the rail 76 px
 * wide; 「ホーム」 tops the rail while 「DM」 stands in it, the two switching what the sidebar lists.
 */
import { Ellipsis, EyeOff, PanelLeftOpen, SlidersHorizontal } from "lucide-react";
import { ContextMenu, Tooltip } from "radix-ui";
import { type DragEvent, forwardRef, type HTMLAttributes, type KeyboardEvent, type ReactNode, type Ref, useLayoutEffect, useRef, useState } from "react";

import { clickOrNewTab, MENU, MENU_ITEM, middleClickProps } from "./DesktopTabBar";
import type { PlaceSpot } from "./desktopPlaces";
import { PLACE_LINK_KEYS } from "./permalink";
import { openContextMenuByKey } from "./SidebarMenus";
import { cn, Menu, MenuContent, MenuItem, MenuLabel, MenuRadioGroup, MenuRadioItem, MenuSeparator, MenuSub, MenuSubContent, MenuSubTrigger, MenuTrigger, modKey } from "./primitives";
import { type MessageKey, t } from "../i18n";

/**
 * The rail's width (px); MainScreen adds it to the sidebar's column. 52 until 2026-12-19 (icons without names), 76 until
 * 2026-12-20 (the user: 「あまり幅はとりたくない」; a long katakana name now takes two lines at a set point, RAIL_BREAKS).
 */
export const PLACES_RAIL_WIDTH = 64;
/** A place's button: the rail less 3 px each side (the focus ring stays inside the rail). */
const ITEM_WIDTH = PLACES_RAIL_WIDTH - 6;
/** A place's name: 2 px past the button on each side (its six letters at 10 px, 60 px, still fit one line). */
const LABEL_WIDTH = PLACES_RAIL_WIDTH - 2;
/** One line of a place's name (px, leading-[12px]). */
export const RAIL_LINE = 12;
/**
 * A place without its name, with the gap under it (px): pt-0.5, the 28 px box, gap-0.5, pb-1 and the rail's gap-0.5.
 * 2026-12-20: a place is as tall as its name (one line or two), so the name and the next icon are always 8 px apart (Slack);
 * until then every place was 56 px and a one-line name left 12 px more under it than a two-line one.
 */
export const RAIL_ITEM_BASE = 38;
/** The customise button's height plus its gap (px): h-10 (a small icon and one line). */
export const RAIL_CUSTOMIZE_PITCH = 42;
/** The rail's padding, top and bottom together (py-2). */
export const RAIL_PADDING = 16;

export interface PlaceBadge {
  /** What the badge shows ("99+" past 99). */
  text: string;
  /** Red: a mention, a fired reminder, a to-do due; neutral: unread without a mention, drafts, open reminders. */
  tone: "danger" | "neutral";
}

export interface Place {
  key: string;
  label: string;
  icon: ReactNode;
  onSelect: () => void;
  active: boolean;
  /** The tooltip's second line (what the page holds). */
  hint?: string;
  /** The accessible name when it says more than the label (通知（未読 3）). */
  ariaLabel?: string;
  badge?: PlaceBadge | null;
  /** A quiet number for the tooltip and the menu (saved, who is in the room). */
  count?: number;
  /** Something unread here: the icon is drawn stronger. */
  emphasis?: boolean;
  /**
   * 2026-12-19 (§35): 「ホーム」 / 「DM」, whose list the sidebar shows now: highlighted more quietly than an open page
   * (`active` while no page is open).
   */
  shown?: boolean;
  /** No 「新しいタブで開く」 (「ホーム」 / 「DM」 switch the sidebar, they open no page). */
  noNewTab?: boolean;
}

/** The three places a place can stand, in the menus' order. */
export const PLACE_SPOTS: ReadonlyArray<readonly [PlaceSpot, MessageKey]> = [
  ["rail", "places.spot.rail"],
  ["sidebar", "places.spot.sidebar"],
  ["hidden", "places.spot.hidden"],
];

export function spotLabel(spot: PlaceSpot): string {
  return t(PLACE_SPOTS.find(([value]) => value === spot)![1]);
}

/**
 * What the rail's fixed buttons take (px, each with its gap): 「その他」, the customise button (with the setting), and
 * at the top 「チャンネル一覧を表示」 with its line (Docs) and 「ホーム」 (with 「DM」 in the rail).
 */
export function railReserved({ customize = true, showChannels = false, home = false }: { customize?: boolean; showChannels?: boolean; home?: boolean } = {}): number {
  // Their names are one line in every language (その他 / ホーム / チャンネル).
  const one = railPitch(1);
  return one + (customize ? RAIL_CUSTOMIZE_PITCH : 0) + (showChannels ? one + 3 : 0) + (home ? one : 0);
}

/** What a place takes in the rail (px, with its gap) with a name of `lines` lines (one or two). */
export function railPitch(lines: number): number {
  return RAIL_ITEM_BASE + Math.min(2, Math.max(1, lines)) * RAIL_LINE;
}

/**
 * How many of the rail's places (each taking its `pitches` px, railPitch, in order) fit a rail `height` px tall, with the
 * fixed buttons (`reserved` px, railReserved) around them. 0 or less (not laid out yet, a test's DOM) counts as tall enough
 * for all.
 */
export function railFit(pitches: readonly number[], height: number, reserved = railReserved()): number {
  if (!(height > 0)) return pitches.length;
  let room = height - RAIL_PADDING - reserved;
  let fit = 0;
  for (const pitch of pitches) {
    if (pitch > room) break;
    room -= pitch;
    fit += 1;
  }
  return fit;
}

/**
 * The places standing in the rail (put there, the first `fit`, in my order) and the ones under 「その他」 (the hidden ones
 * and the rail's that do not fit, in order). Sidebar rows are in neither: they are in view already.
 */
export function railLayout(places: readonly Place[], spotOf: (key: string) => PlaceSpot, fit: number): { rail: Place[]; more: Place[] } {
  const rail = places.filter((place) => spotOf(place.key) === "rail").slice(0, Math.max(0, fit));
  const inRail = new Set(rail.map((place) => place.key));
  return { rail, more: places.filter((place) => !inRail.has(place.key) && spotOf(place.key) !== "sidebar") };
}

/** The strongest badge among `places` (「その他」 shows a dot for what it hides): danger beats neutral. */
export function strongestBadge(places: readonly Place[]): PlaceBadge["tone"] | null {
  if (places.some((place) => place.badge?.tone === "danger")) return "danger";
  return places.some((place) => place.badge) ? "neutral" : null;
}

/**
 * One place: the icon in its box (which takes the highlight and the badge) and the name under it, at most two lines
 * (`line-clamp-2`: a longer name ends in …, never a third line). The button is the hit area and the focus ring; it is as
 * tall as its name (RAIL_ITEM_BASE).
 */
const ITEM = "group relative flex shrink-0 flex-col items-center gap-0.5 rounded-lg pb-1 pt-0.5 text-sidebar-fg outline-none focus-visible:ring-2 focus-visible:ring-accent/70";
const BOX = "relative flex h-7 w-10 shrink-0 items-center justify-center rounded-lg transition-colors [&>svg]:h-[18px] [&>svg]:w-[18px]";
// Lines break at spaces first (not inside the katakana of 「Times フィード」), then at a long word's set point (RAIL_BREAKS);
// a word longer than the line otherwise breaks where it must.
const LABEL = "-mx-0.5 line-clamp-2 text-center text-[10px] font-medium leading-[12px] [overflow-wrap:anywhere] [word-break:keep-all]";
const ITEM_STYLE = { width: ITEM_WIDTH } as const;
const LABEL_STYLE = { width: LABEL_WIDTH } as const;

/**
 * 2026-12-20: where a long katakana name may go to its second line when it does not fit (the user: 「アクティ／ビティ」).
 * Without a point it broke where the line ended (「アクティビテ／ィ」, a small 「ィ」 alone). A name that fits stays one line.
 */
const RAIL_BREAKS: ReadonlyArray<readonly [string, string]> = [
  ["ドキュメント", "ドキュ|メント"],
  ["リマインダー", "リマイン|ダー"],
  ["カレンダー", "カレン|ダー"],
  ["キャンバス", "キャン|バス"],
  ["チャンネル", "チャン|ネル"],
];
const RAIL_BREAK_PATTERN = new RegExp(RAIL_BREAKS.map(([word]) => word).join("|"), "g");

/** A rail name with its words' break points (<wbr>), as RailFace and the off-screen measure draw it. */
export function railLabel(label: string): ReactNode {
  if (!RAIL_BREAK_PATTERN.test(label)) return label;
  RAIL_BREAK_PATTERN.lastIndex = 0;
  const hinted = label.replace(RAIL_BREAK_PATTERN, (word) => RAIL_BREAKS.find(([from]) => from === word)![1]);
  return hinted.split("|").flatMap((part, i) => (i === 0 ? [part] : [<wbr key={i} />, part]));
}
const IDLE = "group-hover:bg-sidebar-hover group-hover:text-sidebar-strong";
const ACTIVE = "bg-sidebar-active text-sidebar-active-fg";
/** 「ホーム」 / 「DM」 while a page is open: their list is in the sidebar, the page has the fill (a thin outline here). */
const SHOWN = "text-sidebar-strong ring-1 ring-inset ring-sidebar-strong/35";

/** The icon box and the name of a rail button. */
function RailFace({ icon, label, active, shown, emphasis, badge, dot }: { icon: ReactNode; label: string; active?: boolean; shown?: boolean; emphasis?: boolean; badge?: ReactNode; dot?: ReactNode }) {
  return (
    <>
      <span data-rail-box="" className={cn(BOX, active ? ACTIVE : shown ? SHOWN : IDLE, emphasis && !active && "text-sidebar-strong")}>
        {icon}
        {badge}
        {dot}
      </span>
      <span data-rail-label="" style={LABEL_STYLE} className={cn(LABEL, active || shown || emphasis ? "text-sidebar-strong" : "group-hover:text-sidebar-strong", active && "font-semibold")}>{railLabel(label)}</span>
    </>
  );
}

export function PlacesRail({ places, spotOf, onPlace, onPlaceFromMenu, onHideRail, onArrange, onNewTab, onMove, movable, onShowChannels, onCopyLink, home }: {
  /** Every place I can open here, in my order. */
  places: readonly Place[];
  /** 2026-12-19 (§35): 「ホーム」 at the top (while 「DM」 stands in the rail): back to the channels in the sidebar. */
  home?: Place;
  /** Where each place stands (rail / sidebar / hidden). */
  spotOf: (key: string) => PlaceSpot;
  /** Moves a place (undefined: a server without the setting; no customise menu then). */
  onPlace?: (key: string, spot: PlaceSpot) => void;
  /** 2026-10-24: an icon's right-click 「サイドバーに移動」 / 「表示しない」 (the sidebar adds an undo toast); default `onPlace`. */
  onPlaceFromMenu?: (key: string, spot: PlaceSpot) => void;
  /** 「アイコン列を隠す」: the rail's places become sidebar rows. */
  onHideRail?: () => void;
  /** 「並べ替え…」: the settings' list. */
  onArrange?: () => void;
  /** MOBILE_UI.md §19: a place in a new tab (its menu, a middle click, ⌘-click; true: in front). */
  onNewTab?: (key: string, foreground: boolean) => void;
  /** 2026-10-13: an icon dragged onto another lands before or after it (undefined: no dragging). */
  onMove?: PlaceMove;
  /** Which places drag (default: all, when `onMove` is given). */
  movable?: (key: string) => boolean;
  /** M239 (MOBILE_UI.md §34.2, §37): the channel list folded to the rail (Docs, or any screen): 「チャンネル一覧を表示」 tops it. */
  onShowChannels?: () => void;
  /** 2026-12-21 (MOBILE_UI.md §37): an icon's 「リンクをコピー」 (only for places a link can name). */
  onCopyLink?: (key: string, name: string) => void;
}) {
  const root = useRef<HTMLElement>(null);
  const [height, setHeight] = useState(0);
  useLayoutEffect(() => {
    const element = root.current;
    if (!element) return;
    const measure = () => setHeight(element.clientHeight);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const reserved = railReserved({ customize: !!onPlace, showChannels: !!onShowChannels, home: !!home });
  // How many lines each rail place's name takes, measured off screen (in the open place's bolder weight); one not measured
  // yet counts as two.
  const railPlaces = places.filter((place) => spotOf(place.key) === "rail");
  const measurer = useRef<HTMLDivElement>(null);
  const [lines, setLines] = useState<ReadonlyMap<string, number>>(() => new Map());
  const labels = railPlaces.map((place) => `${place.key}\u0000${place.label}`).join("\u0001");
  useLayoutEffect(() => {
    const box = measurer.current;
    if (!box) return;
    let live = true;
    const measure = () => {
      if (!live) return;
      const next = new Map<string, number>();
      for (const span of box.querySelectorAll<HTMLElement>("[data-rail-measure]")) next.set(span.dataset.railMeasure!, span.offsetHeight > RAIL_LINE ? 2 : 1);
      setLines((current) => (current.size === next.size && [...next].every(([key, count]) => current.get(key) === count) ? current : next));
    };
    measure();
    // A web font arriving later can change the widths.
    void document.fonts?.ready.then(measure);
    return () => {
      live = false;
    };
  }, [labels]);
  const pitches = railPlaces.map((place) => railPitch(lines.get(place.key) ?? 2));
  const { rail, more } = railLayout(places, spotOf, railFit(pitches, height, reserved));
  const moreActive = more.some((place) => place.active);
  const moreBadge = strongestBadge(more);
  // One tab stop: the open place's icon, else the first one.
  const tabStop = [home, ...rail].find((place) => place?.active)?.key ?? home?.key ?? rail[0]?.key ?? "more";
  const canMove = (key: string) => !!onMove && (!movable || movable(key));
  // 上へ / 下へ in an icon's menu: among the rail's places that move (those past its height too, as dragging would).
  const railOrder = places.filter((place) => spotOf(place.key) === "rail" && canMove(place.key)).map((place) => place.key);
  const placeFromMenu = onPlaceFromMenu ?? onPlace;

  // In the capture phase: on 「その他」 and the customise button ↓ would otherwise open their menu (Radix's trigger), and
  // a prevented key is left alone by it. Only the rail's own icons: the menus are portalled out of the rail's DOM (React
  // still bubbles their keys through here).
  const onKeyDownCapture = (event: KeyboardEvent<HTMLElement>) => {
    const keys = ["ArrowDown", "ArrowUp", "Home", "End"];
    if (!keys.includes(event.key) || event.altKey || event.metaKey || event.ctrlKey) return;
    const items = [...(root.current?.querySelectorAll<HTMLElement>("[data-rail-item]") ?? [])];
    const from = items.indexOf(event.target as HTMLElement);
    if (from < 0) return;
    event.preventDefault();
    event.stopPropagation();
    const to = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1 : (from + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    items[to]?.focus();
  };

  return (
    <nav
      ref={root}
      aria-label={t("rail.places")}
      aria-orientation="vertical"
      data-places-rail=""
      onKeyDownCapture={onKeyDownCapture}
      className="relative flex h-full min-h-0 shrink-0 flex-col items-center gap-0.5 overflow-hidden border-r border-sidebar-line py-2"
      style={{ width: PLACES_RAIL_WIDTH }}
    >
      <div ref={measurer} aria-hidden="true" className="pointer-events-none invisible absolute left-0 top-0">
        {railPlaces.map((place) => (
          <span key={place.key} data-rail-measure={place.key} style={LABEL_STYLE} className={cn(LABEL, "mx-0 font-semibold")}>
            {railLabel(place.label)}
          </span>
        ))}
      </div>
      <Tooltip.Provider delayDuration={250} disableHoverableContent>
        {onShowChannels && (
          <>
            <RailTip label={t("docs.layout.showChannels", { key: `${modKey()}+Shift+\\` })}>
              <button type="button" data-rail-item="" data-show-channels="" tabIndex={-1} aria-label={t("docs.layout.showChannels", { key: `${modKey()}+Shift+\\` })} className={ITEM} style={ITEM_STYLE} onClick={onShowChannels}>
                <RailFace icon={<PanelLeftOpen strokeWidth={1.9} />} label={t("rail.channels")} />
              </button>
            </RailTip>
            <div aria-hidden="true" className="h-px w-8 shrink-0 bg-sidebar-line" />
          </>
        )}
        {home && <RailPlace place={home} home tabStop={home.key === tabStop} menu={{}} />}
        {rail.map((place) => (
          <RailPlace
            key={place.key}
            place={place}
            tabStop={place.key === tabStop}
            onNewTab={onNewTab}
            onMove={canMove(place.key) ? onMove : undefined}
            menu={{
              onCopyLink: onCopyLink && PLACE_LINK_KEYS.includes(place.key) ? () => onCopyLink(place.key, place.label) : undefined,
              onSpot: placeFromMenu && ((spot) => placeFromMenu(place.key, spot)),
              ...(onMove && canMove(place.key) ? neighbourMoves(railOrder, place.key, onMove) : {}),
              onArrange,
            }}
          />
        ))}
        <div className="min-h-0 flex-1" />
        <Menu>
          <RailTip label={t("rail.more")}>
            <MenuTrigger asChild>
              <button
                type="button"
                data-rail-item=""
                data-rail-more=""
                tabIndex={tabStop === "more" ? 0 : -1}
                aria-label={t("rail.more")}
                className={ITEM}
                style={ITEM_STYLE}
              >
                <RailFace
                  icon={<Ellipsis />}
                  label={t("rail.more")}
                  active={moreActive}
                  dot={moreBadge && <span data-more-badge={moreBadge} className={cn("absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full ring-2 ring-sidebar", moreBadge === "danger" ? "bg-rose-500" : "bg-sidebar-strong")} />}
                />
              </button>
            </MenuTrigger>
          </RailTip>
          <MenuContent side="right" align="end" className="max-h-[80vh] overflow-y-auto">
            <MenuLabel>{t("rail.more")}</MenuLabel>
            {more.length === 0 && <p className="px-2.5 py-1.5 text-sm text-muted">{t("rail.moreEmpty")}</p>}
            <PlaceMenuItems places={more} />
            {onArrange && (
              <>
                <MenuSeparator />
                <MenuItem onSelect={onArrange}>{t("rail.arrange")}</MenuItem>
              </>
            )}
          </MenuContent>
        </Menu>
        {onPlace && (
          <Menu>
            <RailTip label={t("rail.customize")}>
              <MenuTrigger asChild>
                <button
                  type="button"
                  data-rail-item=""
                  data-rail-customize=""
                  tabIndex={-1}
                  aria-label={t("rail.customize")}
                  style={ITEM_STYLE}
                  className="group flex h-10 shrink-0 flex-col items-center justify-center gap-0.5 rounded-lg text-sidebar-fg opacity-75 outline-none transition-opacity hover:opacity-100 focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-accent/70"
                >
                  <span className="flex h-5 w-8 items-center justify-center rounded-md group-hover:bg-sidebar-hover group-hover:text-sidebar-strong">
                    <SlidersHorizontal size={14} />
                  </span>
                  <span data-rail-label="" className="line-clamp-1 w-full px-0.5 text-center text-[10px] leading-[12px] group-hover:text-sidebar-strong">{t("rail.customize")}</span>
                </button>
              </MenuTrigger>
            </RailTip>
            <MenuContent side="right" align="end" className="max-h-[80vh] w-72 overflow-y-auto">
              <MenuLabel>{t("rail.customize")}</MenuLabel>
              {places.map((place) => <PlaceSpotSubmenu key={place.key} place={place} spot={spotOf(place.key)} onPlace={onPlace} />)}
              <p className="px-2.5 pb-1 pt-1.5 text-xs leading-snug text-muted">{t("rail.pinnedNote")}</p>
              <MenuSeparator />
              {onHideRail && (
                <MenuItem data-hide-rail="" onSelect={onHideRail}>
                  <EyeOff size={14} className="text-muted" />
                  {t("places.hideRail")}
                </MenuItem>
              )}
              {onArrange && <MenuItem onSelect={onArrange}>{t("rail.arrange")}</MenuItem>}
            </MenuContent>
          </Menu>
        )}
      </Tooltip.Provider>
    </nav>
  );
}

/** One icon of the rail: its tooltip, 「新しいタブで開く」 and, with `onMove`, dragging onto another icon (2026-10-13). */
function RailPlace({ place, home = false, tabStop, onNewTab, onMove, menu }: { place: Place; home?: boolean; tabStop: boolean; onNewTab?: (key: string, foreground: boolean) => void; onMove?: PlaceMove; menu: Omit<PlaceMenuActions, "onNewTab"> }) {
  const newTab = onNewTab && !place.noNewTab ? (foreground: boolean) => onNewTab(place.key, foreground) : undefined;
  const drag = usePlaceDrag("rail", place.key, onMove);
  return (
    // The menu outside the tooltip: the tooltip's trigger passes its hover / focus handlers to its child, and a menu
    // root between them (no element of its own) dropped them, so the names stopped showing (2026-10-12).
    <PlaceContextMenu scope="rail" label={place.label} actions={{ ...menu, onNewTab: newTab && (() => newTab(true)) }}>
      <RailTip label={place.label} hint={place.hint} count={place.count}>
        <button
          type="button"
          data-rail-item=""
          // 「ホーム」 is no place of nav_items / desktop_places (it has no spot of its own).
          data-nav-item={home ? undefined : place.key}
          data-rail-home={home ? "" : undefined}
          tabIndex={tabStop ? 0 : -1}
          aria-label={place.ariaLabel ?? place.label}
          aria-current={place.active ? "page" : place.shown ? "true" : undefined}
          {...middleClickProps(newTab)}
          {...drag.props}
          onClick={(event) => { if (!clickOrNewTab(event, newTab)) place.onSelect(); }}
          className={cn(ITEM, drag.dragging && "opacity-50")}
          style={ITEM_STYLE}
        >
          <RailFace icon={place.icon} label={place.label} active={place.active} shown={place.shown} emphasis={place.emphasis} badge={place.badge && <RailBadge badge={place.badge} />} />
          {/* The drop line, in the gap above or below the place. */}
          {drag.edge && <span aria-hidden className={cn("pointer-events-none absolute inset-x-2 h-0.5 rounded-full bg-accent-solid", drag.edge === "before" ? "-top-[2px]" : "-bottom-[2px]")} />}
        </button>
      </RailTip>
    </PlaceContextMenu>
  );
}

/** What a place's right-click menu offers (each left out when undefined; 上へ / 下へ null: disabled at that end). */
export interface PlaceMenuActions {
  /** 「新しいタブで開く」 (MOBILE_UI.md §19). */
  onNewTab?: () => void;
  /** 2026-12-21 (MOBILE_UI.md §37): 「リンクをコピー」, the place's `<server>/<key>`. */
  onCopyLink?: () => void;
  /** Moves the place: the rail's icons offer サイドバー / 表示しない, the sidebar's rows アイコン列 / 表示しない. */
  onSpot?: (spot: PlaceSpot) => void;
  onUp?: (() => void) | null;
  onDown?: (() => void) | null;
  /** 「並べ替え…」: the settings' list. */
  onArrange?: () => void;
}

/** 上へ / 下へ for `key` among `order` (the places of its list that move): before the one above, after the one below. */
export function neighbourMoves(order: readonly string[], key: string, onMove: PlaceMove): Pick<PlaceMenuActions, "onUp" | "onDown"> {
  const at = order.indexOf(key);
  if (at < 0) return {};
  const above = order[at - 1];
  const below = order[at + 1];
  return {
    onUp: above === undefined ? null : () => onMove(key, above, false),
    onDown: below === undefined ? null : () => onMove(key, below, true),
  };
}

/**
 * 2026-10-24 (MOBILE_UI.md §18.10): the right-click menu of a rail icon (`scope` "rail") or a sidebar place row
 * ("sidebar"): 新しいタブで開く; サイドバーに移動 or アイコン列に移動, and 表示しない; 上へ / 下へ; 並べ替え…. Shift+F10 and
 * the context-menu key open it from the keyboard, as on the conversation rows. Nothing to offer: no menu.
 */
export function PlaceContextMenu({ scope, label, actions, children }: { scope: "rail" | "sidebar"; label: string; actions: PlaceMenuActions; children: ReactNode }) {
  const { onNewTab, onCopyLink, onSpot, onUp, onDown, onArrange } = actions;
  const moves = onUp !== undefined || onDown !== undefined;
  if (!onNewTab && !onCopyLink && !onSpot && !moves && !onArrange) return <>{children}</>;
  const groups: ReactNode[] = [];
  if (onNewTab || onCopyLink) {
    groups.push(
      <ContextMenu.Group key="tab">
        {onNewTab && <ContextMenu.Item className={MENU_ITEM} data-open-new-tab="" onSelect={onNewTab}>{t("tabs.openInNewTab")}</ContextMenu.Item>}
        {onCopyLink && <ContextMenu.Item className={MENU_ITEM} data-place-action="copy-link" onSelect={onCopyLink}>{t("canvas.copyLink")}</ContextMenu.Item>}
      </ContextMenu.Group>,
    );
  }
  if (onSpot) {
    groups.push(
      <ContextMenu.Group key="spot">
        {scope === "rail" ? (
          <ContextMenu.Item className={MENU_ITEM} data-place-action="sidebar" onSelect={() => onSpot("sidebar")}>{t("places.toSidebar")}</ContextMenu.Item>
        ) : (
          <ContextMenu.Item className={MENU_ITEM} data-place-action="rail" onSelect={() => onSpot("rail")}>{t("places.toRail")}</ContextMenu.Item>
        )}
        <ContextMenu.Item className={MENU_ITEM} data-place-action="hidden" onSelect={() => onSpot("hidden")}>{t("places.hide")}</ContextMenu.Item>
      </ContextMenu.Group>,
    );
  }
  if (moves || onArrange) {
    groups.push(
      <ContextMenu.Group key="order">
        {moves && (
          <>
            <ContextMenu.Item className={MENU_ITEM} data-place-action="up" disabled={!onUp} onSelect={() => onUp?.()}>{t("common.moveUp")}</ContextMenu.Item>
            <ContextMenu.Item className={MENU_ITEM} data-place-action="down" disabled={!onDown} onSelect={() => onDown?.()}>{t("common.moveDown")}</ContextMenu.Item>
          </>
        )}
        {onArrange && <ContextMenu.Item className={MENU_ITEM} data-place-action="arrange" onSelect={onArrange}>{t("rail.arrange")}</ContextMenu.Item>}
      </ContextMenu.Group>,
    );
  }
  return (
    <ContextMenu.Root>
      <ContextMenu.Trigger asChild onKeyDown={openContextMenuByKey}>{children}</ContextMenu.Trigger>
      <ContextMenu.Portal>
        <ContextMenu.Content className={MENU} collisionPadding={8} aria-label={t("places.menu", { name: label })} data-place-menu={scope}>
          {groups.flatMap((group, index) => (index === 0 ? [group] : [<ContextMenu.Separator key={`sep-${index}`} className="my-1 h-px bg-line" />, group]))}
        </ContextMenu.Content>
      </ContextMenu.Portal>
    </ContextMenu.Root>
  );
}

/** A place dropped before (`after` false) or after another, in the rail or among the sidebar rows. */
export type PlaceMove = (dragged: string, target: string, after: boolean) => void;

/** The drag's data type (the sidebar's sections and conversation rows ignore it). */
const PLACE_DRAG = "application/x-taylis-place";
/** The place being dragged and where from (a dragover cannot read the drag's data, only its types). */
let draggedPlace: { scope: string; key: string } | null = null;

/**
 * 2026-10-13 (MOBILE_UI.md §18.2): HTML5 dragging of a place among the others of its `scope` (the rail's icons, the
 * sidebar's rows), as the sidebar's conversation rows and the tabs do: the browser starts a drag only once the pointer
 * has moved a few px, so a click stays a click. Over another place of the same scope: a line before or after it (by
 * the pointer's half) and the drop lands there. Without `onMove`: no props (not draggable, no drop target).
 */
export function usePlaceDrag(scope: string, key: string, onMove?: PlaceMove) {
  const [edge, setEdge] = useState<"before" | "after" | null>(null);
  const [dragging, setDragging] = useState(false);
  if (!onMove) return { edge: null, dragging: false, props: {} };
  const mine = () => !!draggedPlace && draggedPlace.scope === scope && draggedPlace.key !== key;
  const half = (event: DragEvent<HTMLElement>): "before" | "after" => {
    const box = event.currentTarget.getBoundingClientRect();
    return box.height > 0 && event.clientY > box.top + box.height / 2 ? "after" : "before";
  };
  const props = {
    draggable: true,
    "data-place-drag": scope,
    "data-drop-edge": edge ?? undefined,
    onDragStart: (event: DragEvent<HTMLElement>) => {
      event.dataTransfer?.setData(PLACE_DRAG, key);
      if (event.dataTransfer) event.dataTransfer.effectAllowed = "move";
      draggedPlace = { scope, key };
      setDragging(true);
    },
    onDragEnd: () => {
      draggedPlace = null;
      setDragging(false);
      setEdge(null);
    },
    onDragOver: (event: DragEvent<HTMLElement>) => {
      if (!mine()) return;
      event.preventDefault();
      event.stopPropagation();
      if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
      const next = half(event);
      if (edge !== next) setEdge(next);
    },
    onDragLeave: () => setEdge(null),
    onDrop: (event: DragEvent<HTMLElement>) => {
      setEdge(null);
      if (!mine() || !draggedPlace) return;
      event.preventDefault();
      event.stopPropagation();
      const dragged = draggedPlace.key;
      draggedPlace = null;
      onMove(dragged, key, half(event) === "after");
    },
  };
  return { edge, dragging, props };
}

/** The places of a menu (「その他」 in the rail or in the sidebar): icon, name, badge or quiet number. */
export function PlaceMenuItems({ places }: { places: readonly Place[] }) {
  return (
    <>
      {places.map((place) => (
        <MenuItem key={place.key} data-nav-item={place.key} aria-current={place.active ? "page" : undefined} onSelect={place.onSelect} className={cn(place.active && "font-semibold")}>
          <span className="flex w-5 shrink-0 justify-center text-muted [&_svg]:h-4 [&_svg]:w-4">{place.icon}</span>
          <span className="flex-1 truncate">{place.label}</span>
          {place.badge ? (
            <span className={cn("rounded-full px-1.5 text-[11px] font-bold", place.badge.tone === "danger" ? "bg-rose-500 text-white" : "bg-panel-2 text-muted")}>{place.badge.text}</span>
          ) : place.count ? (
            <span className="text-xs text-muted">{place.count}</span>
          ) : null}
        </MenuItem>
      ))}
    </>
  );
}

/** One place in 「項目の配置」: its icon and name, where it stands now, and a submenu of アイコン列 / サイドバー / 表示しない. */
export function PlaceSpotSubmenu({ place, spot, onPlace }: { place: Pick<Place, "key" | "label" | "icon">; spot: PlaceSpot; onPlace: (key: string, spot: PlaceSpot) => void }) {
  return (
    <MenuSub>
      <MenuSubTrigger data-place-item={place.key} data-spot={spot}>
        <span className="flex w-5 shrink-0 justify-center text-muted [&_svg]:h-4 [&_svg]:w-4">{place.icon}</span>
        <span className="min-w-0 flex-1 truncate">{place.label}</span>
        <span className="shrink-0 text-xs text-muted">{spotLabel(spot)}</span>
      </MenuSubTrigger>
      <MenuSubContent>
        <MenuRadioGroup value={spot} onValueChange={(value) => { if (value !== spot) onPlace(place.key, value as PlaceSpot); }}>
          {PLACE_SPOTS.map(([value, label]) => (
            <MenuRadioItem key={value} value={value} data-spot-choice={value}>{t(label)}</MenuRadioItem>
          ))}
        </MenuRadioGroup>
      </MenuSubContent>
    </MenuSub>
  );
}

function RailBadge({ badge }: { badge: PlaceBadge }) {
  return (
    <span
      data-badge={badge.tone}
      className={cn(
        "badge-text pointer-events-none absolute -right-1.5 -top-1.5 h-4 min-w-4 rounded-full px-1 text-[10px] font-bold ring-2 ring-sidebar",
        badge.tone === "danger" ? "bg-rose-500 text-white" : "bg-sidebar-strong text-sidebar",
      )}
    >
      {badge.text}
    </span>
  );
}

/** The name to the right of an icon (and the page's one-line description), on hover and on keyboard focus. */
// Forwards the props and ref a wrapping `asChild` trigger (the 「新しいタブで開く」 menu) passes, so both reach the button.
const RailTip = forwardRef<HTMLElement, { label: string; hint?: string; count?: number; children: ReactNode } & HTMLAttributes<HTMLElement>>(function RailTip({ label, hint, count, children, ...rest }, ref) {
  return (
    <Tooltip.Root>
      <Tooltip.Trigger asChild {...rest} ref={ref as Ref<HTMLButtonElement>}>{children}</Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content side="right" sideOffset={8} collisionPadding={8} className="pointer-events-none z-50 max-w-60 rounded-md bg-ink px-2 py-1 text-xs leading-snug text-canvas shadow-md">
          <span className="block font-semibold">
            {label}
            {count ? <span className="ml-1.5 font-normal opacity-75">{count}</span> : null}
          </span>
          {hint && hint !== label && <span className="block opacity-80">{hint}</span>}
          <Tooltip.Arrow className="fill-ink" />
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
});
