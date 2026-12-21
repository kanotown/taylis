import { AlarmClock, ArrowLeft, ArrowRight, AtSign, Bell, BellOff, BookOpen, Bookmark, CalendarDays, ChevronDown, DoorOpen, FileText, Files, GitMerge, GraduationCap, HardDrive, Hash, Keyboard, ListTodo, Lock, Megaphone, MessagesSquare, MoreHorizontal, Newspaper, NotebookText, Package, Pin, Search, Sparkles, Star, Ticket, Timer, Users, Zap } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import type { AppController } from "../state/app";
import type { ActivityItem, ChannelLinkOut, ChannelOut, MessageOut } from "../api/types";
import { canEditLinks, ChannelLinkDialog, ChannelLinksBar } from "./ChannelLinks";
import type { ChannelState, MessageState, NotificationLevel, ThreadEntry } from "../sync/types";
import { badgeCount, canMakePublic, canPostTopLevel, conversationTitle, effectiveNotificationLevel, FOLLOW_DEFAULT, hasUnread, isDmChannel, isMutedChannel, myName, notificationChoicesFor, overallLevel, sectionChannels, stepChannel } from "./channels";
import { CallButton, canStartCall } from "./Calls";
import { Composer } from "./Composer";
import { AdminDialog, ArchiveConfirm } from "./AdminDialog";
import { AddMemberDialog, MembersDialog, NewChannelDialog, NewDmDialog, RenameChannelDialog, ShortcutsDialog, TopicDialog } from "./Dialogs";
import { formatMuted } from "./format";
import { PANE_DEFAULT, PANE_MAX, PANE_MIN, readPaneWidth, readSidebarWidth, SIDEBAR_DEFAULT, SIDEBAR_MAX, SIDEBAR_MIN, writePaneWidth, writeSidebarWidth } from "./prefs";
import { Badge, Button, cn, IconButton, Menu, MenuCheckboxItem, MenuContent, MenuItem, MenuLabel, MenuRadioGroup, MenuRadioItem, MenuSeparator, MenuSub, MenuSubContent, MenuSubTrigger, MenuTrigger, Modal, modKey } from "./primitives";
import { filesToDriveChoices, offersFilesToDrive } from "./ChannelFiles";
import { choiceValue, filesToDriveChoice, type FilesToDriveChoice } from "../drive/channelFiles";
import { QuickSwitcher } from "./QuickSwitcher";
import { ChannelPins, PinsPane } from "./PinsPane";
import { ChannelDetails } from "./ChannelDetails";
import { FeedsDialog } from "./ChannelFeeds";
import { ReservationsView } from "./Reservations";
import { LendingView } from "./Lending";
import { lendingBadgeCount } from "./lendingRules";
import { AttendanceView } from "./AttendanceView";
import { pressable } from "./actions";
import { ActionsView } from "./ActionsView";
import { AiJobsView } from "./AiJobs";
import { RelatedView } from "./RelatedView";
import { inRoomCount } from "./attendance";
import { DocsView } from "./DocsView";
import { reservationTodoCount } from "./reservationPools";
import { RecurringPostsDialog } from "./RecurringPosts";
import { ChannelWorkflowsDialog } from "./WorkflowViews";
import { CanvasPane } from "./CanvasPane";
import { type ConversationTab, ConversationTabs } from "./ConversationTabs";
import { CalendarView, channelCalendarLabel, useCalendarHub } from "./CalendarView";
import { TabStrip } from "./TabStrip";
import { TopicText, topicHasLink } from "./TopicText";
import { ChannelTasks } from "./TaskBoard";
import { MyTasksView } from "./MyTasksView";
import { DeadlineChip, DeadlinesView, newDeadlineInit } from "./DeadlinesView";
import { TaskDialog } from "./TaskDialog";
import { canEditBoard, type TaskCreateInit } from "./tasks";
import type { CalendarEventOut, TaskOut } from "../api/types";
import { CalendarEventDialog } from "./CalendarEventDialog";
import { MentionsView } from "./MentionsView";
import { DirectoryDialog } from "./DirectoryDialog";
import { DraftsView } from "./DraftsView";
import { ChannelFiles, FilesView } from "./FilesView";
import { CanvasesView } from "./CanvasesView";
import { RemindersView } from "./RemindersView";
import { ChannelBrowserDialog } from "./ChannelBrowserDialog";
import { previewCanJoin, PreviewJoinBar, previewRefused, PreviewThreadPane, PreviewTimeline } from "./ChannelPreview";
import { BackButton, BackToList, COMPACT_QUERY, useCompact } from "./compact";
import { useConnectionBanner } from "./hooks";
import { SavedView } from "./SavedView";
import { describeSearch, SearchBar } from "./SearchBar";
import { SearchView, type SearchSnapshot, type SearchTab } from "./SearchView";
import { WindowControls } from "./WindowControls";
import { WorkspaceMenu } from "./WorkspaceRail";
import { AttendancePill } from "./AttendancePill";
import { startSummary, SummaryDialog, SummaryMenuItems } from "./ai";
import { customTitleBar, isWeb, overlayTitleBar, TITLE_ROW_HEIGHT, TITLE_ROW_INSET_AFTER_RAIL, TRAFFIC_LIGHTS_INSET } from "../platform/env";
import { clearRecent, EMPTY_SEARCH, pushRecent, readRecent, recentKey, removeRecent, type SearchParams } from "./search";
import { HomeView } from "./HomeView";
import { ChannelDrive, DriveView } from "./DriveView";
import { showInDrive } from "./DriveSearch";
import { DriveUploadPanel } from "./DriveUploadPanel";
import { JumpView } from "./JumpView";
import { NewMessageView } from "./NewMessageView";
import { pushRecentConversation, readGatherUnread, readRecentConversations, recentConversationsKey, writeGatherUnread } from "./home";
import { setSidebarMode, Sidebar } from "./Sidebar";
import { placeName } from "./placeLinks";
import { PLACES_RAIL_WIDTH } from "./PlacesRail";
import { ThreadPane } from "./ThreadPane";
import { ThreadsView } from "./ThreadsView";
import { Timeline } from "./Timeline";
import { DownloadToasts, NoticeToast, Toast } from "./Toast";
import { composerKey, FileDropPane } from "./FileDropZone";
import { TypingIndicator } from "./Typing";
import { Avatar, presenceLabel } from "./Avatar";
import { DesktopTabBar, type TabItem } from "./DesktopTabBar";
import { activeOnly, insertTab, MAX_TABS, moveTab, neighbourOf, newTabId, nthTab, readStoredTabs, restoreTabs, stepTab, type Tab, type TabCommand, tabCommand, tabKeyLabels, type TabTarget, writeStoredTabs } from "./desktopTabs";
import { pageTitle } from "./docsActions";
import type { WikiHub } from "../sync/wiki";
import { StatusGlyph } from "./UserPopover";
import { activeStatus } from "./users";
import { StatusDialog } from "./StatusDialog";
import { CONVERSATION_MIN, headerFit, paneLayout } from "./paneLayout";
import { type DocsAppSidebar, docsLayoutKey, readAppSidebar, readDocsAppSidebar, writeAppSidebar, writeDocsAppSidebar } from "./docsLayout";
import { useNavigationHistory } from "./navigationHistory";
import { canGo, centreKey, dismiss, type DrivePlace, emptyHistory, go, type Place, type PlaceHistory, placeKey, type PlaceTab, placeThread, restore, visit } from "./placeHistory";
import { conversationScrollKey, scrollMemoryFor } from "./scrollMemory";
import { focusRequest } from "./focusWindow";
import { useViewScrollMemory } from "./viewScrollMemory";
import { historyStep, historyShortcutLabels, isMacPlatform, mouseHistoryStep } from "./historyShortcuts";
import { isImeKeyEvent } from "./ime";
import { focusChatRegion } from "./messageKeyboard";
import { ActivityView } from "./ActivityView";
import { DmListView } from "./DmListView";
import { MobileTabBar } from "./MobileTabBar";
import { activityBadge, landingTab, landOn, MOBILE_TABS, type MobileTab, tapTab } from "./mobileTabs";
import { SettingsDialog, type SettingsSection } from "./Settings";
import { TimesFeedView } from "./TimesFeedView";
import { YouView } from "./YouView";
import { t } from "../i18n";
import { canManageChannelByRight } from "./roles";

// "activity": the wide layout's 「アクティビティ」 (M39; the mentions list for a server before it).
// "canvases" (M44): the canvases of all my conversations. "calendar" (M51): my calendar and my channels'.
// "tasks" (M55): 「自分のタスク」 and 「自分の担当」. "times" (L8): the Times feed (TIMES_FEED.md §7).
// "deadlines" (M85): 「締切」, my channels' deadlines (DEADLINES.md).
// "reservations" (M112): 「予約」, the workspace's reservation pools (RESERVATIONS.md).
// "docs" (M121): 「ドキュメント」, the Docs tree and a page (WIKI.md §9.1).
// "attendance" (M140): 「在室状況」, the workspace's board (docs/PRESENCE.md §7).
// "lending" (M170): 「備品」, the workspace's equipment lending (docs/LENDING.md §12.2).
// "drive" (M161): 「ドライブ」, the locations and their folders (docs/DRIVE.md §17).
// "ai-jobs" (M252): 「AI の仕事」, my requests to the AI in my own words (docs/AI.md §18.5).
// "related" (M253): 「関連研究」, the databases the AI's paper tasks fill (docs/AI.md §15.17).
const CENTRE_VIEWS = ["channel", "threads", "saved", "activity", "drafts", "files", "reminders", "search", "canvases", "calendar", "tasks", "deadlines", "times", "reservations", "lending", "docs", "attendance", "actions", "drive", "ai-jobs", "related"] as const;
type CentreView = (typeof CENTRE_VIEWS)[number];
// 2026-10-28: no 「予定」 tab any more (one calendar per workspace, CALENDAR.md §7); a saved tab on it opens 「メッセージ」.
const CONVERSATION_TABS: readonly ConversationTab[] = ["messages", "canvas", "tasks", "drive", "pins", "files"];
/** A message revealed in its conversation (the controller's focus): kept by a conversation's history entry (M67). */
type Focus = NonNullable<AppController["messageFocus"]>;

/**
 * What one screen of the narrow layout shows (M34: the selected tab's screens are live in MainScreen's state, the other
 * tabs' are kept as one of these). `pane` "list" is the tab's root.
 */
interface Nav {
  currentId: string | null;
  view: CentreView;
  threadId: string | null;
  threadChannelId: string | null;
  pinsOpen: boolean;
  pane: "list" | "main";
  filesChannelId: string | null;
  /** 「ドライブ」's folder (docs/DRIVE.md §27): each one is a place of the history. */
  drive: DrivePlace | null;
  search: SearchParams | null;
  searchTab: SearchTab;
  backToSearch: boolean;
  tab: ConversationTab;
  details: boolean;
  results: SearchSnapshot | null;
}

/** A tab's root: its list, nothing of a conversation over it (the last conversation's id may stay, unopened). */
function rootNav(nav: Nav): Nav {
  return { ...nav, pane: "list", view: "channel", threadId: null, threadChannelId: null, pinsOpen: false, tab: "messages", details: false, backToSearch: false };
}

/** What a place needs beyond the Nav: the Docs page on screen and the canvas picked in the conversation (M238). */
interface PlaceExtras {
  docsPageId: string | null;
  canvasId: string | null;
}

const PLACE_TABS: readonly string[] = ["canvas", "tasks", "drive"] satisfies readonly PlaceTab[];

/**
 * M67: the place a screen shows for the back / forward history (none on a phone's layout, or with no conversation open).
 * M238: with the thread open beside it, the conversation's tab (and canvas), the Docs page.
 */
function placeOf(nav: Pick<Nav, "currentId" | "view" | "search" | "filesChannelId" | "drive" | "threadId" | "threadChannelId" | "tab">, focus: Focus | null, compact: boolean, extras: PlaceExtras): Place<Focus> | null {
  if (compact) return null;
  const { currentId, view } = nav;
  if (view === "channel") {
    if (!currentId) return null;
    const tab = PLACE_TABS.includes(nav.tab) ? (nav.tab as PlaceTab) : null;
    return { kind: "channel", channelId: currentId, focus: focus?.channelId === currentId ? focus : null, thread: nav.threadId, tab, canvasId: tab === "canvas" ? extras.canvasId : null };
  }
  return {
    kind: "view",
    view,
    search: view === "search" ? nav.search : null,
    filesChannelId: view === "files" ? nav.filesChannelId : null,
    drive: view === "drive" ? nav.drive : null,
    docsPageId: view === "docs" ? extras.docsPageId : null,
    // Only these views show a thread beside them (any other drops it when it opens).
    thread: (view === "threads" || view === "times") && nav.threadId && nav.threadChannelId ? { channelId: nav.threadChannelId, parentId: nav.threadId } : null,
  };
}

/** The place with the message it was revealed at: a change of either is recorded. */
function liveKey(place: Place<Focus>): string {
  return `${placeKey(place)}|${place.kind === "channel" ? (place.focus?.messageId ?? "") : ""}`;
}

/**
 * M75 / M238: the key a place's own scroll position is kept under while it is on screen (useViewScrollMemory): a view's
 * list, a Docs page, a canvas. None for a conversation's timeline (Timeline keeps its own) or its other tabs.
 */
function centreScrollKey(place: Place<Focus> | null): string | null {
  if (!place) return null;
  if (place.kind === "view") return centreKey(place);
  return place.tab === "canvas" ? centreKey(place) : null;
}

const isRootNav = (nav: Nav) => nav.pane === "list";

/**
 * MOBILE_UI.md §19: a background tab's screen, as it was left (the active tab's is MainScreen's live state): the centre
 * view and its thread pane, its Docs page, its own back / forward history and the message it was revealed at.
 */
interface TabSnapshot {
  nav: Nav;
  docsPageId: string | null;
  places: PlaceHistory<Focus>;
  focus: Focus | null;
}

const EMPTY_TARGET: TabTarget = { view: "channel", currentId: null, threadId: null, threadChannelId: null, docsPageId: null, filesChannelId: null, tab: "messages", search: null };

/** A tab opened (or restored) at `target`: its screen on landing, with a history of its own. */
function snapshotFor(target: TabTarget): TabSnapshot {
  const nav: Nav = {
    currentId: target.currentId,
    view: target.view as CentreView,
    threadId: target.threadId,
    threadChannelId: target.threadChannelId,
    pinsOpen: false,
    pane: "main",
    filesChannelId: target.filesChannelId,
    drive: target.drive ? { ...target.drive, trash: false } : null,
    search: target.search,
    searchTab: "messages",
    backToSearch: false,
    tab: target.tab as ConversationTab,
    details: false,
    results: null,
  };
  return { nav, docsPageId: target.docsPageId, places: emptyHistory<Focus>(), focus: null };
}

/**
 * A tab's target as it can be shown now, or null when it is gone (MOBILE_UI.md §19.4): a conversation no longer in the
 * store or no longer readable (left, removed, deleted, made private), an unknown view, a Docs page no longer in the tree
 * (once the tree is loaded). A thread or a files scope that is gone falls back to its view.
 */
function checkTabTarget(target: TabTarget, controller: AppController, wiki: WikiHub | null | undefined): TabTarget | null {
  const store = controller.store;
  const readable = (id: string | null): id is string => {
    const channel = id ? store.getChannel(id) : undefined;
    return !!channel && (channel.isMember || (channel.type === "public" && !controller.isGuest));
  };
  if (!(CENTRE_VIEWS as readonly string[]).includes(target.view)) return null;
  if (target.view === "channel" && !readable(target.currentId)) return null;
  if (target.view === "search" && !target.search) return null;
  if (target.view === "docs" && target.docsPageId && wiki?.hasTree && !wiki.page(target.docsPageId)) return null;
  const thread = !!target.threadId && readable(target.threadChannelId);
  return {
    ...target,
    currentId: readable(target.currentId) ? target.currentId : null,
    threadId: thread ? target.threadId : null,
    threadChannelId: thread ? target.threadChannelId : null,
    filesChannelId: readable(target.filesChannelId) ? target.filesChannelId : null,
    tab: (CONVERSATION_TABS as readonly string[]).includes(target.tab) ? target.tab : "messages",
  };
}

type Dialog = "dm" | "channel" | "details" | "members" | "add-member" | "settings" | "topic" | "shortcuts" | "status" | "admin" | "rename" | "archive" | "leave" | "browse" | "directory" | "convert" | "link" | "recurring" | "feeds" | "workflows" | null;

const UNREAD_ONLY_KEY = "chikuwa.sidebar.unreadOnly";

function readUnreadOnly(): boolean {
  try {
    return localStorage.getItem(UNREAD_ONLY_KEY) === "1";
  } catch {
    return false;
  }
}

export function MainScreen({ controller }: { controller: AppController }) {
  const engine = controller.engine;
  const store = controller.store;
  // macOS: room for the window buttons, in full screen too (they show during the exit animation; README).
  const trafficLights = overlayTitleBar();
  const windowButtons = customTitleBar();
  // MOBILE_UI.md §19: this device's tabs come back (the wide layout only); the active one's screen is the first state.
  const tabsKey = controller.accountKey ?? "";
  // The store holds this workspace (the desktop app's cache, or the first bootstrap): only then can a stored tab's
  // conversation be told gone. A browser starts empty, so its tabs come back once the bootstrap is in (below).
  const storeReady = !!store.me && (store.channels.size > 0 || engine?.status === "online");
  // 2026-12-11: also with 「タブを使う」 off (the screen that was on, alone) — the last screen comes back at the next start.
  const [canRestore] = useState(() => !!tabsKey && !(typeof window.matchMedia === "function" && window.matchMedia(COMPACT_QUERY).matches));
  const [initialDeck] = useState(() => {
    if (!canRestore || !storeReady) return null;
    const restored = restoreTabs(readStoredTabs(tabsKey), (target) => checkTabTarget(target, controller, engine?.wiki));
    return controller.useTabs ? restored : activeOnly(restored);
  });
  /** Tabs stored on this device still to come back (the store was empty at the start); nothing is stored meanwhile. */
  const pendingRestore = useRef(canRestore && !storeReady);
  const initialTarget = initialDeck?.tabs.find((tab) => tab.id === initialDeck.active)?.target ?? null;
  const [deck, setDeck] = useState<{ tabs: Tab<TabSnapshot>[]; active: string }>(() => {
    if (!initialDeck) {
      const id = newTabId();
      return { active: id, tabs: [{ id, saved: null, target: EMPTY_TARGET }] };
    }
    return { active: initialDeck.active, tabs: initialDeck.tabs.map((tab) => ({ id: tab.id, target: tab.target, saved: tab.id === initialDeck.active ? null : snapshotFor(tab.target) })) };
  });
  const [currentId, setCurrentId] = useState<string | null>(() => initialTarget?.currentId ?? engine?.currentChannelId ?? engine?.preview?.channelId ?? [...store.channels.values()].find((channel) => channel.isMember && !store.isDmClosed(channel.id))?.id ?? null);
  const [dialog, setDialog] = useState<Dialog>(null);
  // M93: the section the settings open on (「プロフィールを編集」 from my profile card opens 「プロフィール」).
  const [settingsSection, setSettingsSection] = useState<SettingsSection | undefined>(undefined);
  const [editingLink, setEditingLink] = useState<ChannelLinkOut | null>(null);
  const [threadId, setThreadId] = useState<string | null>(initialTarget?.threadId ?? null);
  // "threads": the centre column lists followed threads (THREADS.md §5); the selected one opens on the right.
  const [view, setView] = useState<CentreView>((initialTarget?.view as CentreView | undefined) ?? "channel");
  /** M121: the Docs page on screen in 「ドキュメント」 (kept while other views are open). */
  const [docsPageId, setDocsPageId] = useState<string | null>(initialTarget?.docsPageId ?? null);
  /** M11i: the channel the files view is scoped to (null: all my channels). */
  const [filesChannelId, setFilesChannelId] = useState<string | null>(initialTarget?.filesChannelId ?? null);
  const [drivePlace, setDrivePlace] = useState<DrivePlace | null>(initialTarget?.drive ? { ...initialTarget.drive, trash: false } : null);
  const [threadChannelId, setThreadChannelId] = useState<string | null>(initialTarget?.threadChannelId ?? null);
  // M16b: the search on screen (view "search"), the open search box, and the way back from a result.
  const [search, setSearch] = useState<SearchParams | null>(initialTarget?.search ?? null);
  const [searchTab, setSearchTab] = useState<SearchTab>("messages");
  const [searchOpen, setSearchOpen] = useState(false);
  const [backToSearch, setBackToSearch] = useState(false);
  const searchSnapshot = useRef<SearchSnapshot | null>(null);
  const recentStorageKey = recentKey(controller.accountKey ?? "");
  const [recent, setRecent] = useState(() => readRecent(recentStorageKey));
  const [pinsOpen, setPinsOpen] = useState(false);
  const [switcher, setSwitcher] = useState(false);
  /** MOBILE_UI.md §19: the switcher was opened by ⌘T / ＋, so its pick goes to a new tab (closing it creates nothing). */
  const [switcherForTab, setSwitcherForTab] = useState(false);
  const [unreadOnly, setUnreadOnly] = useState(readUnreadOnly);
  // M37, phones: 「移動・検索」 or ✏️'s picker over the screen, 「未読をまとめる」, and the recent conversations.
  const [homeOverlay, setHomeOverlay] = useState<"jump" | "compose" | null>(null);
  const [gatherUnread, setGatherUnread] = useState(readGatherUnread);
  const recentConversationsStorageKey = recentConversationsKey(controller.accountKey ?? "");
  const [recentConversations, setRecentConversations] = useState(() => readRecentConversations(recentConversationsStorageKey));
  /** Set when a conversation opens from ✏️: its input takes the focus once it is on screen. */
  const focusComposer = useRef(false);
  const [sidebarWidth, setSidebarWidth] = useState(readSidebarWidth);
  const [paneWidth, setPaneWidth] = useState(readPaneWidth);
  // Phones: one column at a time, the conversation list first; a conversation or a view covers it until 「戻る」.
  const compact = useCompact();
  const desktopRoot = useRef<HTMLDivElement>(null);
  const [availableWidth, setAvailableWidth] = useState(() => window.innerWidth);
  useLayoutEffect(() => {
    const root = desktopRoot.current;
    if (!root) return;
    const measure = () => setAvailableWidth(root.getBoundingClientRect().width);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(root);
    return () => observer.disconnect();
  }, [compact]);
  // 2026-10-12 (MOBILE_UI.md §18): the places rail stands left of the sidebar, in the same column; the sidebar keeps its width.
  const contentWidth = availableWidth - PLACES_RAIL_WIDTH;
  // M239 (MOBILE_UI.md §34.2): while Docs is open the channel list folds to the rail (its own sidebar is the tree), unless
  // I brought it back there (「チャンネル一覧を表示」 / ⌘⇧\, remembered on this device). The title row keeps its width.
  const [docsAppSidebar, setDocsAppSidebar] = useState<DocsAppSidebar>(readDocsAppSidebar);
  const toggleDocsAppSidebar = useCallback(() => setDocsAppSidebar((current) => {
    const next: DocsAppSidebar = current === "rail" ? "full" : "rail";
    writeDocsAppSidebar(next);
    return next;
  }), []);
  // 2026-12-21 (MOBILE_UI.md §37): every other screen folds the list too, by my choice (the sidebar's button, ⌘⇧\): one
  // choice for them all, shown by default; Docs keeps its own (folded by default).
  const [otherAppSidebar, setOtherAppSidebar] = useState<DocsAppSidebar>(readAppSidebar);
  const toggleOtherAppSidebar = useCallback(() => setOtherAppSidebar((current) => {
    const next: DocsAppSidebar = current === "rail" ? "full" : "rail";
    writeAppSidebar(next);
    return next;
  }), []);
  const sidebarFolded = !compact && (view === "docs" ? docsAppSidebar === "rail" : otherAppSidebar === "rail");
  const toggleSidebar = view === "docs" ? toggleDocsAppSidebar : toggleOtherAppSidebar;
  // ⌘⇧\ outside Docs (DocsView takes it while Docs is open, with ⌘\ for its tree).
  useEffect(() => {
    if (compact || view === "docs") return;
    const onKey = (event: KeyboardEvent) => {
      if (docsLayoutKey(event) !== "appSidebar") return;
      event.preventDefault();
      toggleOtherAppSidebar();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [compact, view, toggleOtherAppSidebar]);
  const fullColumns = paneLayout(contentWidth, sidebarWidth, paneWidth, !!threadId || pinsOpen);
  const columns = sidebarFolded ? paneLayout(contentWidth, sidebarWidth, paneWidth, !!threadId || pinsOpen, true) : fullColumns;
  // The conversation header's own width: with the thread pane open the centre narrows and its tabs and buttons fold
  // (headerFit) instead of overlapping (2026-10-02).
  const [headerWidth, setHeaderWidth] = useState(0);
  const headerObserver = useRef<ResizeObserver | null>(null);
  const headerRef = useCallback((el: HTMLElement | null) => {
    headerObserver.current?.disconnect();
    headerObserver.current = null;
    if (!el) return;
    const measure = () => setHeaderWidth(el.getBoundingClientRect().width);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    headerObserver.current = new ResizeObserver(measure);
    headerObserver.current.observe(el);
  }, []);
  const fit = headerFit(headerWidth);
  const [pane, setPane] = useState<"list" | "main">(() => (controller.messageFocus ? "main" : "list"));
  // M29, phones only: the conversation's tab (the timeline stays mounted under the others) and its details page.
  // M43: 「キャンバス」 is a tab on the wide layout too.
  const [tab, setTab] = useState<ConversationTab>((initialTarget?.tab as ConversationTab | undefined) ?? "messages");
  /** M43: the canvas picked in each conversation this session (none: its tab canvas, else the newest). */
  const [canvasChoice, setCanvasChoice] = useState<Record<string, string | null>>({});
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [membersVersion, setMembersVersion] = useState(0);
  // M34, phones only: the bottom tab, and the other tabs' screens as they were left (the selected tab's are live above).
  const [mobileTab, setMobileTab] = useState<MobileTab>(() => (controller.messageFocus ? landingTab(store.getChannel(controller.messageFocus.channelId)) : "home"));
  const [savedTabs, setSavedTabs] = useState<Partial<Record<MobileTab, Nav>>>({});
  const [youPopToRoot, setYouPopToRoot] = useState(0);
  const navigation = { currentId, view, threadId, threadChannelId, pinsOpen, pane, filesChannelId, drive: drivePlace, search, searchTab, backToSearch, tab, details: detailsOpen };
  const focus = controller.messageFocus;
  /** Put a screen on (a history entry coming back, a tab's screens coming back or landing). */
  const applyNav = (nav: Nav) => {
    setCurrentId(nav.currentId);
    setView(nav.view);
    setThreadId(nav.threadId);
    setThreadChannelId(nav.threadChannelId);
    setPinsOpen(nav.pinsOpen);
    setTab(nav.tab);
    setDetailsOpen(nav.details);
    setPane(nav.pane);
    setFilesChannelId(nav.filesChannelId);
    setDrivePlace(nav.drive ?? null);
    setSearch(nav.search);
    setSearchTab(nav.searchTab);
    setBackToSearch(nav.backToSearch);
    searchSnapshot.current = nav.results;
    setSearchOpen(false);
    setDialog(null);
    setSwitcher(false);
    setHomeOverlay(null);
  };
  /** The live screen of the selected tab. */
  const currentNav = (): Nav => ({ ...navigation, results: searchSnapshot.current });
  /** M238: the canvas picked in the open conversation (its 「キャンバス」 tab), part of the place. */
  const canvasId = currentId ? (canvasChoice[currentId] ?? null) : null;
  // M238 (the wide layout): a reveal counts for a conversation on screen only. A result or an activity row reveals first
  // and opens its conversation in the next commit: with the reveal in the key, that first commit (the list still on
  // screen) was a browser entry of its own, and Back from the conversation needed two presses to leave the list.
  const navFocus = compact || view === "channel" ? focus : null;
  // One entry for 「ピン留め」 and 「ファイル」 together: Back from either returns to 「メッセージ」 first (M29). A tab
  // switch is an entry too (M34): Back after it returns to the tab before, with every tab's screens as they were then.
  // M238: on the wide layout each conversation tab, canvas and Docs page is an entry, as in the ← → history.
  const navigationKey = JSON.stringify({
    ...navigation,
    mobileTab,
    tab: compact ? tab !== "messages" : tab,
    focus: navFocus?.messageId ?? null,
    deskTab: deck.active,
    ...(compact ? {} : { docs: view === "docs" ? docsPageId : null, canvas: tab === "canvas" ? canvasId : null }),
  });
  // M67 / review v0.1.18 #13: the place a browser Back / Forward put back (its liveKey), until the places history takes
  // it as a move to its entry rather than a new visit.
  const browserRestored = useRef<string | null>(null);
  /** M75: the centre view (its scroll key) that back / forward just put back: its list returns to where it was. */
  const restoreView = useRef<string | null>(null);
  /**
   * M238: the reveal a history entry or a tab brought back with its screen. Not a new reveal: the focus effect below
   * leaves the screen as the entry has it (a reply's thread closed since stays closed).
   */
  const restoredFocus = useRef<Focus | null>(null);
  useNavigationHistory(navigationKey, { ...navigation, focus: navFocus, results: searchSnapshot.current, mobileTab, savedTabs, deskTab: deck.active, docsPageId, canvasId }, (previous) => {
    // MOBILE_UI.md §19: an entry of another tab (still open) goes back to that tab, with that screen.
    adoptTab(previous.deskTab);
    const restored = placeOf(previous, previous.focus, compactRef.current, previous);
    const restoredKey = restored ? liveKey(restored) : null;
    // M75: a centre view the browser's Back / Forward put back comes back where it was scrolled to.
    restoreView.current = centreScrollKey(restored);
    browserRestored.current = restoredKey !== null && restoredKey !== livePlaceKeyRef.current ? restoredKey : null;
    if (!compactRef.current) {
      restoredFocus.current = previous.focus;
      if (previous.view === "channel" && previous.currentId && previous.currentId === state.current.currentId && state.current.view === "channel") requestConversationRestore(previous.currentId, previous.focus);
      setDocsPageId(previous.docsPageId);
      if (previous.currentId && previous.tab === "canvas" && previous.canvasId) setCanvasChoice((choice) => ({ ...choice, [previous.currentId!]: previous.canvasId }));
    }
    controller.messageFocus = previous.focus;
    controller.setEditing(null);
    applyNav(previous);
    setMobileTab(previous.mobileTab);
    setSavedTabs(previous.savedTabs);
  }, isWeb());
  // The sidebar's views toggle back to the conversation on a desktop; on a phone a tap always opens them.
  const compactRef = useRef(compact);
  compactRef.current = compact;
  // A desktop window narrowed past the breakpoint keeps showing what was open, not the list.
  const wasCompact = useRef(compact);
  useEffect(() => {
    if (compact && !wasCompact.current) setPane("main");
    wasCompact.current = compact;
  }, [compact]);
  const back = compact
    ? () => {
        controller.setEditing(null);
        setPane("list");
      }
    : null;

  // M34: each tab's root stays mounted once shown (its scroll position survives), hidden while another is on screen.
  const tabRoots = useRef<Partial<Record<MobileTab, HTMLDivElement | null>>>({});
  const visitedTabs = useRef(new Set<MobileTab>(["home"]));
  visitedTabs.current.add(mobileTab);
  /** A tap on the bottom bar (MOBILE_UI.md §5): another tab brings its screens back; the selected one pops to its root, or scrolls it up. */
  const selectTab = (target: MobileTab, live: Nav = currentNav()) => {
    const result = tapTab({ tab: mobileTab, saved: savedTabs }, live, target, rootNav, isRootNav);
    // M40: 「自分」 again from one of its screens returns to its list (the tab's own stack, kept in YouView).
    if (result.scrollTop && target === "you") setYouPopToRoot((value) => value + 1);
    if (result.scrollTop) {
      for (const element of tabRoots.current[target]?.querySelectorAll<HTMLElement>("*") ?? []) {
        if (element.scrollTop <= 0) continue;
        if (typeof element.scrollTo === "function") element.scrollTo({ top: 0, behavior: "smooth" });
        else element.scrollTop = 0;
      }
      return;
    }
    if (controller.messageFocus) controller.clearMessageFocus();
    if (controller.editing) controller.setEditing(null);
    setMobileTab(result.stacks.tab);
    setSavedTabs(result.stacks.saved);
    applyNav(result.live);
  };
  /**
   * A notification, permalink or search result on a phone (M34 (7)): a DM on the DM tab, a channel (and its thread) on
   * the home tab, replacing that tab's screens; the other tabs keep theirs.
   */
  const land = (channelId: string, parentId: string | null, patch: Partial<Nav> = {}) => {
    const live = currentNav();
    const target = landingTab(store.getChannel(channelId));
    const screen: Nav = { ...rootNav(live), pane: "main", currentId: channelId, threadChannelId: channelId, threadId: parentId, ...patch };
    const result = landOn({ tab: mobileTab, saved: savedTabs }, live, target, screen);
    setMobileTab(result.stacks.tab);
    setSavedTabs(result.stacks.saved);
    applyNav(result.live);
  };

  // Drag the strip between the sidebar and the conversation to resize; double-click resets.
  const startResize = (event: React.PointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = columns.sidebarWidth;
    let width = startWidth;
    const move = (e: PointerEvent) => {
      width = Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, contentWidth - CONVERSATION_MIN), Math.max(SIDEBAR_MIN, startWidth + e.clientX - startX));
      setSidebarWidth(width);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      writeSidebarWidth(width);
    };
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  // The thread / pins pane is dragged by its left edge (wider to the left); the conversation keeps 360 px.
  const startPaneResize = (event: React.PointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = columns.paneWidth;
    const max = Math.max(PANE_MIN, Math.min(PANE_MAX, contentWidth - columns.sidebarWidth - CONVERSATION_MIN));
    let width = startWidth;
    const move = (e: PointerEvent) => {
      width = Math.min(max, Math.max(PANE_MIN, startWidth - (e.clientX - startX)));
      setPaneWidth(width);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      writePaneWidth(width);
    };
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const channels = [...store.channels.values()];
  const current: ChannelState | undefined = currentId ? store.getChannel(currentId) : undefined;
  // §7.6.1: a public channel I have not joined opens read-only (its preview), never for a guest (who cannot browse).
  const previewing = !!current && !current.isMember && current.type === "public" && !controller.isGuest;
  // The thread pane belongs to the current channel, or to the channel of the row picked in the threads view or the Times
  // feed (a feed row's thread is not in the conversation left open behind it).
  const threadChannel: ChannelState | undefined = view === "threads" || view === "times" ? (threadChannelId ? store.getChannel(threadChannelId) : undefined) : current;
  const status = engine?.status ?? "idle";
  const banner = useConnectionBanner(status);

  // The keyboard handler is registered once and reads the latest state through this ref.
  const state = useRef({ currentId, dialog, threadId, searchOpen, switcher, view, pinsOpen, tab, detailsOpen, compact, mobileTab, homeOverlay, tabsOn: controller.useTabs && !compact });
  state.current = { currentId, dialog, threadId, searchOpen, switcher, view, pinsOpen, tab, detailsOpen, compact, mobileTab, homeOverlay, tabsOn: controller.useTabs && !compact };
  /** A conversation always opens on 「メッセージ」, without its details page (M29). */
  const resetConversation = () => {
    setTab("messages");
    setDetailsOpen(false);
  };

  useEffect(() => {
    // Only a channel I belong to; a new member without channels sees the empty state (M12h invites).
    if (!currentId && channels.length > 0) {
      const first = channels.find((c) => c.isMember && !store.isDmClosed(c.id)) ?? channels.find((c) => c.isMember);
      if (first) setCurrentId(first.id);
    }
  }, [currentId, channels.length]);

  // The open channel left the store (I was removed, it was made private while I previewed it, bootstrap dropped it):
  // 「チャンネルを選択してください」 would otherwise keep its dead id, its thread and its preview. The effect above
  // then opens the first channel of mine.
  const currentGone = !!currentId && !current;
  useEffect(() => {
    if (!currentGone) return;
    if (engine?.preview?.channelId === currentId) engine.closePreview();
    setCurrentId(null);
    setThreadId(null);
    setThreadChannelId(null);
    setPinsOpen(false);
    resetConversation();
  }, [currentGone, currentId, engine]);

  // A row of this screen's lists being revealed is placed by its own handler (M34: an activity row stays on its tab).
  const revealing = useRef<string | null>(null);
  // A reply opened from a threads-list card: its thread is already open where the list put it (see landOnReply).
  const threadListFocus = useRef<string | null>(null);
  // A focus set outside this screen (a permalink opened in the browser, M12j): show its conversation. On a phone it
  // lands on its tab (M34), unless its conversation is the one on screen.
  useEffect(() => {
    const focus = controller.messageFocus;
    // M238: a reveal brought back with its screen (back / forward, a tab): that screen is already on.
    const restoredHere = restoredFocus.current;
    restoredFocus.current = null;
    if (focus && focus === restoredHere) return;
    if (focus && threadListFocus.current === focus.messageId) {
      // Taken once (2026-11-05): a link to that same reply later, left marked, did nothing.
      threadListFocus.current = null;
      return;
    }
    if (focus) threadListFocus.current = null;
    if (!focus || (compact && revealing.current === focus.messageId)) return;
    if (focus.channelId === currentId && view === "channel" && (!compact || pane === "main")) {
      // Its conversation is already on screen (a notification's click while it was left open behind other apps, a
      // permalink to a reply in it): a reply still opens its thread, scrolled to and highlighting the reply (ThreadPane).
      // Before (2026-10-08), this returned at once and the timeline only showed the thread's root.
      if (focus.parentId !== null && (threadId !== focus.parentId || threadChannelId !== focus.channelId)) {
        setThreadChannelId(focus.channelId);
        setThreadId(focus.parentId);
      }
      // 2026-11-05: a message of its timeline shows there, whatever covered the timeline: the link was in its 「キャンバス」,
      // 「タスク」 or 「ドライブ」 tab (a phone's 「ピン留め」 / 「ファイル」 too) or in its details, and the timeline scrolled to
      // the message unseen underneath. On a phone a thread over the timeline goes too, unless the message is its root
      // (the thread shows that at its top).
      if (focus.parentId === null) {
        if (tab !== "messages") setTab("messages");
        if (compact && threadId !== null && threadId !== focus.messageId) setThreadId(null);
      }
      if (detailsOpen) setDetailsOpen(false);
      return;
    }
    // M39: a reply opened from the activity tab: its thread is over that tab's root, and shows the reply itself.
    if (compact && mobileTab === "activity" && view === "threads" && pane === "main" && focus.parentId !== null && focus.parentId === threadId) return;
    if (compact) {
      land(focus.channelId, focus.parentId);
      return;
    }
    setPane("main");
    setView("channel");
    setSearchOpen(false);
    setPinsOpen(false);
    resetConversation();
    setCurrentId(focus.channelId);
    setThreadChannelId(focus.channelId);
    setThreadId(focus.parentId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller.messageFocus]);

  // M141: the DM on screen was just closed here (its ⋯ menu or its sidebar row): leave it as leaving a channel does.
  useEffect(() => {
    const id = controller.closedChannelRequest;
    if (!id) return;
    controller.closedChannelRequest = null;
    if (id !== currentId) return;
    setCurrentId(null);
    setThreadId(null);
    setThreadChannelId(null);
    setPinsOpen(false);
    resetConversation();
    setPane("list");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller.closedChannelRequest]);

  // M13b: a slash command (/join, /dm) asked for a conversation.
  useEffect(() => {
    const id = controller.openChannelRequest;
    if (!id) return;
    controller.openChannelRequest = null;
    open(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller.openChannelRequest]);

  // M44, the web: the browser keeps no store of unsaved canvas edits (CANVAS.md §5). Closing the tab sends them on a
  // keepalive request (pagehide); what such a request cannot carry (a conflict open, refused, too long) asks to stay.
  useEffect(() => {
    const hub = engine?.canvases;
    const api = controller.api;
    if (!isWeb() || !hub || !api) return;
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (!hub.mustStay && !engine?.wiki?.mustStay) return;
      event.preventDefault();
      event.returnValue = "";
    };
    const pageHide = () => {
      hub.unload((canvasId, body) => api.saveCanvasKeepalive(canvasId, body));
      engine?.wiki?.unload((pageId, body) => api.saveWikiPageKeepalive(pageId, body)); // M121: Docs pages too
    };
    window.addEventListener("beforeunload", beforeUnload);
    window.addEventListener("pagehide", pageHide);
    return () => {
      window.removeEventListener("beforeunload", beforeUnload);
      window.removeEventListener("pagehide", pageHide);
    };
  }, [engine, controller.api]);

  // M44: a canvas asked for from elsewhere (a /c/ link in a message or the browser's URL).
  useEffect(() => {
    const request = controller.openCanvasRequest;
    if (!request) return;
    controller.openCanvasRequest = null;
    openCanvas(request.channelId, request.canvasId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller.openCanvasRequest]);

  // A channel of mine opens through the member path; one I have not joined as its preview. Joining flips `previewing`,
  // and the conversation then loads like any other of mine. On a phone the engine's open conversation is the one on
  // the selected tab's screen, none at a tab's root (M34 (8), MOBILE_UI.md §10 1.).
  const engineChannelId = !compact || (pane === "main" && view === "channel") ? currentId : null;
  useEffect(() => {
    if (!engine) return;
    if (!engineChannelId) {
      if (compact) engine.closeChannel();
      return;
    }
    // M141 (SYNC_PROTOCOL.md §7.9): a closed DM opened on purpose (search, ⌘K, a profile, a link, a notification, the
    // history) shows in the lists again.
    if (!previewing) controller.reopenIfClosed(engineChannelId);
    const opened = previewing ? engine.openPreview(engineChannelId) : engine.openChannel(engineChannelId);
    void opened.catch((error) => controller.setError(error));
  }, [engineChannelId, engine, previewing, compact]);

  // M37: every conversation opened goes first in this device's 「最近の会話」 (per account).
  useEffect(() => {
    if (engineChannelId) setRecentConversations(pushRecentConversation(recentConversationsStorageKey, engineChannelId));
  }, [engineChannelId, recentConversationsStorageKey]);

  // M37: a conversation opened from ✏️ gets its input focused once it is on screen.
  useEffect(() => {
    if (!focusComposer.current || pane !== "main" || view !== "channel") return;
    focusComposer.current = false;
    const timer = setTimeout(() => document.querySelector<HTMLElement>(".composer [data-composer-input]")?.focus(), 0);
    return () => clearTimeout(timer);
  }, [currentId, pane, view, mobileTab]);

  const open = (id: string) => {
    controller.clearMessageFocus();
    controller.setEditing(null);
    setCurrentId(id);
    setThreadId(null);
    setThreadChannelId(null);
    setPinsOpen(false);
    resetConversation();
    setView("channel");
    setSwitcher(false);
    setBackToSearch(false);
    setPane("main");
  };

  /**
   * M44: a canvas in its conversation's 「キャンバス」 tab (a search hit, ⌘K, a /c/ link, the 「キャンバス」 list). On a
   * phone it lands on the conversation's tab as a notification does; from the search the way back stays.
   */
  const openCanvas = (channelId: string, canvasId: string, options: { fromSearch?: boolean } = {}) => {
    setCanvasChoice((choice) => ({ ...choice, [channelId]: canvasId }));
    if (compactRef.current) {
      controller.clearMessageFocus();
      controller.setEditing(null);
      setHomeOverlay(null);
      setSwitcher(false);
      land(channelId, null, { tab: "canvas", ...(options.fromSearch ? { backToSearch: true, search, searchTab, results: searchSnapshot.current } : {}) });
      return;
    }
    open(channelId);
    setTab("canvas");
    if (options.fromSearch) setBackToSearch(true);
  };

  /** M55: a channel's 「タスク」 tab (a group of 「自分の担当」, a notification); on a phone it lands as a notification does. */
  const openTasksTab = (channelId: string) => {
    if (compactRef.current) {
      controller.clearMessageFocus();
      controller.setEditing(null);
      setHomeOverlay(null);
      setSwitcher(false);
      land(channelId, null, { tab: "tasks" });
      return;
    }
    open(channelId);
    setTab("tasks");
  };

  /** M55: a task's message: back to 「メッセージ」 first (the board may cover the very conversation it is in). */
  const openTaskMessage = (messageId: string) => {
    setTab("messages");
    void controller.openPermalink(messageId);
  };

  /** M55: the task a notification asked for, in its dialog over its board's tab (a personal one over 「タスク」). */
  const [taskDialog, setTaskDialog] = useState<TaskOut | null>(null);
  /** CALENDAR.md §11: an event opened from its link (a message's `<server>/e/<id>`, or the browser's address). */
  const [eventDialog, setEventDialog] = useState<CalendarEventOut | null>(null);
  /** M85: ⋯ 「締切を追加…」 (a new deadline on the open channel's board). */
  const [deadlineInit, setDeadlineInit] = useState<TaskCreateInit | null>(null);
  /**
   * M121: a Docs page (a `page:` link, a /p/ permalink, a notification, an activity item, a search hit): 「ドキュメント」
   * with that page, whatever was on screen (on a phone too: the view covers the tab's list).
   */
  const openDocsPage = (pageId: string | null) => {
    controller.clearMessageFocus();
    controller.setEditing(null);
    setThreadId(null);
    setThreadChannelId(null);
    setSearchOpen(false);
    setSwitcher(false);
    setHomeOverlay(null);
    setBackToSearch(false);
    setPinsOpen(false);
    resetConversation();
    setDocsPageId(pageId);
    setPane("main");
    setView("docs");
  };
  useEffect(() => {
    const request = controller.openPageRequest;
    if (!request) return;
    controller.openPageRequest = null;
    openDocsPage(request.pageId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller.openPageRequest]);
  useEffect(() => {
    const request = controller.openEventRequest;
    if (!request) return;
    controller.openEventRequest = null;
    void controller.loadCalendarEvent(request.eventId).then((found) => { if (found) setEventDialog(found); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller.openEventRequest]);
  // M165: a `/d/<id>` card or link asked for 「ドライブ」 at a folder.
  useEffect(() => {
    const request = controller.openDriveRequest;
    if (!request) return;
    controller.openDriveRequest = null;
    openDriveAt(request);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller.openDriveRequest]);
  // 2026-12-10 (docs/DRIVE.md §13.4): the browser's address follows 「ドライブ」 (`/drive/lab/<folder>/…`, drive/address.ts)
  // and is `/` elsewhere. Each place's history entry is pushed above (useNavigationHistory, which leaves the address as
  // it was); this puts that entry's own address on it, and again once the folder's names are read. Back / Forward bring
  // an entry's address back with it. Not while an address the browser opened at waits for the first sync.
  const [driveAddress, setDriveAddress] = useState<string | null>(null);
  const address = view === "drive" ? (driveAddress ?? "/drive") : "/";
  useLayoutEffect(() => {
    if (!isWeb() || controller.entryWaiting) return;
    if (location.pathname === address) return;
    history.replaceState(history.state, "", address);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [address]);
  // 2026-12-10 (docs/DRIVE.md §13.4): the browser opened at `<server>/drive`: 「ドライブ」 as the rail opens it.
  const driveHomeAsked = useRef(0);
  useEffect(() => {
    if (controller.openDriveHomeRequest === driveHomeAsked.current) return;
    driveHomeAsked.current = controller.openDriveHomeRequest;
    openView("drive", false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller.openDriveHomeRequest]);
  // M112: a reservation notification (or activity item) asked for 「予約」. M238: never as the rail's toggle (asked for
  // while 「予約」 was on screen, it went back to the conversation).
  const reservationsAsked = useRef(controller.openReservationsRequest);
  useEffect(() => {
    if (controller.openReservationsRequest === reservationsAsked.current) return;
    reservationsAsked.current = controller.openReservationsRequest;
    openView("reservations", false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller.openReservationsRequest]);
  // M170: an equipment notification (or activity row) asked for 「備品」 (the page itself goes to the loan or item).
  const lendingAsk = controller.openLendingRequest?.seq;
  const lendingAsked = useRef<number | undefined>(undefined);
  useEffect(() => {
    if (lendingAsk === undefined || lendingAsk === lendingAsked.current) return;
    lendingAsked.current = lendingAsk;
    openView("lending", false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lendingAsk]);
  useEffect(() => {
    const request = controller.openTaskRequest;
    if (!request) return;
    controller.openTaskRequest = null;
    const channel = request.channelId ? store.getChannel(request.channelId) : undefined;
    // L9: a DM's task has no board: over 「タスク」 like a personal one.
    if (channel?.isMember && !isDmChannel(channel)) openTasksTab(channel.id);
    else if (view !== "tasks") openView("tasks");
    void controller.loadTask(request.taskId).then((task) => { if (task) setTaskDialog(task); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller.openTaskRequest]);
  // M215 (docs/SIGN_IN.md §9.3): back from Google for 「ログイン方法」 (the browser build): the settings open at 「アカウント」
  // (the phone's 「自分」 tab pushes it: YouView takes the request).
  useEffect(() => {
    const section = controller.openSettingsRequest;
    if (!section) return;
    if (compact) {
      if (mobileTab !== "you") selectTabRef.current("you");
      return;
    }
    controller.openSettingsRequest = null;
    setSettingsSection(section);
    setDialog("settings");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller.openSettingsRequest]);

  /** M44: the comments of a canvas are its shared message's thread, beside the canvas (over it on a phone). */
  const openCanvasThread = (channelId: string, messageId: string) => {
    controller.clearMessageFocus();
    setPinsOpen(false);
    setThreadChannelId(channelId);
    setThreadId(messageId);
  };

  /**
   * M37, a phone: a conversation picked in 「移動・検索」 or ✏️ lands where it belongs (a DM on the DM tab, a channel on
   * the home tab), as a notification does.
   */
  const openLanded = (id: string, options: { focusComposer?: boolean } = {}) => {
    controller.clearMessageFocus();
    controller.setEditing(null);
    setHomeOverlay(null);
    focusComposer.current = !!options.focusComposer;
    land(id, null);
  };

  const openSaved = () => {
    controller.clearMessageFocus();
    controller.setEditing(null);
    setThreadId(null);
    setThreadChannelId(null);
    setSearchOpen(false);
    setBackToSearch(false);
    setPinsOpen(false);
    resetConversation();
    setPane("main");
    setView((v) => (v === "saved" && !compactRef.current ? "channel" : "saved"));
  };

  /** A card in the pins pane / saved view (or a phone's pins / files tab): show the message in its conversation. */
  const revealFromList = (message: MessageOut) => {
    revealing.current = message.id;
    void controller.revealMessage(message).then((ok) => {
      revealing.current = null;
      if (!ok) return;
      if (compactRef.current) setPane("main"); // from the activity tab's mentions (M34): onto that tab's screens
      setView("channel");
      setSearchOpen(false);
      setBackToSearch(false);
      setPinsOpen(false);
      resetConversation();
      setCurrentId(message.channel_id);
      setThreadChannelId(message.channel_id);
      setThreadId(message.parent_id ?? null);
    });
  };

  /**
   * A live result under the search box (or in a phone's 「移動・検索」): the message in its conversation, as a result of
   * the results page opens, without 「検索結果に戻る」 (no results page was shown). The words go to the recent searches.
   */
  const openLiveResult = (message: MessageOut, other: ChannelOut | undefined, q: string) => {
    // A channel I have not joined opens as its preview (M27): the store learns of it first.
    if (other && !store.getChannel(message.channel_id)) store.upsertChannel(other, { isMember: false });
    if (q) setRecent(pushRecent(recentStorageKey, { ...EMPTY_SEARCH, q }));
    if (!compactRef.current) return revealFromList(message);
    revealing.current = message.id;
    void controller.revealMessage(message).then((ok) => {
      revealing.current = null;
      if (!ok) return;
      setHomeOverlay(null);
      land(message.channel_id, message.parent_id ?? null);
    });
  };

  /** M16b: run a search from the box; the results take the centre column. */
  const runSearch = (params: SearchParams) => {
    controller.clearMessageFocus();
    controller.setEditing(null);
    searchSnapshot.current = null;
    setRecent(pushRecent(recentStorageKey, params));
    setSearch(params);
    setThreadId(null);
    setThreadChannelId(null);
    setPinsOpen(false);
    resetConversation();
    setBackToSearch(false);
    setView("search");
    setPane("main");
  };

  /** A result: its conversation (or thread) around the message, with 「検索結果に戻る」. */
  const openSearchResult = (message: MessageOut) => {
    revealing.current = message.id;
    void controller.revealMessage(message).then((ok) => {
      revealing.current = null;
      if (!ok) return;
      // A phone: on the result's tab (M34 (7)); the search stays on the home tab's screens.
      if (compactRef.current) {
        land(message.channel_id, message.parent_id ?? null, { backToSearch: true, search, searchTab, results: searchSnapshot.current });
        return;
      }
      setView("channel");
      setPinsOpen(false);
      resetConversation();
      setCurrentId(message.channel_id);
      setThreadChannelId(message.channel_id);
      setThreadId(message.parent_id ?? null);
      setBackToSearch(true);
    });
  };

  const openFiles = (channelId: string | null) => {
    controller.clearMessageFocus();
    controller.setEditing(null);
    setThreadId(null);
    setThreadChannelId(null);
    setSearchOpen(false);
    setBackToSearch(false);
    setPinsOpen(false);
    resetConversation();
    setFilesChannelId(channelId);
    setView("files");
    setPane("main");
  };

  /** `toggle`: pressing the open page's item again goes back to the conversation (not for a notification's request). */
  const openView = (next: "activity" | "drafts" | "reminders" | "canvases" | "calendar" | "tasks" | "deadlines" | "times" | "reservations" | "lending" | "docs" | "attendance" | "actions" | "drive" | "ai-jobs" | "related", toggle = true) => {
    controller.clearMessageFocus();
    controller.setEditing(null);
    setThreadId(null);
    setThreadChannelId(null);
    setSearchOpen(false);
    setBackToSearch(false);
    setPinsOpen(false);
    resetConversation();
    setPane("main");
    setView((v) => (v === next && toggle && !compactRef.current ? "channel" : next));
  };

  /**
   * 「ドライブ」 at a folder asked for (a `/d/` link or card, a search result's 「ドライブで表示」). M238: the folder is
   * the screen's at once. Before, the folder left there earlier was on screen for one commit, a back / forward entry of
   * its own (Back from the asked folder went to it, and Back needed a second press to leave the drive); and asked for
   * while 「ドライブ」 was on screen, the rail's toggle went back to the conversation instead.
   */
  const openDriveAt = (target: Parameters<typeof showInDrive>[0]) => {
    showInDrive(target);
    setDrivePlace({ locationId: target.locationId, folderId: target.folderId, trash: false });
    openView("drive", false);
  };

  /**
   * 2026-10-28 (CALENDAR.md §7): the workspace calendar showing one channel (its ⋯ 「このチャンネルの予定」, which took the
   * place of the channel's 「予定」 tab): filtered to it, and 「予定を追加」 starts in its calendar. `n` remounts the view
   * for each request; the rail's 「カレンダー」 opens it unfiltered.
   */
  const [calendarRequest, setCalendarRequest] = useState<{ channelId: string; n: number } | null>(null);
  const openChannelCalendar = (channelId: string) => {
    setDetailsOpen(false);
    setCalendarRequest((previous) => ({ channelId, n: (previous?.n ?? 0) + 1 }));
    openView("calendar", false);
  };
  const openCalendar = () => {
    setCalendarRequest(null);
    openView("calendar");
  };

  const openThreads = () => {
    controller.clearMessageFocus();
    controller.setEditing(null);
    setThreadId(null);
    setThreadChannelId(null);
    setSearchOpen(false);
    setBackToSearch(false);
    resetConversation();
    setPane("main");
    setView((v) => (v === "threads" && !compactRef.current ? "channel" : "threads"));
  };

  /**
   * 2026-12-21 (MOBILE_UI.md §37): a place's link pressed in a message or opened in the browser (`<server>/<key>`): the
   * place as its item opens it, never as the item's toggle (asked for while on screen, it stays). False when the place is
   * not here: turned off in the workspace, AI off, a guest, no Times of my own.
   */
  const openPlace = (key: string): boolean => {
    const views = ["drafts", "reminders", "canvases", "tasks", "deadlines", "drive"] as const;
    switch (key) {
      case "dms":
        if (compact) selectTab("dm");
        else {
          setSidebarMode("dms");
          if (sidebarFolded) toggleSidebar();
        }
        return true;
      case "threads":
        if (view !== "threads") openThreads();
        return true;
      case "saved":
        if (view !== "saved") openSaved();
        return true;
      case "activity":
        if (compact) selectTab("activity");
        else openView("activity", false);
        return true;
      case "files":
        openFiles(null);
        return true;
      case "calendar":
        setCalendarRequest(null);
        openView("calendar", false);
        return true;
      case "docs":
        if (!engine?.wiki?.available) return false;
        openView("docs", false);
        return true;
      case "reservations":
        if (!store.reservationPools) return false;
        openView("reservations", false);
        return true;
      case "lending":
        if (!store.lending) return false;
        openView("lending", false);
        return true;
      case "attendance":
        if (!store.attendance) return false;
        openView("attendance", false);
        return true;
      case "actions":
        if (!pressable(store.actions).length) return false;
        openView("actions", false);
        return true;
      case "ai-jobs":
      case "related":
        if (!store.aiStatus?.available || controller.isGuest) return false;
        openView(key, false);
        return true;
      case "times-feed":
        if (!channels.some((channel) => !!channel.times_owner_id)) return false;
        openView("times", false);
        return true;
      case "my-times": {
        const mine = channels.find((channel) => channel.isMember && !!channel.times_owner_id && channel.times_owner_id === store.me?.id);
        if (!mine) return false;
        open(mine.id);
        return true;
      }
      default:
        if (!(views as readonly string[]).includes(key)) return false;
        openView(key as (typeof views)[number], false);
        return true;
    }
  };
  const placeAsked = useRef(controller.openPlaceRequest?.n ?? 0);
  useEffect(() => {
    const request = controller.openPlaceRequest;
    if (!request || request.n === placeAsked.current) return;
    placeAsked.current = request.n;
    if (!openPlace(request.key)) controller.setNotice(t("places.linkUnavailable", { name: placeName(request.key) }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller.openPlaceRequest]);

  /** L8: 「N 件の返信」 or 「スレッドで返信」 on a row of the Times feed: its thread beside the feed (over it on a phone). */
  const openFeedThread = (channelId: string, parentId: string) => {
    controller.clearMessageFocus();
    controller.setEditing(null);
    setThreadChannelId(channelId);
    setThreadId(parentId);
  };

  /** L8: 「自分の times を作る」 (from the feed's header too): made on the server, then it opens. */
  const createTimes = () => void controller.ensureTimes().then((id) => { if (id) open(id); });

  /**
   * A reply under a threads-list card (THREADS.md §5): its thread opens at once and lands on the reply when the focus comes
   * (the thread pane scrolls to and marks the focused reply). The view stays where it is: the focus effect above leaves a
   * focus marked here alone.
   */
  const landOnReply = (reply: MessageState | undefined) => {
    if (!reply || reply.seq === null) return;
    threadListFocus.current = reply.id;
    // M238: dropped (the reader moved on while it loaded): no mark left for a later link to that reply to trip on.
    void controller.revealMessage(reply as MessageOut).then((ok) => {
      if (!ok && threadListFocus.current === reply.id) threadListFocus.current = null;
    });
  };

  const openThreadEntry = (entry: ThreadEntry, reply?: MessageState) => {
    controller.clearMessageFocus();
    setThreadChannelId(entry.state.channel_id);
    setThreadId(entry.parent.id);
    landOnReply(reply);
  };

  /** M34: a thread row of the activity tab: the thread goes over that tab's root. */
  const openActivityThread = (entry: ThreadEntry, reply?: MessageState) => {
    controller.clearMessageFocus();
    controller.setEditing(null);
    resetConversation();
    setPinsOpen(false);
    setBackToSearch(false);
    setView("threads");
    setThreadChannelId(entry.state.channel_id);
    setThreadId(entry.parent.id);
    setPane("main");
    landOnReply(reply);
  };

  /**
   * M39, a row of the activity: its message, revealed in its conversation (a reply: in its thread). On a phone a reply's
   * thread goes over the activity tab's root, as a thread row of stage A did; anything else opens its conversation on
   * that tab's screens.
   */
  const openActivityItem = (item: ActivityItem) => {
    // M112: a reservation notice opens 「予約」.
    if (item.reservation) {
      openView("reservations");
      return;
    }
    // M170: an equipment notice opens 「備品」 at its loan, else its item, else (the keepers' summary) the overdue list.
    if (item.lending) {
      controller.requestOpenLending({ itemId: item.lending.lending_item_id, loanId: item.lending.loan_id });
      return;
    }
    // M121: a page mention or a page shared with me opens the page; M226: a comment, at its thread.
    if (item.page) {
      if (item.kind === "page_comment" && item.page.thread_id) controller.openCommentRequest = { pageId: item.page.page_id.toLowerCase(), threadId: item.page.thread_id };
      openDocsPage(item.page.page_id);
      return;
    }
    // M76: a canvas mention opens the canvas (as its notification does).
    if (item.canvas) {
      openCanvas(item.canvas.channel_id, item.canvas.canvas_id);
      return;
    }
    const message = item.message;
    if (!message) return;
    if (!compactRef.current || !message.parent_id) {
      revealFromList(message);
      return;
    }
    const parentId = message.parent_id;
    revealing.current = message.id;
    void controller.revealMessage(message).then((ok) => {
      revealing.current = null;
      if (!ok) return;
      controller.setEditing(null);
      resetConversation();
      setPinsOpen(false);
      setBackToSearch(false);
      setSearchOpen(false);
      setView("threads");
      setThreadChannelId(message.channel_id);
      setThreadId(parentId);
      setPane("main");
    });
  };

  /** The thread's ← / ✕ / Esc: back to what is under it (on a phone's activity tab, its root). */
  const closeThread = () => {
    const s = state.current;
    if (s.compact && s.mobileTab === "activity" && s.view === "threads") {
      setThreadId(null);
      setThreadChannelId(null);
      setView("channel");
      setPane("list");
    } else setThreadId(null);
  };

  // M67: back / forward between places (a conversation or a centre view), the wide layout only. The place on screen is
  // recorded whatever opened it (the sidebar, ⌘K, a permalink, Alt+↑↓, a search result); a restored entry is the same
  // place again, so recording it adds nothing. A phone's layout has its own back (the bottom tabs' stacks, and the
  // browser's history on the web) and records nothing here.
  const [places, setPlaces] = useState<PlaceHistory<Focus>>(emptyHistory);
  const livePlace = placeOf(navigation, focus, compact, { docsPageId, canvasId });
  const livePlaceRef = useRef(livePlace);
  livePlaceRef.current = livePlace;
  const livePlaceKey = livePlace ? liveKey(livePlace) : null;
  const livePlaceKeyRef = useRef(livePlaceKey);
  livePlaceKeyRef.current = livePlaceKey;
  /** The place recorded last (M238: a thread closed is told from a step by it). */
  const recordedPlace = useRef<Place<Focus> | null>(null);
  useEffect(() => {
    const place = livePlaceRef.current;
    const before = recordedPlace.current;
    recordedPlace.current = place;
    // On the web, a place the browser's Back / Forward restored moves the in-app history to its entry (else C → D → E,
    // browser Back to D, made C, D, E, D: the in-app Forward was off and Back went to E). Tauri has no such restore.
    const restored = browserRestored.current !== null && browserRestored.current === livePlaceKey;
    browserRestored.current = null;
    if (!place) return;
    // M238: the thread beside the same screen closed (✕, Esc, its ←): no step (placeHistory's `dismiss`).
    const closed = !!before && placeThread(before) !== null && placeThread(place) === null && centreKey(before) === centreKey(place);
    setPlaces((history) => (restored ? restore(history, place) : closed ? dismiss(history, place) : visit(history, place)));
  }, [livePlaceKey]);
  /**
   * M238: back / forward to another entry of the conversation on screen whose reveal differs (the reveal gone, or
   * another one): the timeline stays mounted, so it is asked to come back to where it was left (M75) instead of landing
   * on the first unread row or the newest.
   */
  const requestConversationRestore = (channelId: string, next: Focus | null) => {
    const now = controller.messageFocus?.channelId === channelId ? controller.messageFocus : null;
    const then = next?.channelId === channelId ? next : null;
    if (focusRequest(now) !== focusRequest(then)) scrollMemoryFor(controller.activeServer ?? "").request(conversationScrollKey(channelId));
  };
  /** A conversation can be shown again while it is in the store and readable (mine, or a public one to preview). */
  const placeAvailable = (place: Place<Focus>): boolean => {
    const readable = (id: string) => {
      const channel = store.getChannel(id);
      return !!channel && (channel.isMember || (channel.type === "public" && !controller.isGuest));
    };
    if (place.kind === "channel") return readable(place.channelId);
    return place.view !== "files" || !place.filesChannelId || readable(place.filesChannelId);
  };
  /**
   * A place back on screen. Another conversation or view shows as a plain open does (a conversation where it was left
   * (M75), or at the message it was revealed at); M238: its thread, its tab and canvas, its Docs page come back with it.
   * Another entry of the screen already on (the same conversation or view, only its thread, tab or reveal differing)
   * changes just that: the conversation is not opened again (that reset its tab and landed it anew).
   */
  const showPlace = (place: Place<Focus>) => {
    const live = livePlaceRef.current;
    // M75: a list (or a Docs page, a canvas) that comes on screen again returns to where it was scrolled to; one that
    // stays on screen is left alone (asked for anyway, a later open from the sidebar would have taken it).
    const scrollKey = centreScrollKey(place);
    restoreView.current = scrollKey !== null && scrollKey !== centreScrollKey(live) ? scrollKey : null;
    setSearchOpen(false);
    setSwitcher(false);
    if (place.kind === "channel") {
      const focus = place.focus;
      if (live?.kind === "channel" && live.channelId === place.channelId) {
        requestConversationRestore(place.channelId, focus);
        restoredFocus.current = focus;
        if (focus) controller.messageFocus = focus;
        else if (controller.messageFocus) controller.clearMessageFocus();
        controller.setEditing(null);
        setDetailsOpen(false);
        setTab(place.tab ?? "messages");
      } else {
        open(place.channelId);
        if (focus) {
          restoredFocus.current = focus;
          controller.messageFocus = focus;
        }
        if (place.tab) setTab(place.tab);
      }
      if (place.tab === "canvas" && place.canvasId) setCanvasChoice((choice) => ({ ...choice, [place.channelId]: place.canvasId ?? null }));
      if (place.thread) setPinsOpen(false);
      setThreadChannelId(place.thread ? place.channelId : null);
      setThreadId(place.thread ?? null);
      return;
    }
    const sameView = live?.kind === "view" && centreKey(live) === centreKey(place);
    if (!sameView) {
      controller.clearMessageFocus();
      controller.setEditing(null);
      setBackToSearch(false);
      setPinsOpen(false);
      resetConversation();
      setPane("main");
      if (place.view === "search") {
        searchSnapshot.current = null;
        setSearch(place.search);
      }
      if (place.view === "files") setFilesChannelId(place.filesChannelId);
      if (place.view === "drive" && place.drive) setDrivePlace(place.drive);
      if (place.view === "docs") setDocsPageId(place.docsPageId ?? null);
      setView(place.view);
    }
    setThreadChannelId(place.thread?.channelId ?? null);
    setThreadId(place.thread?.parentId ?? null);
  };
  // M75: a centre view's list position, recorded while it is on screen (the wide layout) and put back when back /
  // forward returns to it (opened from the sidebar, it starts at its top). A conversation keeps its own (Timeline).
  // M238: a Docs page and a canvas too.
  const viewRoot = useRef<HTMLDivElement>(null);
  const viewScrollKey = centreScrollKey(livePlace);
  useViewScrollMemory(viewRoot, scrollMemoryFor(controller.activeServer ?? ""), viewScrollKey, () => {
    const asked = restoreView.current !== null && restoreView.current === viewScrollKey;
    restoreView.current = null;
    return asked;
  });
  const canGoBack = !compact && canGo(places, -1, placeAvailable);
  const canGoForward = !compact && canGo(places, 1, placeAvailable);
  const goHistory = (step: -1 | 1) => {
    const moved = go(places, step, placeAvailable);
    if (!moved) return;
    setPlaces(moved.history);
    showPlace(moved.place);
  };
  const goHistoryRef = useRef(goHistory);
  goHistoryRef.current = goHistory;
  const selectTabRef = useRef(selectTab);
  selectTabRef.current = selectTab;
  const historyLabels = historyShortcutLabels();

  // --- MOBILE_UI.md §19: tabs (the wide layout) ---------------------------------------------------------------------
  // The active tab is this screen's live state; the others are snapshots. Only the active tab's conversation is the
  // engine's open one (engineChannelId above), so a background tab marks nothing read and sends no typing or viewing.
  const tabsOn = controller.useTabs && !compact;
  const showDeskTabs = tabsOn && deck.tabs.length >= 2;
  const wiki = engine?.wiki ?? null;
  const liveTarget: TabTarget = {
    view, currentId, threadId, threadChannelId, docsPageId, filesChannelId, tab, search: view === "search" || backToSearch ? search : null,
    drive: view === "drive" && drivePlace ? { locationId: drivePlace.locationId, folderId: drivePlace.folderId } : null,
  };
  const deckRef = useRef(deck);
  deckRef.current = deck;
  const liveSnapshot = (): TabSnapshot => ({ nav: currentNav(), docsPageId, places, focus: controller.messageFocus });
  /** A tab's screen back on: its view, thread pane, Docs page and history; its lists come back where they were scrolled to. */
  const applySnapshot = (snapshot: TabSnapshot) => {
    const place = placeOf(snapshot.nav, snapshot.focus, false, { docsPageId: snapshot.docsPageId, canvasId: snapshot.nav.currentId ? (canvasChoice[snapshot.nav.currentId] ?? null) : null });
    restoreView.current = centreScrollKey(place);
    restoredFocus.current = snapshot.focus;
    controller.messageFocus = snapshot.focus;
    controller.setEditing(null);
    applyNav(snapshot.nav);
    setDocsPageId(snapshot.docsPageId);
    setPlaces(snapshot.places);
  };
  const switchTab = (id: string) => {
    const current = deckRef.current;
    const next = current.tabs.find((entry) => entry.id === id);
    if (!next?.saved || id === current.active) return;
    const live = liveSnapshot();
    const snapshot = next.saved;
    const updated = { active: id, tabs: current.tabs.map((entry) => (entry.id === current.active ? { ...entry, saved: live, target: liveTarget } : entry.id === id ? { ...entry, saved: null } : entry)) };
    deckRef.current = updated;
    setDeck(updated);
    applySnapshot(snapshot);
  };
  /** The browser's Back / Forward to an entry of another open tab: that tab becomes active (its screen comes from the entry). */
  const adoptTab = (id: string | undefined) => {
    const current = deckRef.current;
    const next = current.tabs.find((entry) => entry.id === id);
    if (!id || !next?.saved || id === current.active) return;
    const live = liveSnapshot();
    setPlaces(next.saved.places);
    setDocsPageId(next.saved.docsPageId);
    const updated = { active: id, tabs: current.tabs.map((entry) => (entry.id === current.active ? { ...entry, saved: live, target: liveTarget } : entry.id === id ? { ...entry, saved: null } : entry)) };
    deckRef.current = updated;
    setDeck(updated);
  };
  /** `target` in a new tab right of the active one: behind it (a middle click, ⌘⇧-click) or in front (the menus, ⌘-click, ⌘T's pick). */
  const openInNewTab = (target: TabTarget, foreground = false) => {
    const current = deckRef.current;
    if (current.tabs.length >= MAX_TABS) {
      controller.setNotice(t("tabs.tooMany", { max: MAX_TABS }));
      return;
    }
    const tab: Tab<TabSnapshot> = { id: newTabId(), target, saved: snapshotFor(target) };
    if (!foreground) {
      const updated = { ...current, tabs: insertTab(current.tabs, current.active, tab) };
      deckRef.current = updated;
      setDeck(updated);
      return;
    }
    const live = liveSnapshot();
    const tabs = current.tabs.map((entry) => (entry.id === current.active ? { ...entry, saved: live, target: liveTarget } : entry));
    const updated = { active: tab.id, tabs: insertTab(tabs, current.active, { ...tab, saved: null }) };
    deckRef.current = updated;
    setDeck(updated);
    applySnapshot(tab.saved!);
  };
  const closeTab = (id: string) => {
    const current = deckRef.current;
    if (current.tabs.length < 2 || !current.tabs.some((entry) => entry.id === id)) return;
    if (id !== current.active) {
      const updated = { ...current, tabs: current.tabs.filter((entry) => entry.id !== id) };
      deckRef.current = updated;
      setDeck(updated);
      return;
    }
    const nextId = neighbourOf(current.tabs, id)!;
    const snapshot = current.tabs.find((entry) => entry.id === nextId)!.saved!;
    const updated = { active: nextId, tabs: current.tabs.filter((entry) => entry.id !== id).map((entry) => (entry.id === nextId ? { ...entry, saved: null } : entry)) };
    deckRef.current = updated;
    setDeck(updated);
    applySnapshot(snapshot);
  };
  const closeOtherTabs = (id: string) => {
    if (id !== deckRef.current.active) switchTab(id);
    const current = deckRef.current;
    const updated = { active: current.active, tabs: current.tabs.filter((entry) => entry.id === current.active) };
    deckRef.current = updated;
    setDeck(updated);
  };
  const reorderTab = (id: string, to: number) => {
    const updated = { ...deckRef.current, tabs: moveTab(deckRef.current.tabs, id, to) };
    deckRef.current = updated;
    setDeck(updated);
  };
  /**
   * ⌘T / ＋: 「移動・検索」 opens and only its pick becomes a new tab, in front (`pickInNewTab`); Esc or closing it
   * creates nothing.
   */
  const newTab = () => {
    if (deckRef.current.tabs.length >= MAX_TABS) {
      controller.setNotice(t("tabs.tooMany", { max: MAX_TABS }));
      return;
    }
    setSwitcherForTab(true);
    setSwitcher(true);
  };
  /** The switcher's pick after ⌘T / ＋: a conversation (or a canvas in its 「キャンバス」 tab) in a new tab, in front. */
  const pickInNewTab = (channelId: string, canvasId: string | null = null) => {
    setSwitcher(false);
    setSwitcherForTab(false);
    if (canvasId) setCanvasChoice((choice) => ({ ...choice, [channelId]: canvasId }));
    openInNewTab({ ...channelTarget(channelId), tab: canvasId ? "canvas" : "messages" }, true);
  };
  /** A key of the tabs (true: done, the key is taken). */
  const runTabCommand = (command: TabCommand): boolean => {
    const current = deckRef.current;
    if (command.kind === "new") {
      newTab();
      return true;
    }
    if (current.tabs.length < 2) return false;
    if (command.kind === "close") closeTab(current.active);
    else if (command.kind === "step") switchTab(stepTab(current.tabs, current.active, command.delta)!);
    else {
      const id = nthTab(current.tabs, command.digit);
      if (id) switchTab(id);
    }
    return true;
  };
  const tabsApi = useRef({ runTabCommand });
  tabsApi.current = { runTabCommand };
  const channelTarget = (id: string, threadParentId: string | null = null): TabTarget => ({ ...EMPTY_TARGET, currentId: id, threadId: threadParentId, threadChannelId: threadParentId ? id : null });
  /** A place of the rail or the sidebar (its key) as a tab's target; my Times is its conversation. */
  const placeTarget = (key: string): TabTarget | null => {
    if (key === "my-times") {
      const mine = channels.find((channel) => channel.isMember && !!channel.times_owner_id && channel.times_owner_id === store.me?.id);
      return mine ? channelTarget(mine.id) : null;
    }
    const placeView = key === "times-feed" ? "times" : key;
    if (!(CENTRE_VIEWS as readonly string[]).includes(placeView) || placeView === "channel" || placeView === "search") return null;
    return { ...EMPTY_TARGET, view: placeView, currentId };
  };
  const openConversationInNewTab = tabsOn ? (id: string, foreground: boolean) => openInNewTab(channelTarget(id), foreground) : undefined;
  const openPlaceInNewTab = tabsOn ? (key: string, foreground: boolean) => { const target = placeTarget(key); if (target) openInNewTab(target, foreground); } : undefined;
  const openThreadInNewTab = tabsOn ? (entry: ThreadEntry, foreground: boolean) => openInNewTab(channelTarget(entry.state.channel_id, entry.parent.id), foreground) : undefined;
  // A phone-width web page has no tabs, but a page has a URL of its own (/p/<id>): the browser's own new tab.
  const openPageInNewTab = tabsOn
    ? (pageId: string, foreground: boolean) => openInNewTab({ ...EMPTY_TARGET, view: "docs", docsPageId: pageId, currentId }, foreground)
    : compact && isWeb()
      ? (pageId: string) => void window.open(`${window.location.origin}/p/${pageId}`, "_blank", "noopener")
      : undefined;

  // 「タブを使う」 turned off: only the tab on screen stays.
  useEffect(() => {
    if (controller.useTabs || deck.tabs.length < 2) return;
    setDeck((current) => ({ active: current.active, tabs: current.tabs.filter((entry) => entry.id === current.active) }));
  }, [controller.useTabs, deck.tabs.length]);
  // A background tab whose conversation or page is gone (left, removed, deleted, in the trash) closes.
  const goneTabs = deck.tabs.filter((entry) => entry.id !== deck.active && !checkTabTarget(entry.target, controller, wiki)).map((entry) => entry.id).join(",");
  useEffect(() => {
    if (!goneTabs) return;
    const gone = new Set(goneTabs.split(","));
    setDeck((current) => ({ ...current, tabs: current.tabs.filter((entry) => !gone.has(entry.id)) }));
  }, [goneTabs]);
  // This device's tabs, kept for the next start (MOBILE_UI.md §19.4; ids only). A phone-width page leaves them alone.
  const storedTabs = JSON.stringify({ tabs: deck.tabs.map((entry) => ({ id: entry.id, target: entry.id === deck.active ? liveTarget : entry.target })), active: deck.active });
  useEffect(() => {
    if (compact || !tabsKey || pendingRestore.current) return;
    writeStoredTabs(tabsKey, JSON.parse(storedTabs) as Parameters<typeof writeStoredTabs>[1]);
  }, [storedTabs, tabsKey, compact]);
  // The browser's start: the stored tabs once the bootstrap filled the store, the active one's screen on. A page opened
  // at a link (/m/, /c/, /p/) keeps the link's screen on, as one more tab after them.
  useEffect(() => {
    if (!pendingRestore.current || !storeReady) return;
    pendingRestore.current = false;
    const fromLink = controller.openedAtLink;
    // 2026-12-11: 「タブを使う」 off brings back the screen that was on, alone (not over a link's screen).
    if (!controller.useTabs && fromLink) return;
    const checked = restoreTabs(readStoredTabs(tabsKey), (target) => checkTabTarget(target, controller, wiki));
    const restored = controller.useTabs ? checked : activeOnly(checked);
    if (!restored || compact) return;
    const tabs: Tab<TabSnapshot>[] = restored.tabs.map((entry) => ({ id: entry.id, target: entry.target, saved: !fromLink && entry.id === restored.active ? null : snapshotFor(entry.target) }));
    if (fromLink) tabs.push({ id: deckRef.current.active, target: liveTarget, saved: null });
    const updated = { active: fromLink ? deckRef.current.active : restored.active, tabs: tabs.slice(-MAX_TABS) };
    deckRef.current = updated;
    setDeck(updated);
    if (!fromLink) applySnapshot(snapshotFor(restored.tabs.find((entry) => entry.id === restored.active)!.target));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [storeReady]);
  // The desktop app: a middle click never opens a window of the webview (a link) or scrolls by itself.
  useEffect(() => {
    if (isWeb()) return;
    const down = (event: MouseEvent) => {
      if (event.button === 1) event.preventDefault();
    };
    const aux = (event: MouseEvent) => {
      if (event.button === 1) event.preventDefault();
    };
    window.addEventListener("mousedown", down, true);
    window.addEventListener("auxclick", aux, true);
    return () => {
      window.removeEventListener("mousedown", down, true);
      window.removeEventListener("auxclick", aux, true);
    };
  }, []);
  /** A tab's name, icon and (in the background) unread badge, as the sidebar and the rail show them. */
  const tabItem = (entry: Tab<TabSnapshot>): TabItem => {
    const active = entry.id === deck.active;
    const target = active ? liveTarget : entry.target;
    const meId = store.me?.id ?? null;
    const count = (n: number) => (n > 99 ? "99+" : String(n));
    const viewItem = (label: string, Icon: typeof Bell, badge: TabItem["badge"] = null): TabItem => ({ id: entry.id, label, icon: <Icon />, badge: active ? null : badge });
    switch (target.view) {
      case "channel": {
        const channel = target.currentId ? store.getChannel(target.currentId) : undefined;
        if (!channel) return viewItem("…", Hash);
        const other = isDmChannel(channel) ? ((channel.dm_user_ids ?? []).find((id) => id !== meId) ?? meId) : null;
        const icon = other ? <Avatar id={other} name={store.users.get(other)?.display_name ?? "?"} size={16} className="rounded text-[8px]" /> : channel.type === "private" ? <Lock /> : isDmChannel(channel) ? <AtSign /> : <Hash />;
        const badge = badgeCount(channel);
        const unread = !active && channel.isMember && hasUnread(channel, meId);
        return { id: entry.id, label: channelTitle(channel, controller).replace(/^#/, ""), icon, badge: unread ? (badge > 0 ? { text: count(badge), tone: "danger" } : { text: null, tone: "neutral" }) : null };
      }
      case "threads": {
        const summary = store.threadSummary;
        return viewItem(t("nav.threads"), MessagesSquare, summary.unread_count > 0 ? { text: count(summary.unread_count), tone: summary.mention_count > 0 ? "danger" : "neutral" } : null);
      }
      case "activity": {
        const activity = activityBadge(store.channels.values(), store.threadSummary, store.activity);
        return viewItem(store.activity ? t("nav.activity") : t("nav.mentions"), store.activity ? Bell : AtSign, store.activity && activity.count > 0 ? { text: count(activity.count), tone: activity.mention ? "danger" : "neutral" } : null);
      }
      case "saved": return viewItem(t("nav.saved"), Bookmark);
      case "drafts": return viewItem(t("nav.drafts"), FileText);
      case "files": return viewItem(t("nav.files"), Files);
      case "drive": return viewItem(t("nav.drive"), HardDrive);
      case "reminders": return viewItem(t("nav.reminders"), AlarmClock);
      case "search": return viewItem(target.search?.q ? t("tabs.search", { q: target.search.q }) : t("tabs.searchEmpty"), Search);
      case "canvases": return viewItem(t("nav.canvases"), NotebookText);
      case "calendar": return viewItem(t("nav.calendar"), CalendarDays);
      case "tasks": return viewItem(t("nav.tasks"), ListTodo);
      case "deadlines": return viewItem(t("nav.deadlines"), Timer);
      case "times": return viewItem(t("sidebar.timesFeed"), Newspaper);
      case "reservations": return viewItem(t("nav.reservations"), Ticket);
      case "lending": return viewItem(t("nav.lending"), Package);
      case "attendance": return viewItem(t("nav.attendance"), DoorOpen);
      case "actions": return viewItem(t("nav.actions"), Zap);
      case "ai-jobs": return viewItem(t("nav.aiJobs"), Sparkles);
      case "related": return viewItem(t("nav.related"), GraduationCap);
      case "docs": {
        const page = target.docsPageId ? wiki?.page(target.docsPageId) : undefined;
        return viewItem(target.docsPageId ? pageTitle(page, t("docs.untitled")) : t("nav.docs"), BookOpen);
      }
      default: return viewItem("…", Hash);
    }
  };
  const tabKeys = tabKeyLabels(isMacPlatform(), isWeb());

  const toggleUnreadOnly = () => {
    setUnreadOnly((value) => {
      try {
        localStorage.setItem(UNREAD_ONLY_KEY, value ? "0" : "1");
      } catch {
        /* per-viewer convenience only */
      }
      return !value;
    });
  };

  useEffect(() => {
    const navigationOrder = () => {
      const all = [...controller.store.channels.values()];
      const store = controller.store;
      const sections = sectionChannels(all, { favorites: store.favorites, sections: store.sidebarSections, defaults: store.sidebarDefaults, meId: store.me?.id ?? null, title: (c) => channelTitle(c, controller), dmPins: store.dmPins, closedDms: store.closedDms });
      return [...sections.favorites, ...sections.custom.flatMap((group) => group.channels), ...sections.channels, ...sections.times, ...sections.dms];
    };
    const onKey = (event: KeyboardEvent) => {
      // An open menu or popover (Radix) has already used this Esc to close itself.
      if (event.key === "Escape" && event.defaultPrevented) return;
      // Esc during an IME conversion cancels the conversion only (the search box stays open, nothing is marked read).
      if (event.key === "Escape" && isImeKeyEvent(event)) return;
      const mod = event.metaKey || event.ctrlKey;
      const key = event.key.toLowerCase();
      const s = state.current;
      // A dialog or the switcher on top has the keyboard: the shortcuts that open or move things would act under it
      // (the search box under a modal, a channel switched behind the settings). Esc and ⌘/ still work there.
      const covered = !!s.dialog || s.switcher || !!s.homeOverlay;
      // MOBILE_UI.md §19: the tab keys (⌘T, ⌘W, ⌘⇧[ / ], Ctrl+Tab, ⌘1–⌘9; Alt on the web). With one tab ⌘W, ⌘1–9
      // and the switching keys are left alone (the window's ⌘W, the workspaces' ⌘1–9). Under a dialog they do nothing.
      const command = s.tabsOn ? tabCommand(event, isMacPlatform(), isWeb()) : null;
      if (command) {
        if (covered) {
          if (command.kind === "new" || deckRef.current.tabs.length >= 2) {
            event.preventDefault();
            return;
          }
        } else if (tabsApi.current.runTabCommand(command)) {
          event.preventDefault();
          return;
        }
      }
      // M67: back / forward, the wide layout only (a phone-width web page leaves ⌘[ / Alt+← to the browser, whose
      // history is that layout's back). Kept from the browser under a dialog too, where they do nothing.
      const step = s.compact ? null : historyStep(event);
      if (step !== null) {
        event.preventDefault();
        if (!covered) goHistoryRef.current(step);
        return;
      }
      if (event.key === "F6" && !mod && !event.altKey && !covered && !s.searchOpen) {
        if (focusChatRegion(event.shiftKey)) event.preventDefault();
      } else if (mod && !event.shiftKey && (event.altKey ? /^Digit[1-9]$/.test(event.code ?? "") : /^[1-9]$/.test(event.key)) && controller.multiWorkspace) {
        // M16c: ⌘1 … ⌘9 open the n-th workspace of the rail (Slack). With two tabs or more those are the tabs'
        // (MOBILE_UI.md §19.3), and ⌘⌥1 … ⌘⌥9 (Ctrl+Alt) always open the workspaces.
        event.preventDefault();
        controller.switchToIndex(Number(event.altKey ? event.code.slice(5) : event.key) - 1);
      } else if (mod && !event.shiftKey && key === "k" && !covered) {
        event.preventDefault();
        setSwitcherForTab(false);
        setSwitcher(true);
      } else if (mod && event.shiftKey && key === "k" && !covered) {
        event.preventDefault();
        setDialog("dm");
      } else if (mod && !event.shiftKey && key === "f" && !covered) {
        event.preventDefault();
        // A phone has no search box: 「移動・検索」 is the way in (M37).
        if (s.compact) setHomeOverlay("jump");
        else setSearchOpen(true);
      } else if (mod && event.shiftKey && key === "t" && !covered) {
        event.preventDefault();
        openThreads();
      } else if (mod && event.shiftKey && key === "e" && !covered) {
        event.preventDefault();
        setDialog("browse");
      } else if (mod && event.shiftKey && key === "l" && !covered) {
        event.preventDefault();
        document.querySelector<HTMLElement>(".composer [data-composer-input]")?.focus();
      } else if (mod && key === "/") {
        event.preventDefault();
        setDialog((d) => (d === "shortcuts" ? null : "shortcuts"));
      } else if (event.altKey && (event.key === "ArrowUp" || event.key === "ArrowDown") && !covered) {
        event.preventDefault();
        const next = stepChannel(navigationOrder(), s.currentId, event.key === "ArrowDown" ? 1 : -1, { unreadOnly: event.shiftKey, meId: controller.store.me?.id ?? null });
        if (next) open(next.id);
      } else if (event.key === "Escape") {
        if (s.switcher) setSwitcher(false);
        else if (s.dialog) setDialog(null);
        else if (s.homeOverlay) setHomeOverlay(null);
        else if (s.searchOpen) setSearchOpen(false);
        else if (s.detailsOpen) setDetailsOpen(false);
        else if (s.pinsOpen) setPinsOpen(false);
        else if (s.threadId) closeThread();
        else if (controller.editing) controller.setEditing(null);
        else if (s.tab !== "messages") setTab("messages");
        else if (s.view !== "channel") setView("channel");
        else if (s.currentId) {
          // Nothing to close: Esc marks the open conversation read (Mattermost).
          const channel = controller.store.getChannel(s.currentId);
          // Anything unread, also quiet (M24) or muted rows without a mention.
          if (channel && channel.unreadCount > 0) controller.engine?.markRead(channel.id, channel.lastSeq, { force: true });
        }
      }
    };
    const onSwitch = () => {
      setSwitcherForTab(false);
      setSwitcher(true);
    };
    // Profile cards (UserPopover) ask the screen to open a DM or the status editor.
    const onOpenChannel = (event: Event) => open(String((event as CustomEvent<string>).detail));
    const onOpenStatus = () => setDialog("status");
    const onOpenProfile = () => {
      if (state.current.compact) selectTabRef.current("you");
      else {
        setSettingsSection("profile");
        setDialog("settings");
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("chikuwa:quick-switch", onSwitch);
    window.addEventListener("chikuwa:open-channel", onOpenChannel);
    window.addEventListener("chikuwa:open-status", onOpenStatus);
    window.addEventListener("chikuwa:open-profile", onOpenProfile);
    // M67: the mouse's back / forward buttons in the desktop app (a browser makes them its own Back / Forward, which the
    // web build's history entries already follow).
    const onMouse = (event: MouseEvent) => {
      const step = mouseHistoryStep(event.button);
      const s = state.current;
      if (step === null || s.compact) return;
      event.preventDefault();
      if (!s.dialog && !s.switcher && !s.homeOverlay) goHistoryRef.current(step);
    };
    if (!isWeb()) window.addEventListener("mouseup", onMouse);
    return () => {
      window.removeEventListener("mouseup", onMouse);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("chikuwa:quick-switch", onSwitch);
      window.removeEventListener("chikuwa:open-channel", onOpenChannel);
      window.removeEventListener("chikuwa:open-status", onOpenStatus);
      window.removeEventListener("chikuwa:open-profile", onOpenProfile);
    };
  }, [controller]);

  /** 「#name に参加する」 under a preview: the same conversation goes on as one of mine. */
  const join = async (id: string) => {
    if (!(await controller.joinChannel(id))) return;
    setCurrentId(id);
    resetConversation();
    setPane("main");
  };

  const replyToLast = () => {
    if (!current) return;
    const last = store.messages(current.id).filter((m) => !m.pending && !m.deleted).at(-1);
    if (last) setThreadId(last.id);
  };

  const muteLabel = current ? formatMuted(current.mutedUntil) : null;
  // M35: the conversation's own level (null = follows my overall setting) and what it comes to.
  const ownLevel: NotificationLevel | null = current?.notificationLevel ?? null;
  const overall = overallLevel(store.me ?? controller.me);
  const silenced = !!current && (effectiveNotificationLevel(current, store.me?.id ?? null, overall) === "none" || isMutedChannel(current));
  const isChannel = current?.type === "public" || current?.type === "private";
  // M141 「会話を閉じる」: DMs and group DMs of mine, on a server that has closes (bootstrap's closed_dms).
  const closable = !!current && isDmChannel(current) && current.isMember && store.closedDms !== null;
  // M51: the channel's events today and tomorrow (read when it opens, kept by the hub): since 2026-10-28 the count is on
  // ⋯ 「このチャンネルの予定」 (and the phone's details page), the channel's 「予定」 tab having gone.
  const calendar = useCalendarHub(controller);
  const upcomingChannelId = current && current.isMember && isChannel && view === "channel" ? current.id : null;
  useEffect(() => {
    if (calendar && upcomingChannelId && engine?.status === "online") void calendar.loadUpcoming(upcomingChannelId);
  }, [calendar, upcomingChannelId, engine?.status]);
  const upcomingCount = upcomingChannelId ? (calendar?.upcomingOf(upcomingChannelId)?.length ?? 0) : 0;
  // M142: owners, and channels.manage (administrators and managers; docs/ROLES.md §2).
  const canManage = !!current && (current.membership?.role === "owner" || canManageChannelByRight(current, (capability) => controller.can(capability)));
  const [busyAction, setBusyAction] = useState(false);

  const dmOther = current && isDmChannel(current) ? (current.dm_user_ids ?? []).filter((id) => id !== store.me?.id) : [];

  const searchBar = (
    <SearchBar
      controller={controller}
      current={view === "search" || backToSearch ? search : null}
      open={searchOpen}
      onOpenChange={setSearchOpen}
      onSearch={runSearch}
      onOpenMessage={openLiveResult}
      recent={recent}
      onRecentChange={setRecent}
      recentKey={recentStorageKey}
      placeholder={t("main.searchIn", { workspace: controller.workspaceName })}
    />
  );
  const sidebar = (
    <Sidebar
      controller={controller}
      channels={channels}
      currentId={compact ? null : currentId}
      unreadOnly={unreadOnly}
      onToggleUnreadOnly={toggleUnreadOnly}
      onOpen={open}
      onNewDm={() => setDialog("dm")} onDirectory={() => setDialog("directory")}
      onNewChannel={() => setDialog("channel")}
      onCreateTimes={createTimes}
      onTimesFeed={() => openView("times")}
      timesFeedActive={view === "times"}
      onSettings={() => (compact ? selectTab("you") : setDialog("settings"))}
      onThreads={openThreads}
      threadsActive={view === "threads"}
      onSaved={openSaved}
      savedActive={view === "saved"}
      onAdmin={() => setDialog("admin")}
      onBrowse={() => setDialog("browse")}
      onActivity={compact ? undefined : () => openView("activity")}
      activityActive={view === "activity"}
      onDrafts={() => openView("drafts")}
      draftsActive={view === "drafts"}
      onFiles={() => (view === "files" && !compact ? setView("channel") : openFiles(null))}
      filesActive={view === "files"}
      onDrive={() => openView("drive")}
      driveActive={view === "drive"}
      onCanvases={() => openView("canvases")}
      canvasesActive={view === "canvases"}
      onDocs={engine?.wiki?.available ? () => openView("docs") : undefined}
      docsActive={view === "docs"}
      onCalendar={openCalendar}
      calendarActive={view === "calendar"}
      onTasks={() => openView("tasks")}
      tasksActive={view === "tasks"}
      onDeadlines={() => openView("deadlines")}
      deadlinesActive={view === "deadlines"}
      onReservations={store.reservationPools ? () => openView("reservations") : undefined}
      reservationsActive={view === "reservations"}
      reservationsCount={reservationTodoCount(store.reservationPools)}
      onLending={store.lending ? () => openView("lending") : undefined}
      lendingActive={view === "lending"}
      lendingCount={lendingBadgeCount(store.lending)}
      onAttendance={store.attendance ? () => openView("attendance") : undefined}
      attendanceActive={view === "attendance"}
      attendanceCount={store.attendance ? inRoomCount(store.attendance, store.users.values()) : 0}
      onActions={pressable(store.actions).length ? () => openView("actions") : undefined}
      actionsActive={view === "actions"}
      onAiJobs={store.aiStatus?.available && !controller.isGuest ? () => openView("ai-jobs") : undefined}
      aiJobsActive={view === "ai-jobs"}
      onRelated={store.aiStatus?.available && !controller.isGuest ? () => openView("related") : undefined}
      relatedActive={view === "related"}
      onReadAll={() => void controller.markAllRead()}
      onReminders={() => openView("reminders")}
      remindersActive={view === "reminders"}
      onArrangePlaces={() => { setSettingsSection("appearance"); setDialog("settings"); }}
      // MOBILE_UI.md §18.7: a row's menu opens the conversation, then the same dialog its ⋯ menu would.
      onChannelAction={(id, action) => { open(id); setDialog(action); }}
      onOpenInNewTab={openConversationInNewTab}
      onPlaceInNewTab={openPlaceInNewTab}
      railOnly={sidebarFolded}
      onShowChannels={sidebarFolded ? toggleSidebar : undefined}
      onHideChannels={compact ? undefined : toggleSidebar}
    />
  );
  // The channel's own ⋯ items (on a phone they follow the conversation items in the same menu).
  const channelMenuItems = current ? (
    <>
      {!current.archived && <MenuItem onSelect={() => setDialog("topic")}>{t("channel.editTopic")}</MenuItem>}
      {canManage && !current.archived && <MenuItem onSelect={() => setDialog("rename")}>{t("channel.rename")}</MenuItem>}
      <MenuItem onSelect={() => setDialog("members")}>{t("channel.members")}</MenuItem>
      {(current.type === "public" || current.type === "private") && current.isMember && <MenuItem onSelect={() => setDialog("recurring")}>{t("channel.recurringMenu")}</MenuItem>}
      {(current.type === "public" || current.type === "private") && <MenuItem onSelect={() => setDialog("feeds")}>{t("channel.feedsMenu")}</MenuItem>}
      {(current.type === "public" || current.type === "private") && <MenuItem onSelect={() => setDialog("workflows")}>{t("channel.workflowsMenu")}</MenuItem>}
      {(current.type === "public" || current.type === "private") && current.isMember && canEditBoard(current, controller.isAdmin) && !!controller.engine?.tasks?.available && (
        <MenuItem onSelect={() => setDeadlineInit(newDeadlineInit(controller, current.id))}>{t("channel.addDeadline")}</MenuItem>
      )}
      {(current.type === "public" || current.type === "private") && current.isMember && (
        <MenuItem onSelect={() => openChannelCalendar(current.id)}>{channelCalendarLabel(upcomingCount)}</MenuItem>
      )}
      {canEditLinks(current, controller) && <MenuItem onSelect={() => { setEditingLink(null); setDialog("link"); }}>{t("channel.addLink")}</MenuItem>}
      {canManage && !current.archived && (
        <MenuItem onSelect={() => void controller.setPostingPolicy(current.id, current.posting_policy === "owners" ? "everyone" : "owners")}>
          {current.posting_policy === "owners" ? t("channel.postingEveryone") : current.times_owner_id ? t("channel.postingTimesOwner") : t("channel.postingOwners")}
        </MenuItem>
      )}
      {canManage && current.type === "public" && <MenuItem onSelect={() => setDialog("convert")}>{t("channel.convertToPrivate")}</MenuItem>}
      {canMakePublic(current, controller.isAdmin) && <MenuItem onSelect={() => setDialog("convert")}>{t("channel.convertToPublic")}</MenuItem>}
      {/* CF2 (docs/CHANNEL_FILES.md §12.7): where the channel's posted files go (owners). */}
      {current.isMember && offersFilesToDrive(controller, current, canManage) && (
        <MenuSub>
          <MenuSubTrigger data-files-to-drive-menu="">{t("channelFiles.settings.title")}</MenuSubTrigger>
          <MenuSubContent>
            <MenuRadioGroup value={filesToDriveChoice(current)} onValueChange={(value) => void controller.setChannelFilesToDrive(current.id, choiceValue(value as FilesToDriveChoice))}>
              {filesToDriveChoices(controller).map((choice) => <MenuRadioItem key={choice.value} value={choice.value}>{choice.label}</MenuRadioItem>)}
            </MenuRadioGroup>
            <p className="max-w-64 px-2.5 py-1 text-xs text-muted">{t("channelFiles.settings.note")}</p>
          </MenuSubContent>
        </MenuSub>
      )}
      <MenuSeparator />
      <MenuItem onSelect={() => setDialog("leave")}>{t("channel.leave")}</MenuItem>
      {canManage && !current.archived && <MenuItem className="text-danger" onSelect={() => setDialog("archive")}>{t("channel.archive")}</MenuItem>}
      {canManage && current.archived && <MenuItem onSelect={() => void controller.unarchiveChannel(current.id)}>{t("channel.unarchive")}</MenuItem>}
    </>
  ) : null;
  // The thread or the pinned messages: a resizable column on the right, the whole screen on a phone (where the pins are
  // a tab of the conversation instead, M29).
  const sidePane =
    pinsOpen && !compact && current && view === "channel" ? (
      <PinsPane controller={controller} channel={current} onOpen={revealFromList} onClose={() => setPinsOpen(false)} />
    ) : threadId && threadChannel && threadChannel.isMember ? (
      <ThreadPane controller={controller} channel={threadChannel} parentId={threadId} onClose={closeThread} />
    ) : threadId && threadChannel && previewing && threadChannel.id === current?.id ? (
      <PreviewThreadPane controller={controller} channel={threadChannel} parentId={threadId} onClose={closeThread} />
    ) : null;
  // M29, phones: the conversation's tab row and details page (joined conversations, not a preview).
  const tabbed = compact && !!current && current.isMember && !previewing;
  const showDetails = tabbed && detailsOpen && view === "channel";
  // M43: the wide layout has 「メッセージ | キャンバス」 in the header (its pins and files stay a pane and a view).
  const canvasTab = !!current && current.isMember && !previewing;
  const headerTabs: ReadonlyArray<readonly [ConversationTab, string]> = [
    ["messages", t("main.tab.messages")],
    ["canvas", t("main.tab.canvas")],
    ...(isChannel ? [["tasks", t("main.tab.tasks")] as const, ["drive", t("nav.drive")] as const] : []),
  ];
  // Too narrow a header moves pins, files, members and the shortcuts button into ⋯ (headerFit).
  const tightHeader = !compact && fit === "tight";
  const shownTab: ConversationTab = tabbed
    ? (tab === "tasks" || tab === "drive") && !isChannel ? "messages" : tab
    : canvasTab && (tab === "canvas" || ((tab === "tasks" || tab === "drive") && isChannel)) ? tab : "messages";
  // Nothing of the conversation counts as seen while another tab or a page covers it (SYNC_PROTOCOL.md §10.1 2.).
  const conversationOnScreen = shownTab === "messages" && (!compact || (!showDetails && !sidePane));
  const openDetails = () => {
    controller.setEditing(null);
    setDetailsOpen(true);
  };
  const addLink = () => {
    setEditingLink(null);
    setDialog("link");
  };
  const editLink = (link: ChannelLinkOut) => {
    setEditingLink(link);
    setDialog("link");
  };
  const centre = (
    <>
      {banner && (
        <div className={cn("px-4 py-1 text-center text-xs font-medium text-white", banner === "connecting" ? "bg-accent-solid" : "bg-warning")}>
          {banner === "connecting" ? t("connection.connectingLong") : t("connection.offlineWaiting")}
        </div>
      )}
      {/* M75: box-less, only to find the centre view's list (useViewScrollMemory). */}
      <div ref={viewRoot} className="contents">
      {view === "search" && search ? (
        <SearchView
          controller={controller}
          params={search}
          tab={searchTab}
          onTabChange={setSearchTab}
          onChange={setSearch}
          onOpen={openSearchResult}
          onOpenCanvas={(canvas) => openCanvas(canvas.channel_id, canvas.id, { fromSearch: true })}
          onOpenPage={engine?.wiki?.available ? (page) => openDocsPage(page.id) : undefined}
          onShowInDrive={openDriveAt}
          onClose={() => {
            setView("channel");
            if (compact) setPane("list");
          }}
          snapshot={searchSnapshot}
        />
      ) : view === "threads" && compact && mobileTab === "activity" ? (
        // M34: a thread from the activity tab covers this; the tab's own list is under it.
        null
      ) : view === "threads" ? (
        <ThreadsView controller={controller} selectedId={threadId} onOpen={openThreadEntry} onOpenChannel={(entry) => revealFromList(entry.parent)} onOpenInNewTab={openThreadInNewTab} />
      ) : view === "saved" ? (
        <SavedView controller={controller} onOpen={revealFromList} />
      ) : view === "times" ? (
        <TimesFeedView controller={controller} onReveal={(message) => revealFromList(message as MessageOut)} onOpenThread={openFeedThread} onOpenChannel={open} onCreateTimes={createTimes} />
      ) : view === "activity" ? (
        store.activity ? (
          <ActivityView controller={controller} active onOpen={openActivityItem} onOpenMessage={revealFromList} onOpenThread={openActivityThread} />
        ) : (
          <MentionsView controller={controller} onOpen={revealFromList} />
        )
      ) : view === "reminders" ? (
        <RemindersView controller={controller} onOpen={(row) => (row.page_id ? controller.requestOpenPage(row.page_id) : row.message_id && void controller.openPermalink(row.message_id))} />
      ) : view === "files" ? (
        <FilesView controller={controller} channelId={filesChannelId} onChannelChange={setFilesChannelId} onOpen={revealFromList} />
      ) : view === "canvases" ? (
        <CanvasesView
          controller={controller}
          onOpen={(canvas) => openCanvas(canvas.channel_id, canvas.id)}
          onSearch={(q) => {
            runSearch({ ...EMPTY_SEARCH, q });
            setSearchTab("canvases");
          }}
        />
      ) : view === "docs" ? (
        <DocsView
          controller={controller}
          pageId={docsPageId}
          onOpenPage={setDocsPageId}
          onOpenInNewTab={openPageInNewTab}
          compact={compact}
          appSidebar={docsAppSidebar}
          onToggleAppSidebar={compact ? undefined : toggleDocsAppSidebar}
          onSearchAll={(q) => {
            runSearch({ ...EMPTY_SEARCH, q });
            setSearchTab("docs");
          }}
        />
      ) : view === "drive" ? (
        <DriveView controller={controller} compact={compact} place={drivePlace} onPlace={setDrivePlace} onAddress={setDriveAddress} />
      ) : view === "calendar" ? (
        <CalendarView key={calendarRequest ? `channel:${calendarRequest.n}` : "all"} controller={controller} initialFilter={calendarRequest?.channelId} />
      ) : view === "tasks" ? (
        <MyTasksView controller={controller} onOpenBoard={openTasksTab} />
      ) : view === "deadlines" ? (
        <DeadlinesView controller={controller} />
      ) : view === "reservations" ? (
        <ReservationsView controller={controller} />
      ) : view === "lending" ? (
        <LendingView controller={controller} />
      ) : view === "attendance" ? (
        <AttendanceView controller={controller} />
      ) : view === "actions" ? (
        <ActionsView controller={controller} />
      ) : view === "ai-jobs" ? (
        <AiJobsView controller={controller} />
      ) : view === "related" ? (
        <RelatedView controller={controller} compact={compact} />
      ) : view === "drafts" ? (
        <DraftsView controller={controller} onOpen={(channelId, parentId) => { open(channelId); if (parentId) { setThreadChannelId(channelId); setThreadId(parentId); } }} />
      ) : current && (current.isMember || previewing) ? (
        <FileDropPane
          enabled={shownTab === "messages"}
          blocked={conversationDropBlock(current, previewing, controller.isAdmin)}
          destination={t("drop.to", { name: isChannel ? `#${current.name}` : channelTitle(current, controller) })}
          target={composerKey(current.id, null)}
          onUnavailable={() => controller.setError(t("drop.unavailable"))}
          className="flex min-h-0 flex-1 flex-col"
        >
          {backToSearch && search && (
            <button
              type="button"
              onClick={() => {
                // A phone's DM tab (M34): the search is on the home tab's screens.
                if (compact && mobileTab !== "home" && savedTabs.home?.view === "search") selectTab("home", { ...currentNav(), backToSearch: false });
                else {
                  setBackToSearch(false);
                  setView("search");
                }
              }}
              className="flex shrink-0 items-center gap-1.5 border-b border-line bg-accent-soft/70 px-4 py-1.5 text-left text-xs font-medium text-accent hover:bg-accent-soft"
            >
              <ArrowLeft size={13} />
              <span className="shrink-0">{t("main.backToResults")}</span>
              <span className="min-w-0 truncate font-normal opacity-80">{describeSearch(controller, search)}</span>
            </button>
          )}
          <header ref={headerRef} className="flex h-[52px] items-center gap-3 border-b border-line px-4 max-md:gap-2 max-md:pr-2">
            {/* On a phone, Back from 「ピン留め」 / 「ファイル」 returns to 「メッセージ」 first (M29). */}
            <BackToList.Provider value={tabbed && tab !== "messages" ? () => setTab("messages") : back}>
              <BackButton />
            </BackToList.Provider>
            {/* The left part gives way to the buttons (shrink-0): the topic first, then the tabs (TabStrip folds the
                last ones into 「その他」, 2026-10-28; it counts the topic as needing nothing and a title as needing up to
                200 px) and then the title (an ellipsis), so nothing slides under the buttons when the thread pane
                narrows the column (2026-10-02). Narrower still, the tabs and some buttons fold (headerFit). */}
            <div className="flex min-w-0 flex-1 items-center gap-2 overflow-hidden">
              {tabbed ? (
                // M29: the name opens the conversation's details page.
                <button type="button" className="flex min-w-0 items-center gap-2 rounded-md text-left" title={isChannel ? t("main.channelInfo") : t("main.conversationInfo")} onClick={openDetails}>
                  <span className="text-muted">
                    {isChannel ? (current.type === "private" ? <Lock size={18} /> : <Hash size={18} />) : <AtSign size={18} />}
                  </span>
                  <strong className="truncate text-[15px]">{channelTitle(current, controller).replace(/^#/, "")}</strong>
                </button>
              ) : (
                <>
                  <span className="shrink-0 text-muted">
                    {isChannel ? (current.type === "private" ? <Lock size={18} /> : <Hash size={18} />) : <AtSign size={18} />}
                  </span>
                  {current.isMember && !previewing ? (
                    // The name opens 「チャンネル情報」 (the sidebar row menu's dialog), as on a phone (2026-12-09).
                    <button
                      type="button"
                      className="-mx-1 flex min-w-0 rounded-md px-1 text-left transition-colors hover:bg-ink/6"
                      data-natural-max="208"
                      title={isChannel ? t("main.channelInfo") : t("main.conversationInfo")}
                      onClick={() => setDialog("details")}
                    >
                      <strong className="min-w-0 truncate text-[15px]">{channelTitle(current, controller).replace(/^#/, "")}</strong>
                    </button>
                  ) : (
                    <strong className="min-w-0 truncate text-[15px]" data-natural-max="200" title={channelTitle(current, controller)}>{channelTitle(current, controller).replace(/^#/, "")}</strong>
                  )}
                </>
              )}
              {current.archived && <Badge>{t("channel.archived")}</Badge>}
              {canvasTab && !compact && fit !== "full" && (
                // Too narrow for the strip: one button with the shown tab's name opens the same choices.
                <Menu>
                  <MenuTrigger asChild>
                    <button
                      type="button"
                      aria-label={t("main.viewLabel", { view: headerTabs.find(([value]) => value === shownTab)?.[1] ?? t("main.tab.messages") })}
                      className="ml-1 inline-flex h-7 shrink-0 items-center gap-1 whitespace-nowrap rounded-lg bg-panel-2 px-2.5 text-xs font-medium text-ink transition-colors hover:bg-ink/6"
                    >
                      {headerTabs.find(([value]) => value === shownTab)?.[1] ?? t("main.tab.messages")}
                      <ChevronDown size={13} className="text-muted" />
                    </button>
                  </MenuTrigger>
                  <MenuContent align="start">
                    <MenuRadioGroup value={shownTab} onValueChange={(value) => setTab(value as ConversationTab)}>
                      {headerTabs.map(([value, label]) => (
                        <MenuRadioItem key={value} value={value}>{label}</MenuRadioItem>
                      ))}
                    </MenuRadioGroup>
                  </MenuContent>
                </Menu>
              )}
              {canvasTab && !compact && fit === "full" && (
                // 2026-10-28: the tabs that do not fit go into 「その他 ▾」 (TabStrip), the shown one always stays.
                <TabStrip tabs={headerTabs} value={shownTab} onChange={setTab} label={t("main.view")} className="ml-1" />
              )}
              {/* M85: the channel's next open deadline (opens it). */}
              {isChannel && current.isMember && !previewing && <DeadlineChip controller={controller} channel={current} onOpen={setTaskDialog} />}
              {isChannel && current.posting_policy === "owners" && (
                <span className="text-muted" title={t("main.announcementTitle")}>
                  <Megaphone size={15} />
                </span>
              )}
              {/* A tight header leaves the topic to ⋯ 「トピックを編集」 (the name comes first). */}
              {/* 2026-10-28: a topic with links shows them (TopicText); a click beside them still edits it. */}
              {isChannel && current.isMember && !current.archived && !tightHeader && current.topic && topicHasLink(current.topic) && (
                <div
                  data-topic=""
                  className="min-w-0 shrink-[10000] cursor-pointer truncate text-sm text-muted max-md:hidden"
                  title={current.topic}
                  onClick={(event) => {
                    if (!(event.target as Element).closest("a")) setDialog("topic");
                  }}
                >
                  <TopicText controller={controller} topic={current.topic} />
                </div>
              )}
              {isChannel && current.isMember && !current.archived && !tightHeader && !(current.topic && topicHasLink(current.topic)) && (
                <button
                  type="button"
                  data-topic=""
                  className={cn("min-w-0 shrink-[10000] truncate text-sm hover:underline max-md:hidden", current.topic ? "text-muted" : "text-muted/70")}
                  onClick={() => setDialog("topic")}
                  title={t("channel.editTopic")}
                >
                  {current.topic ? current.topic : t("channel.addTopic")}
                </button>
              )}
              {!isChannel && dmOther.length > 1 && <span className="truncate text-xs text-muted">{t("common.people", { count: dmOther.length + 1 })}</span>}
              {!isChannel && dmOther.length === 1 && dmOther[0] && (
                <span className="flex items-center gap-1.5 text-xs text-muted" title={t("main.presence")}>
                  <span className={cn("h-2 w-2 rounded-full", store.presenceOf(dmOther[0]) === "online" ? "bg-success" : store.presenceOf(dmOther[0]) === "away" ? "bg-warning" : store.presenceOf(dmOther[0]) === "dnd" ? "bg-danger" : "border-[1.5px] border-muted")} />
                  {presenceLabel(store.presenceOf(dmOther[0]))}
                  {activeStatus(store.users.get(dmOther[0])) && (
                    <span className="ml-1 truncate">
                      <StatusGlyph controller={controller} emoji={activeStatus(store.users.get(dmOther[0]))!.emoji} /> {activeStatus(store.users.get(dmOther[0]))!.text}
                    </span>
                  )}
                </span>
              )}
            </div>
            <div className="flex shrink-0 items-center gap-0.5">
              {/* M117: 📞 stays on a phone too (one tap from 「今から話そう」). */}
              {canStartCall(controller, current) && <CallButton key={current.id} controller={controller} channel={current} />}
              {/* A phone keeps the bell and the ⋯ menu; the rest of these move into that menu. */}
              {current.isMember && !compact && (
                <>
                  <IconButton
                    label={store.isFavorite(current.id) ? t("channel.unfavorite") : t("channel.favorite")}
                    className={cn(store.isFavorite(current.id) && "text-warning")}
                    onClick={() => void controller.toggleFavorite(current.id)}
                  >
                    <Star size={18} className={cn(store.isFavorite(current.id) && "fill-current")} />
                  </IconButton>
                  {!tightHeader && (
                    <>
                      <IconButton label={t("main.pins")} className={cn(pinsOpen && "bg-ink/6 text-warning")} onClick={() => setPinsOpen((open) => !open)}>
                        <Pin size={18} />
                      </IconButton>
                      <IconButton label={t("nav.files")} onClick={() => openFiles(current.id)}>
                        <Files size={18} />
                      </IconButton>
                    </>
                  )}
                </>
              )}
              {isChannel && current.isMember && !compact && !tightHeader && (
                // The member count beside the icon (2026-10-21), kept current by channel.member_added / _removed.
                <IconButton
                  label={current.member_count ? `${t("channel.members")} · ${t("common.people", { count: current.member_count })}` : t("channel.members")}
                  onClick={() => setDialog("members")}
                  className={current.member_count ? "w-auto gap-1 px-2" : undefined}
                >
                  <Users size={18} />
                  {!!current.member_count && <span className="text-xs font-semibold tabular-nums">{current.member_count}</span>}
                </IconButton>
              )}
              {current.isMember && (
                <Menu>
                  <MenuTrigger asChild>
                    <button
                      type="button"
                      aria-label={t("main.notificationSettings")}
                      title={t("main.notificationSettings")}
                      className={cn("inline-flex h-8 w-8 items-center justify-center rounded-lg transition-colors hover:bg-ink/6", silenced ? "text-muted" : "text-ink")}
                    >
                      {silenced ? <BellOff size={18} /> : <Bell size={18} />}
                    </button>
                  </MenuTrigger>
                  <MenuContent>
                    <MenuLabel>{t("settings.section.notifications")}</MenuLabel>
                    {/* M35: a level change keeps both mutes (the timed one is sent back as it is, `muted` is left out). */}
                    <MenuRadioGroup
                      value={ownLevel ?? FOLLOW_DEFAULT}
                      onValueChange={(value) => void controller.setNotification(current.id, value === FOLLOW_DEFAULT ? null : (value as NotificationLevel), current.mutedUntil)}
                    >
                      {notificationChoicesFor(current, store.me?.id ?? null, overall).map((choice) => (
                        <MenuRadioItem key={choice.value} value={choice.value}>{choice.label}</MenuRadioItem>
                      ))}
                    </MenuRadioGroup>
                    <MenuSeparator />
                    <MenuCheckboxItem checked={!!current.muted} onCheckedChange={(on) => void controller.setNotification(current.id, ownLevel, current.mutedUntil, on === true)}>
                      {t("channel.mute")}
                    </MenuCheckboxItem>
                    {muteLabel ? (
                      <MenuItem onSelect={() => void controller.setNotification(current.id, ownLevel, null)}>{t("channel.unmuteTimed", { until: muteLabel })}</MenuItem>
                    ) : (
                      <MenuItem onSelect={() => void controller.setNotification(current.id, ownLevel, new Date(Date.now() + 8 * 3600_000).toISOString())}>{t("channel.mute8h")}</MenuItem>
                    )}
                  </MenuContent>
                </Menu>
              )}
              {current.isMember && (
                <Menu>
                  <MenuTrigger asChild>
                    <button type="button" aria-label={isChannel ? t("main.channelActions") : t("main.conversationActions")} title={isChannel ? t("main.channelActions") : t("main.conversationActions")} className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-ink transition-colors hover:bg-ink/6">
                      <MoreHorizontal size={18} />
                    </button>
                  </MenuTrigger>
                  <MenuContent align="end">
                    <MenuLabel>{isChannel ? `#${current.name}` : channelTitle(current, controller)}</MenuLabel>
                    {/* A phone: the pins and files are tabs, the channel's own items are on its details page (M29). */}
                    {compact ? (
                      <>
                        <MenuItem onSelect={() => void controller.toggleFavorite(current.id)}>
                          {store.isFavorite(current.id) ? t("channel.unfavorite") : t("channel.favorite")}
                        </MenuItem>
                        <MenuItem onSelect={openDetails}>{isChannel ? t("main.channelInfo") : t("main.conversationInfo")}</MenuItem>
                      </>
                    ) : (
                      <>
                        {/* The wide layout's details page is the sidebar row menu's dialog (2026-12-09). */}
                        <MenuItem onSelect={() => setDialog("details")}>{isChannel ? t("main.channelInfo") : t("main.conversationInfo")}</MenuItem>
                        {/* A narrow header (headerFit "tight"): the buttons it left out. Members are below already. */}
                        {tightHeader && (
                          <>
                            <MenuSeparator />
                            <MenuItem onSelect={() => setPinsOpen((open) => !open)}>{pinsOpen ? t("main.closePins") : t("main.pins")}</MenuItem>
                            <MenuItem onSelect={() => openFiles(current.id)}>{t("nav.files")}</MenuItem>
                            <MenuItem onSelect={() => setDialog("shortcuts")}>{t("main.shortcuts")}</MenuItem>
                          </>
                        )}
                        {isChannel && (
                          <>
                            <MenuSeparator />
                            {channelMenuItems}
                          </>
                        )}
                      </>
                    )}
                    {closable && (
                      <>
                        <MenuSeparator />
                        <MenuItem onSelect={() => void controller.closeDm(current.id)}>{t("dmClose.close")}</MenuItem>
                      </>
                    )}
                    {/* M65: 「要約」 (docs/AI.md §6), only to the one who asks. */}
                    <SummaryMenuItems controller={controller} channel={current} onSummary={(target) => startSummary(controller, target)} />
                  </MenuContent>
                </Menu>
              )}
              {!compact && !tightHeader && (
                <IconButton label={t("main.shortcutsKey", { key: `${modKey()}+/` })} onClick={() => setDialog("shortcuts")}>
                  <Keyboard size={18} />
                </IconButton>
              )}
            </div>
          </header>
          {tabbed ? (
            <ConversationTabs controller={controller} channel={current} tab={tab} onTab={setTab} onAddLink={addLink} onEditLink={editLink} />
          ) : (
            <ChannelLinksBar controller={controller} channel={current} onAdd={addLink} onEdit={editLink} />
          )}
          {/* M29: on a phone the pins and files tabs cover the conversation, which stays mounted (its scroll position,
              read anchor and draft survive) but hidden, out of reach, and not looked at (the timeline's `active`). */}
          {/* M43: the wide layout's canvas tab covers the conversation the same way. */}
          <div className={compact || canvasTab ? "relative flex min-h-0 flex-1 flex-col" : "contents"}>
            <div className={cn(compact || canvasTab ? "flex min-h-0 flex-1 flex-col" : "contents", shownTab !== "messages" && "invisible")} inert={shownTab !== "messages" || undefined}>
              {previewing ? (
                <>
                  <PreviewTimeline controller={controller} channel={current} onOpenThread={(id) => { setThreadChannelId(current.id); setThreadId(id); }} onJoin={join} />
                  {(!previewRefused(controller, current.id) || !previewCanJoin(current)) && <PreviewJoinBar controller={controller} channel={current} onJoin={join} />}
                </>
              ) : (
                <Timeline controller={controller} channel={current} active={conversationOnScreen} onOpenThread={(id) => { setThreadChannelId(current.id); setThreadId(id); }} />
              )}
              {current.isMember && !current.archived && canPostTopLevel(current, controller.isAdmin) && (
                <Composer key={current.id} controller={controller} channel={current} onReplyLast={replyToLast} />
              )}
              {current.isMember && !current.archived && !canPostTopLevel(current, controller.isAdmin) && (
                <div className="flex items-center gap-2 border-t border-line px-4 py-3 text-sm text-muted">
                  <Megaphone size={16} /> {t("main.ownersOnly")}
                </div>
              )}
              {/* Under the input, as in Slack: its line above it left a wide gap over the input (2026-09-29). */}
              {current.isMember && !current.archived && <TypingIndicator controller={controller} channelId={current.id} />}
              {current.archived && !current.merged_into_id && <div className="border-t border-line px-4 py-3 text-sm text-muted">{t("main.archivedNoPost")}</div>}
              {/* M245 (docs/MEMBERSHIP.md §7): merged into another channel: where it went, and the way there. */}
              {current.archived && current.merged_into_id && <MergedNotice controller={controller} targetId={current.merged_into_id} onOpen={open} />}
            </div>
            {shownTab === "canvas" && (
              <div role="tabpanel" aria-label={t("main.tab.canvas")} className="absolute inset-0 flex min-h-0 flex-col bg-canvas">
                <CanvasPane
                  controller={controller}
                  channel={current}
                  canvasId={canvasChoice[current.id] ?? null}
                  onSelect={(id) => setCanvasChoice((choice) => ({ ...choice, [current.id]: id }))}
                  onOpenThread={openCanvasThread}
                />
              </div>
            )}
            {shownTab === "tasks" && (
              <div role="tabpanel" aria-label={t("main.tab.tasks")} className="absolute inset-0 flex min-h-0 flex-col bg-canvas">
                <ChannelTasks controller={controller} channel={current} onOpenMessage={openTaskMessage} />
              </div>
            )}
            {shownTab === "drive" && (
              <div role="tabpanel" aria-label={t("nav.drive")} className="absolute inset-0 flex min-h-0 flex-col bg-canvas">
                <ChannelDrive controller={controller} channel={current} />
              </div>
            )}
            {shownTab === "pins" && (
              <div role="tabpanel" aria-label={t("main.pins")} className="absolute inset-0 flex min-h-0 flex-col bg-canvas">
                <ChannelPins controller={controller} channel={current} onOpen={revealFromList} />
              </div>
            )}
            {shownTab === "files" && (
              <div role="tabpanel" aria-label={t("nav.files")} className="absolute inset-0 flex min-h-0 flex-col bg-canvas">
                <ChannelFiles controller={controller} channel={current} onOpen={revealFromList} />
              </div>
            )}
          </div>
        </FileDropPane>
      ) : (
        <div className="flex flex-1 flex-col items-center justify-center gap-2 text-center">
          <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-accent-soft text-accent">
            <MessagesSquare size={26} />
          </span>
          <strong className="text-base">{t("main.pickChannel")}</strong>
          <span className="text-sm text-muted">{t("main.pickChannelHint", { key: `${modKey()}+K` })}</span>
        </div>
      )}
      </div>
    </>
  );
  const overlays = (
    <>
      <Toast controller={controller} />
      <SummaryDialog controller={controller} />
      <NoticeToast controller={controller} />
      {/* M161: downloads stack above the drive's upload panel, bottom right. */}
      <div className="pointer-events-none fixed bottom-4 right-4 z-[60] flex flex-col items-end gap-2 [&>*]:pointer-events-auto">
        <DownloadToasts controller={controller} stacked />
        <DriveUploadPanel controller={controller} />
      </div>
      {switcher && (switcherForTab && tabsOn ? (
        <QuickSwitcher controller={controller} placeholder={t("tabs.pickerPlaceholder")} onOpen={(id) => pickInNewTab(id)} onOpenCanvas={(canvas) => pickInNewTab(canvas.channel_id, canvas.id)} onOpenPage={openPageInNewTab ? (pageId) => { setSwitcher(false); setSwitcherForTab(false); openPageInNewTab(pageId, true); } : undefined} docsFirst={view === "docs"} onClose={() => { setSwitcher(false); setSwitcherForTab(false); }} />
      ) : (
        <QuickSwitcher controller={controller} onOpen={open} onOpenCanvas={(canvas) => openCanvas(canvas.channel_id, canvas.id)} onOpenPage={(pageId) => { setSwitcherForTab(false); openDocsPage(pageId); }} docsFirst={view === "docs"} onClose={() => { setSwitcher(false); setSwitcherForTab(false); }} />
      ))}
      {dialog === "dm" && <NewDmDialog controller={controller} onClose={() => setDialog(null)} onOpen={open} />}
      {dialog === "directory" && <DirectoryDialog controller={controller} onClose={() => setDialog(null)} onOpen={open} />}
      {dialog === "channel" && <NewChannelDialog controller={controller} onClose={() => setDialog(null)} onOpen={open} />}
      {/* The row menu's 「チャンネル情報」 on the wide layout: the phone's details page in a dialog. */}
      {dialog === "details" && current && (
        <Modal onClose={() => setDialog(null)} title="" hideClose className="flex h-[80dvh] w-[520px] flex-col overflow-hidden p-0 max-md:p-0">
          <ChannelDetails
            controller={controller}
            channel={current}
            membersVersion={membersVersion}
            upcoming={upcomingCount}
            onCalendar={() => {
              setDialog(null);
              openChannelCalendar(current.id);
            }}
            onClose={() => setDialog(null)}
            onDialog={(next) => {
              if (next === "link") setEditingLink(null);
              setDialog(next);
            }}
          />
        </Modal>
      )}
      {dialog === "members" && current && (
        <MembersDialog controller={controller} channel={current} onClose={() => setDialog(null)} onAdd={() => setDialog("add-member")} />
      )}
      {dialog === "add-member" && current && (
        <AddMemberDialog
          controller={controller}
          channelId={current.id}
          onClose={() => {
            // Back to where it was opened: the details page (whose list then reloads) or the members dialog.
            if (showDetails) {
              setDialog(null);
              setMembersVersion((v) => v + 1);
            } else setDialog("members");
          }}
        />
      )}
      {dialog === "topic" && current && <TopicDialog controller={controller} channel={current} onClose={() => setDialog(null)} />}
      {dialog === "settings" && (
        <SettingsDialog
          controller={controller}
          initialSection={settingsSection}
          onClose={() => {
            setDialog(null);
            setSettingsSection(undefined);
          }}
        />
      )}
      {dialog === "status" && <StatusDialog controller={controller} onClose={() => setDialog(null)} />}
      {dialog === "admin" && <AdminDialog controller={controller} onClose={() => setDialog(null)} />}
      {dialog === "browse" && <ChannelBrowserDialog controller={controller} onClose={() => setDialog(null)} onOpen={open} onCreate={() => setDialog("channel")} />}
      {dialog === "rename" && current && <RenameChannelDialog controller={controller} channel={current} onClose={() => setDialog(null)} />}
      {dialog === "archive" && current && (
        <ArchiveConfirm channel={current} busy={busyAction} onClose={() => setDialog(null)} onConfirm={() => { setBusyAction(true); void controller.archiveChannel(current.id).then(() => { setBusyAction(false); setDialog(null); }); }} />
      )}
      {dialog === "link" && current && (
        <ChannelLinkDialog controller={controller} channel={current} link={editingLink} onClose={() => { setDialog(null); setEditingLink(null); }} />
      )}
      {dialog === "convert" && current && (
        <ConvertConfirm
          channel={current}
          isAdmin={controller.isAdmin}
          busy={busyAction}
          onClose={() => setDialog(null)}
          onConfirm={(type) => { setBusyAction(true); void controller.convertChannel(current.id, type).then(() => { setBusyAction(false); setDialog(null); }); }}
        />
      )}
      {dialog === "leave" && current && (
        <Modal onClose={() => setDialog(null)} title={t("channel.leaveTitle", { name: current.name ?? "" })} className="w-[440px]">
          <p className="mt-3 text-sm text-muted">{current.type === "private" ? t("channel.leavePrivateNote") : t("channel.leavePublicNote")}</p>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setDialog(null)}>{t("common.cancel")}</Button>
            <Button variant="danger" disabled={busyAction} onClick={() => { setBusyAction(true); void controller.leaveChannel(current.id).then((ok) => { setBusyAction(false); setDialog(null); if (ok) { setCurrentId(null); resetConversation(); setPane("list"); } }); }}>
              {t("channel.leaveConfirm")}
            </Button>
          </div>
        </Modal>
      )}
      {dialog === "shortcuts" && <ShortcutsDialog onClose={() => setDialog(null)} />}
      {dialog === "recurring" && current && <RecurringPostsDialog controller={controller} channel={current} onClose={() => setDialog(null)} />}
      {dialog === "feeds" && current && <FeedsDialog controller={controller} channel={current} onClose={() => setDialog(null)} />}
      {dialog === "workflows" && current && <ChannelWorkflowsDialog controller={controller} channel={current} manage onClose={() => setDialog(null)} />}
      {eventDialog && <CalendarEventDialog controller={controller} event={eventDialog} onClose={() => setEventDialog(null)} />}
      {taskDialog && <TaskDialog controller={controller} task={controller.engine?.tasks?.find(taskDialog.id) ?? taskDialog} onClose={() => setTaskDialog(null)} onOpenMessage={openTaskMessage} />}
      {deadlineInit && <TaskDialog controller={controller} task={null} init={deadlineInit} onClose={() => setDeadlineInit(null)} onOpenMessage={openTaskMessage} />}
    </>
  );

  if (compact) {
    const atRoot = pane === "list";
    // Hidden inside a conversation, a thread or the details page (Slack); shown on the roots and the lists pushed on them.
    const showTabBar = atRoot || (view !== "channel" && !sidePane && !showDetails);
    const rootContent = (value: MobileTab) =>
      value === "home" ? (
        <HomeView
          controller={controller}
          gatherUnread={gatherUnread}
          onGatherUnread={(on) => {
            writeGatherUnread(on);
            setGatherUnread(on);
          }}
          onOpen={open}
          onJump={() => setHomeOverlay("jump")}
          onCompose={() => setHomeOverlay("compose")}
          onThreads={openThreads}
          onTimesFeed={() => openView("times")}
          onDrafts={() => openView("drafts")}
          onSaved={openSaved}
          onReminders={() => openView("reminders")}
          onFiles={() => openFiles(null)}
          onCanvases={() => openView("canvases")}
          onDocs={engine?.wiki?.available ? () => openView("docs") : undefined}
          onCalendar={openCalendar}
          onTasks={() => openView("tasks")}
          onDeadlines={() => openView("deadlines")}
          onReservations={store.reservationPools ? () => openView("reservations") : undefined}
          onLending={store.lending ? () => openView("lending") : undefined}
          onAttendance={store.attendance ? () => openView("attendance") : undefined}
          onActions={pressable(store.actions).length ? () => openView("actions") : undefined}
          onBrowse={() => setDialog("browse")}
          onNewChannel={() => setDialog("channel")}
          onDirectory={() => setDialog("directory")}
          onCreateTimes={createTimes}
          onAllDms={() => selectTab("dm")}
        />
      ) : value === "dm" ? (
        <DmListView controller={controller} onOpen={open} onNew={() => setDialog("dm")} />
      ) : value === "activity" ? (
        <ActivityView controller={controller} active={atRoot && mobileTab === "activity"} onOpen={openActivityItem} onOpenMessage={revealFromList} onOpenThread={openActivityThread} />
      ) : (
        <YouView controller={controller} popToRoot={youPopToRoot} onAttendance={store.attendance ? () => openView("attendance") : undefined} />
      );
    return (
      <BackToList.Provider value={back}>
        <div className="flex h-full flex-col overflow-hidden bg-canvas text-ink">
          <div className="relative min-h-0 flex-1">
            {/* M34: every tab's root stays mounted once shown, so its scroll position survives; only the selected
                tab's shows, and none under a conversation or a view. */}
            {MOBILE_TABS.filter((value) => visitedTabs.current.has(value)).map((value) => {
              const hidden = !atRoot || value !== mobileTab;
              return (
                <div
                  key={value}
                  ref={(element) => { tabRoots.current[value] = element; }}
                  data-tab-root={value}
                  className={cn("absolute inset-0 flex flex-col", value === "home" ? "bg-sidebar" : "bg-canvas", hidden && "invisible")}
                  aria-hidden={hidden || undefined}
                  inert={hidden || undefined}
                >
                  {rootContent(value)}
                </div>
              );
            })}
            {/* Mounted only while on screen: a hidden timeline would mark messages read. */}
            {pane === "main" && <main className="absolute inset-0 flex min-h-0 flex-col bg-canvas">{centre}</main>}
            {pane === "main" && sidePane && <div className="absolute inset-0 z-30 flex min-h-0 bg-canvas">{sidePane}</div>}
            {/* M29: the details page over the conversation, which stays mounted under it. */}
            {pane === "main" && showDetails && current && (
              <div className="absolute inset-0 z-30 flex min-h-0 bg-canvas">
                <ChannelDetails
                  controller={controller}
                  channel={current}
                  membersVersion={membersVersion}
                  upcoming={upcomingCount}
                  onCalendar={() => openChannelCalendar(current.id)}
                  onClose={() => setDetailsOpen(false)}
                  onDialog={(next) => {
                    if (next === "link") setEditingLink(null);
                    setDialog(next);
                  }}
                />
              </div>
            )}
          </div>
          {/* The bottom tabs, except in a conversation, a thread or the details page (Slack). */}
          {showTabBar && <MobileTabBar controller={controller} tab={mobileTab} onTab={(value) => selectTab(value)} />}
          {homeOverlay === "jump" && (
            <JumpView
              controller={controller}
              recentIds={recentConversations}
              recentSearches={recent}
              onOpen={(id) => openLanded(id)}
              onOpenPerson={(userId) => void controller.openDmWith(userId).then((id) => { if (id) openLanded(id); })}
              onSearch={(params) => {
                setHomeOverlay(null);
                runSearch(params);
              }}
              onOpenMessage={openLiveResult}
              onRemoveRecentSearch={(params) => setRecent(removeRecent(recentStorageKey, params))}
              onClearRecentSearches={() => {
                clearRecent(recentStorageKey);
                setRecent([]);
              }}
              onClose={() => setHomeOverlay(null)}
            />
          )}
          {homeOverlay === "compose" && <NewMessageView controller={controller} onOpen={(id) => openLanded(id, { focusComposer: true })} onClose={() => setHomeOverlay(null)} />}
          {overlays}
        </div>
      </BackToList.Provider>
    );
  }

  return (
    <div
      ref={desktopRoot}
      className={cn(
        "desk-root grid h-full grid-cols-[var(--sidebar-w)_minmax(0,1fr)_auto] overflow-hidden bg-canvas text-ink",
        // MOBILE_UI.md §19: with two tabs or more their bar is a row over the centre and the pane (app.css: the sidebar
        // spans both rows). One tab: no bar, the layout of before.
        showDeskTabs ? "desk-tabs-on grid-rows-[auto_auto_minmax(0,1fr)]" : "grid-rows-[auto_minmax(0,1fr)]",
      )}
      style={{ "--sidebar-w": `${columns.sidebarWidth + PLACES_RAIL_WIDTH}px` } as React.CSSProperties}
      data-docs-rail={sidebarFolded && view === "docs" ? "" : undefined}
      data-sidebar-folded={sidebarFolded ? "" : undefined}
    >
      {/* The workspace over the sidebar (M16c) and the search box across the rest (M16b), as in Slack. On macOS this
          row is the title bar: it moves the window, and leaves room for the window buttons when no rail does. On Windows
          it is the whole title bar (no system one): it moves the window, and ends with our own window buttons. Only the
          row's own empty space drags; the buttons and the search box inside it don't.
          M239: one grid item across the window, its left part as wide as the sidebar column would be, so folding the
          channel list in Docs (only the rail below) leaves the workspace's name, the window buttons and the search box
          where they were. */}
      <div className="flex min-w-0" style={{ gridColumn: "1 / -1" }} data-desk-title="">
      <div
        data-tauri-drag-region
        className="flex h-10 min-w-0 shrink-0 items-center bg-sidebar px-2"
        style={{ width: fullColumns.sidebarWidth + PLACES_RAIL_WIDTH, ...(trafficLights ? { height: TITLE_ROW_HEIGHT, paddingLeft: controller.showsRail ? TITLE_ROW_INSET_AFTER_RAIL : `calc(${TRAFFIC_LIGHTS_INSET}px / var(--ui-zoom, 1))` } : {}) }}
      >
        <WorkspaceMenu controller={controller} />
        {/* 在室状況's quick switch (docs/PRESENCE.md §7.1): the free space right of the name; icon only when narrow. */}
        <AttendancePill controller={controller} placement="sidebar" shortcut onOpenBoard={() => openView("attendance")} />
      </div>
      <div data-tauri-drag-region className={cn("flex h-10 min-w-0 flex-1 items-center gap-2 border-b border-sidebar-edge bg-sidebar pl-3", windowButtons ? "pr-0" : "pr-3")} style={trafficLights ? { height: TITLE_ROW_HEIGHT } : undefined}>
        {/* M67: back / forward between places, beside the search box as in Slack. */}
        <nav aria-label={t("main.history")} className="flex shrink-0 items-center gap-0.5">
          <IconButton tone="sidebar" label={historyLabels.back} disabled={!canGoBack} onClick={() => goHistory(-1)} className="h-7 w-7 disabled:opacity-40">
            <ArrowLeft size={16} />
          </IconButton>
          <IconButton tone="sidebar" label={historyLabels.forward} disabled={!canGoForward} onClick={() => goHistory(1)} className="h-7 w-7 disabled:opacity-40">
            <ArrowRight size={16} />
          </IconButton>
        </nav>
        {searchBar}
        {windowButtons && <WindowControls />}
      </div>
      </div>
      {sidebar}
      {showDeskTabs && (
        <DesktopTabBar
          tabs={deck.tabs.map(tabItem)}
          activeId={deck.active}
          onSelect={switchTab}
          onClose={closeTab}
          onCloseOthers={closeOtherTabs}
          onMove={reorderTab}
          onNew={newTab}
          newLabel={t("tabs.newKey", { key: tabKeys.newTab })}
          style={{ gridColumn: "2 / -1", gridRow: 2 }}
        />
      )}
      {/* min-h-0: a grid item's default min-height is its content height, which would grow the row past the window. */}
      <main className="relative flex min-h-0 min-w-0 flex-col" style={showDeskTabs ? { gridColumn: 2, gridRow: 3 } : undefined}>
        {!sidebarFolded && <div
          role="separator"
          aria-orientation="vertical"
          aria-label={t("main.sidebarWidth")}
          title={t("main.resizeHint")}
          onPointerDown={startResize}
          onDoubleClick={() => {
            setSidebarWidth(SIDEBAR_DEFAULT);
            writeSidebarWidth(SIDEBAR_DEFAULT);
          }}
          className="absolute -left-1 top-0 z-20 h-full w-2 cursor-col-resize transition-colors hover:bg-accent/40 active:bg-accent/60"
        />}
        {sidePane && columns.replaceCentre ? <div className="flex min-h-0 flex-1">{sidePane}</div> : centre}
      </main>
      {sidePane && !columns.replaceCentre ? (
        <div className="relative flex min-h-0" style={{ width: columns.paneWidth, ...(showDeskTabs ? { gridColumn: 3, gridRow: 3 } : {}) }}>
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label={t("main.paneWidth")}
            title={t("main.resizeHint")}
            onPointerDown={startPaneResize}
            onDoubleClick={() => {
              setPaneWidth(PANE_DEFAULT);
              writePaneWidth(PANE_DEFAULT);
            }}
            className="absolute -left-1 top-0 z-20 h-full w-2 cursor-col-resize transition-colors hover:bg-accent/40 active:bg-accent/60"
          />
          {sidePane}
        </div>
      ) : null}
      {overlays}
    </div>
  );
}

/** Why files dropped on the conversation cannot go in (FileDropZone's overlay), or null: the composer below takes them. */
export function conversationDropBlock(channel: ChannelState, previewing: boolean, isAdmin: boolean): string | null {
  if (previewing || !channel.isMember) return t("drop.notMember");
  if (channel.archived) return t("drop.archived");
  if (!canPostTopLevel(channel, isAdmin)) return t("drop.ownersOnly");
  return null;
}

/** M15b: public → private hides the channel from non-members; private → public shows its whole history. */
function ConvertConfirm({ channel, isAdmin, busy, onClose, onConfirm }: {
  channel: ChannelState;
  isAdmin: boolean;
  busy: boolean;
  onClose: () => void;
  onConfirm: (type: "public" | "private") => void;
}) {
  const toPrivate = channel.type === "public";
  return (
    <Modal onClose={onClose} title={toPrivate ? t("channel.convertPrivateTitle", { name: channel.name ?? "" }) : t("channel.convertPublicTitle", { name: channel.name ?? "" })} className="w-[460px]">
      <p className="mt-3 text-sm text-muted">
        {toPrivate
          ? t("channel.convertPrivateNote")
          : t("channel.convertPublicNote")}
      </p>
      {toPrivate && !isAdmin && <p className="mt-2 text-sm text-muted">{t("channel.convertBackAdminOnly")}</p>}
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
        <Button variant="danger" disabled={busy} onClick={() => onConfirm(toPrivate ? "private" : "public")}>
          {toPrivate ? t("channel.makePrivate") : t("channel.makePublic")}
        </Button>
      </div>
    </Modal>
  );
}

export function channelTitle(channel: ChannelState, controller: AppController): string {
  return conversationTitle(channel, controller.store.users, controller.store.me?.id ?? controller.me?.id ?? null, controller.store.me ?? controller.me);
}

/** My name as the lists show it (my own DM's title, and its placeholder row's). */
export function myDisplayName(controller: AppController): string {
  return myName(controller.store.users, controller.store.me?.id ?? controller.me?.id ?? null, controller.store.me ?? controller.me);
}

/** M245 (docs/MEMBERSHIP.md §7): an archived channel merged into another — its name, and a button there when I may open it. */
export function MergedNotice({ controller, targetId, onOpen }: { controller: AppController; targetId: string; onOpen: (id: string) => void }) {
  const target = controller.store.getChannel(targetId);
  const reachable = !!target && !target.archived && (target.isMember || (target.type === "public" && !controller.isGuest));
  return (
    <div className="flex flex-wrap items-center gap-2 border-t border-line px-4 py-3 text-sm text-muted" data-merged-notice="">
      <GitMerge size={16} className="shrink-0" />
      <span className="min-w-0 flex-1">{target?.name ? t("main.mergedInto", { name: target.name }) : t("main.mergedIntoUnknown")}</span>
      {reachable && target?.name && <Button size="sm" variant="secondary" onClick={() => onOpen(target.id)}>{t("main.openMerged", { name: target.name })}</Button>}
    </div>
  );
}
