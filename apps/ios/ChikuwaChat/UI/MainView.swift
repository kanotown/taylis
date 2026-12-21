import SwiftUI

struct MainView: View {
    @Environment(\.themeColors) private var themeColors
    @Bindable var controller: AppController
    /// M34 (MOBILE_UI.md §5): four tabs, each with its own stack of screens, at a compact width; the iPad's sidebar and
    /// conversation at a regular one (§13). One state for both, carried across a change of size class.
    @State private var nav = MainNavigation()
    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.scenePhase) private var scenePhase
    /// The split's sidebar, shown or hidden (the conversation full width).
    @State private var columns: NavigationSplitViewVisibility = .all
    /// The split's width, and the sidebar put away for the thread pane (a narrow window: an iPad in portrait) or by hand.
    @State private var splitWidth: CGFloat = 0
    @State private var sidebar = SidebarVisibility()
    /// M40: the 自分 tab's screens (settings), apart from the conversation routes.
    @State private var youPath: [YouRoute] = []
    /// The split's detail stack, built again when several of its screens go at once (`MainNavigation.splitStackRebuilds`),
    /// and the last path it wrote itself.
    @State private var splitStackGeneration = 0
    /// The window turned compact with the thread pane open: the pane closes before the layout changes (applyLayout).
    @State private var paneLeaving = false
    @State private var splitStackWrites = SplitStackWrites()
    @State private var reselect = ReselectSnapshot()
    /// PRESENCE.md §11.7: the quick status menu from my picture at the home's top left (either layout; `myStatusSheet`
    /// remembers where it sends me until it is gone).
    @State private var myStatusShown = false
    /// The home list's tap (ChannelListView's selection), turned into a screen on the home stack.
    @State private var homeSelection: String?
    /// The home list's width: the room of its header's title and 在室状況 pill (PRESENCE.md §9.1).
    @State private var homeWidth: CGFloat = 0
    /// A permalink into a channel I have not joined (M27): the preview opens around this message.
    @State private var previewMessageId: String?
    @State private var sheet: Sheet?
    /// M37: 「移動・検索」 over the whole screen.
    @State private var jumpShown = false
    /// M37: the home's ⋯ 「すべて既読にする」 asks first.
    @State private var confirmMarkAll = false
    @AppStorage(ChannelListView.groupUnreadKey) private var groupUnread = false
    /// Issue #1 (MOBILE_UI.md §5.1): 「スワイプで戻る・進む」, the conversation each tab left last, and a left swipe under way.
    @AppStorage(SwipeNav.settingKey) private var swipeNavigation = true
    @State private var lastConversations: [MainTab: String] = [:]
    @State private var forwardSwipe: ForwardSwipe?

    enum Sheet: Identifiable, Equatable {
        case newDm, newChannel, search, browse, directory, workspaces, newSection, compose
        /// M78: 「キャンバス」's filter searched in the canvases' bodies (the search's 「キャンバス」 tab).
        case canvasSearch(SearchParams)
        /// M122: 「ドキュメント」's search (the search's 「ドキュメント」 tab).
        case pageSearch(SearchParams)
        var id: Int {
            switch self {
            case .newDm: 0
            case .newChannel: 1
            case .search: 2
            case .browse: 4
            case .directory: 5
            case .workspaces: 6
            case .newSection: 7
            case .compose: 8
            case .canvasSearch: 9
            case .pageSearch: 10
            }
        }
    }

    private var status: EngineStatus { controller.engine?.status ?? .idle }
    private var store: Store { controller.store }
    /// A tapped notification's conversation once the store knows it; a new DM or channel only arrives with the
    /// bootstrap after the tap, so this is watched rather than checked once.
    private var pendingChannelReady: String? {
        guard let id = PushCenter.shared.pendingChannelId, store.channel(id) != nil else { return nil }
        return id
    }

    /// The activity tab's badge: stage B's unread items (M39), else stage A's rule.
    private var activityBadge: (count: Int, mention: Bool) {
        TabBadges.activity(Array(store.channels.values), threads: store.threadSummary, activity: store.activity)
    }

    /// The conversation on screen: the top of the selected tab's stack, or the detail column's (M34 (8): only it reads
    /// and is "open").
    private var frontChannelId: String? { nav.frontChannelId }

    /// L8: the Times feed is on a stack.
    private var timesFeedShown: Bool {
        nav.allStacks.contains { $0.contains(.list(TimesFeedView.selectionId)) }
    }

    /// A conversation left the store (I left it or was removed, it went private while previewed, a bootstrap dropped it).
    private var goneChannel: Bool {
        nav.allStacks.contains { path in path.contains { if case .channel(let id) = $0 { store.channel(id) == nil } else { false } } }
    }

    private func path(_ tab: MainTab) -> Binding<[MainRoute]> {
        Binding(get: { nav.paths[tab] ?? [] }, set: { nav.paths[tab] = $0 })
    }

    private func isDm(_ channelId: String) -> Bool { store.channel(channelId)?.channel.isDm == true }

    /// A screen on this tab's stack (the detail column's in the split).
    private func push(_ route: MainRoute, on tab: MainTab) { nav.push(route, on: tab) }

    /// From a notification, a permalink, a search result, a new DM: a DM on the DM tab, a channel on the home tab, its
    /// stack replaced (M34 (7)); alone in the detail column in the split. `revealed`: its message was just revealed
    /// (a permalink), for the screens of the tab it lands on (M238, FocusHold).
    private func land(_ channelId: String, parentId: String? = nil, revealed: Bool = false) {
        nav.land(channelId, isDm: isDm(channelId), parentId: isPreview(channelId) ? nil : parentId)
        if revealed { controller.retargetFocus(channelId, to: revealTabNow) }
    }

    /// M238 (MOBILE_UI.md §33.8): the tab whose screens a reveal made now is for (`AppController.revealTab`): the
    /// selected tab, the split's detail column (`.home`), the search's sheet over the split (`.search`).
    private var revealTabNow: MainTab {
        if sheet == .search || sheet?.isCanvasSearch == true || sheet?.isPageSearch == true { return .search }
        return nav.layout == .split ? .home : nav.tab
    }

    /// A revealed message (a list row): its conversation on this tab's stack, into its thread if a reply.
    private func show(_ channelId: String, parentId: String?, on tab: MainTab) {
        nav.show(channelId, parentId: isPreview(channelId) ? nil : parentId, on: tab)
    }

    /// An activity row's message (MainNavigation.showFromActivity): a reply's thread alone over the activity.
    private func showFromActivity(_ message: MessageOut, on tab: MainTab) {
        if isPreview(message.channelId) { return show(message.channelId, parentId: nil, on: tab) }
        nav.showFromActivity(message.channelId, parentId: message.parentId, on: tab)
    }

    /// 「スレッド」's conversation link / 「チャンネルを開く」: the conversation on this tab's stack, the thread's parent
    /// revealed in its timeline (the thread itself not opened).
    private func showThreadConversation(_ entry: ThreadEntry, on tab: MainTab) {
        Task { if let channelId = await controller.revealThreadParent(entry) { show(channelId, parentId: nil, on: tab) } }
    }

    /// The thread header's conversation link (MOBILE_UI.md §6.7): the parent revealed in the conversation's timeline,
    /// then the conversation in place of the thread (MainNavigation.openThreadConversation). Nothing moves when the
    /// parent cannot be loaded (the reveal shows its error).
    private func openThreadConversation(_ channelId: String, parentId: String, on tab: MainTab) {
        Task {
            if await controller.revealMessage(id: parentId, channelId: channelId, parentId: nil) {
                nav.openThreadConversation(channelId, on: tab)
            }
        }
    }

    /// A public channel I have not joined shows as its preview (`screen`), which opens no thread of its own.
    private func isPreview(_ channelId: String) -> Bool {
        guard let channel = store.channel(channelId) else { return false }
        return !channel.isMember && channel.channel.type == "public" && !controller.isGuest
    }

    /// The layout for the window's width. Not while in the background: the app-switcher snapshots are taken at other
    /// sizes, and each flip would rebuild the open conversation (RootView's look waits for the same reason).
    private func applyLayout() {
        guard scenePhase != .background else { return }
        let layout = MainLayout.of(sizeClass, width: windowWidth)
        if nav.layout == .split, layout == .tabs, paneThread != nil, !paneLeaving {
            // The thread pane goes first: an inspector in a compact window is a sheet, and one still up as the split left
            // stayed over the phone's layout, empty (iPhone Duo, MOBILE_UI.md §26). Its thread opens again in the phone's.
            paneLeaving = true
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) {
                paneLeaving = false
                applyLayout()
            }
            return
        }
        if layout != nav.layout {
            // The conversation views are built anew for the other layout: they take over what these had (LayoutCarry).
            var thread = nav.openThread?.parentId
            if case .thread(_, let parentId)? = nav.front { thread = parentId }
            controller.layoutCarry.layoutChanging(channelId: nav.frontChannelId, parentId: thread)
        }
        let fromSearchTab = nav.layout == .tabs && nav.tab == .search
        nav.setLayout(layout, isDm: isDm)
        // The reveal on screen goes with its conversation into the other layout's screens (M238, FocusHold).
        controller.retargetFocus(to: revealTabNow)
        // The split has no 検索 tab: its search is the sheet (a new search; the tab's results are not carried).
        if fromSearchTab, nav.layout == .split, sheet == nil { sheet = .search }
    }

    /// The window's horizontal size class as UIKit has it now: ahead of the environment's while the size class changes
    /// (the inspector reports itself closed by the change before `sizeClass` follows).
    private var windowSizeClass: UserInterfaceSizeClass? {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = scenes.first { $0.activationState == .foregroundActive } ?? scenes.first
        switch (scene?.keyWindow ?? scene?.windows.first)?.traitCollection.horizontalSizeClass {
        case .regular?: return .regular
        case .compact?: return .compact
        default: return nil
        }
    }

    /// The window's width (the scene's: the full screen, a side of the Duo's or an iPad's side-by-side, a Stage Manager
    /// window), read before the first layout so a narrow regular window never draws the split (MainLayout.of).
    private var windowWidth: CGFloat {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = scenes.first { $0.activationState == .foregroundActive } ?? scenes.first
        return (scene?.keyWindow ?? scene?.windows.first)?.bounds.width ?? 0
    }

    var body: some View {
        // The bars above the screens, not over them: as a safeAreaInset they moved the content down but left the
        // navigation bars at the top (iOS 26), so a bar covered the screen's title and buttons (2026-12-07).
        VStack(spacing: 0) {
            // M209: a recording goes on while its screen is not shown; a tap goes back to it.
            RecordingBar(controller: controller) { land($0) }
            ConnectionBanner(status: status)
            Group {
                if nav.layout == .split { splitView } else { tabView }
            }
        }
        .overlay(alignment: .bottom) {
            VStack(spacing: 6) {
                NoticeToast(controller: controller)
                ErrorToast(controller: controller)
            }
            .frame(maxWidth: nav.layout == .split ? 560 : nil)
            .padding(.bottom, nav.layout == .tabs && frontChannelId == nil ? 52 : 0) // above the tab bar where it shows
        }
        .sheet(item: $sheet) { which in
            switch which {
            case .newDm: NewDmView(controller: controller) { id in land(id) }
            case .directory: DirectoryView(controller: controller) { id in land(id) }
            case .newChannel: NewChannelView(controller: controller) { id in land(id) }
            case .search: SearchView(controller: controller).environment(\.screenTab, .search)
            case .canvasSearch(let params): SearchView(controller: controller, initial: params, initialTab: .canvases).environment(\.screenTab, .search)
            case .pageSearch(let params): SearchView(controller: controller, initial: params, initialTab: .pages).environment(\.screenTab, .search)
            case .browse: ChannelBrowserView(controller: controller) { id in land(id) }
            case .workspaces: WorkspaceSwitcherSheet(controller: controller)
            case .newSection: SectionFormView(controller: controller, section: nil)
            case .compose:
                NewMessageView(controller: controller) { id, focus in
                    if focus { controller.composerFocus = id }
                    land(id)
                }
            }
        }
        // The split's 移動・検索 (the phone's is the 検索 tab, `openJump`).
        .fullScreenCover(isPresented: $jumpShown) {
            JumpView(controller: controller, onOpen: { id in
                jumpShown = false
                land(id)
            }, onOpenPage: { id in
                // M224: a page, over 「ドキュメント」 in the detail column (as from its notification).
                jumpShown = false
                nav.landPage(id, docsId: DocsView.selectionId)
            })
        }
        // The home's picture opens the quick status menu on the phone and in the split alike (the home list is the
        // first screen of both); its rows lead to 自分 (the tab, or the sheet over the split) or the 在室状況 page.
        .myStatusSheet(isPresented: $myStatusShown, controller: controller) { destination in
            switch destination {
            case .setStatus: openYou(.status)
            case .editProfile: openYou(.profile)
            case .settings: openYou()
            case .attendanceBoard: openAttendance()
            }
        }
        // M45: a canvas link tapped in a message (CANVAS.md §4.13).
        .sheet(item: $controller.canvasLink) { target in
            CanvasLinkSheet(controller: controller, canvasId: target.id)
        }
        // An event link (`<server>/e/<id>`) tapped in a message or a canvas.
        .fullScreenCover(item: $controller.eventLink) { target in
            CalendarEventForm(controller: controller, hub: controller.calendarHub, target: target)
        }
        // M122: a wiki page link tapped outside the wiki (a message, a canvas, a notice).
        .sheet(item: $controller.pageLink) { target in
            PageLinkSheet(controller: controller, pageId: target.id)
        }
        // M166: a drive link tapped in a message: the folder or the file's details; a file's viewer straight away.
        .sheet(item: $controller.driveLink) { target in
            DriveLinkSheet(controller: controller, itemId: target.id, inFolder: target.inFolder)
        }
        .fullScreenCover(item: $controller.driveViewer) { viewing in
            DriveViewerView(viewing: viewing, controller: controller)
        }
        // M95: a workflow's form (WORKFLOWS.md §8 4.), from wherever it was opened.
        .fullScreenCover(item: $controller.workflowRun) { target in
            WorkflowFormView(controller: controller, target: target)
        }
        .onChange(of: sizeClass, initial: true) { _, _ in
            applyLayout()
            // A new UI language rebuilt the screens (RootView): back to 自分 → 表示 → 言語, where it was chosen.
            if controller.reopenLanguageSettings {
                controller.reopenLanguageSettings = false
                youPath = [.appearance, .language]
                if nav.layout == .split { nav.youSheet = true } else { nav.tab = .you }
            }
        }
        .onChange(of: scenePhase) { _, _ in applyLayout() }
        // A window's width can cross MainLayout.splitMinWidth without a new size class (the Duo's inner display turned,
        // a Stage Manager window resized).
        .onGeometryChange(for: CGFloat.self, of: { $0.size.width }) { _ in applyLayout() }
        .onChange(of: homeSelection) { _, id in
            guard let id else { return }
            homeSelection = nil
            nav.select(id.isListId ? .list(id) : .channel(id))
        }
        .onChange(of: timesFeedShown, initial: true) { _, shown in
            // L8 (TIMES_FEED.md §5 feedVisible): live events add rows while the feed is on a stack (a thread over it too).
            controller.timesFeed.visible = shown
        }
        .onChange(of: frontChannelId, initial: true) { _, id in
            nav.frontChanged()
            if controller.messageFocus?.channelId != id { controller.messageFocus = nil }
            // M37: 「最近の会話」 of 移動・検索, whichever tab it opened on.
            if let id { RecentConversations.push(id, key: controller.recentConversationKey) }
            // M141 (SYNC_PROTOCOL.md §7.9): a closed DM opened (search, profile, link, notification) is open again.
            if let id { controller.reopenDmIfClosed(id) }
            if let id, let engine = controller.engine {
                Task { await engine.openChannel(id) }
            } else {
                controller.engine?.closeConversation() // a list, or another tab's first screen: no conversation is open
                if previewMessageId != nil { previewMessageId = nil }
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: .chikuwaOpenChannel)) { note in
            if let id = note.userInfo?["id"] as? String {
                if sheet == .search || sheet?.isCanvasSearch == true || sheet?.isPageSearch == true { sheet = nil } // a conversation opened from a search result's profile or link
                jumpShown = false // …or from the message search of 移動・検索
                // …or from a canvas, a page or a drive item shown over everything from its link (a message link in it):
                // the conversation landed behind the sheet, and the link seemed to do nothing (2026-11-05).
                controller.canvasLink = nil
                controller.pageLink = nil
                controller.driveLink = nil
                previewMessageId = note.userInfo?["messageId"] as? String
                land(id, parentId: note.userInfo?["parentId"] as? String, revealed: note.userInfo?["revealed"] as? Bool == true)
            }
        }
        .onChange(of: controller.placeLink) { _, screen in
            // MOBILE_UI.md §37: a place's link tapped (AppController.openPlaceLink).
            guard let screen else { return }
            controller.placeLink = nil
            openPlace(screen)
        }
        .onReceive(NotificationCenter.default.publisher(for: .chikuwaCloseConversation)) { note in
            // M141: the DM I closed leaves the stacks (the phone back to its list, the split's detail emptied).
            if let id = note.userInfo?["id"] as? String { nav.dropChannels { $0 == id } }
        }
        .onReceive(NotificationCenter.default.publisher(for: KeyCommand.notification)) { note in
            guard let raw = note.userInfo?["command"] as? String, let command = KeyCommand(rawValue: raw) else { return }
            keyCommand(command)
        }
        .onChange(of: nav.paths) { old, new in
            lastConversations = SwipeNav.noteLeft(lastConversations, previous: old, next: new)
        }
        // M238 (MOBILE_UI.md §33.8): every move (a tab, a push or a Back, a sheet coming up) supersedes a reveal still
        // loading, and the reveals made from now on are for the tab in front (MainNavigation.isMove).
        .onChange(of: nav) { old, new in if MainNavigation.isMove(from: old, to: new) { controller.screenMoved() } }
        .onChange(of: sheet) { _, new in if new != nil { controller.screenMoved() } }
        .onChange(of: jumpShown) { _, shown in if shown { controller.screenMoved() } }
        .onChange(of: revealTabNow, initial: true) { _, tab in controller.revealTab = tab }
        .onChange(of: goneChannel) { _, gone in
            guard gone else { return }
            nav.dropChannels { store.channel($0) == nil }
        }
        .onChange(of: PushCenter.shared.pendingCalendar, initial: true) { _, pending in
            // M52: a tapped calendar alarm, or 「このチャンネルの予定」: the calendar, on the home tab, shows it (CalendarOpen).
            guard pending else { return }
            PushCenter.shared.pendingCalendar = false
            nav.landList(CalendarView.selectionId)
        }
        .onChange(of: PushCenter.shared.pendingTasks, initial: true) { _, pending in
            // M56: a tapped notification of my own task: 「タスク」, on the home tab, shows it.
            guard pending else { return }
            PushCenter.shared.pendingTasks = false
            nav.landList(MyTasksView.selectionId)
        }
        .onChange(of: PushCenter.shared.pendingPage, initial: true) { _, pageId in
            // M122: a tapped page notification: the page over 「ドキュメント」 on the home tab.
            guard let pageId else { return }
            PushCenter.shared.pendingPage = nil
            nav.landPage(pageId, docsId: DocsView.selectionId)
        }
        .onChange(of: PushCenter.shared.pendingReservations, initial: true) { _, pending in
            // M112: a tapped reservation notice: 「予約」, on the home tab.
            guard pending else { return }
            PushCenter.shared.pendingReservations = false
            nav.landList(ReservationsView.selectionId)
        }
        .onChange(of: PushCenter.shared.pendingLending, initial: true) { _, screen in
            // M171: a tapped equipment notice: the loan (else the item, else the overdue list) over 「備品」 on the home tab.
            guard let screen else { return }
            PushCenter.shared.pendingLending = nil
            nav.landLending(screen, listId: LendingView.selectionId)
        }
        .onChange(of: PushCenter.shared.pendingActivity, initial: true) { _, pending in
            // M192: the tapped summary of what a pause held back: 「アクティビティ」 (the tab, or the split's detail).
            guard pending else { return }
            PushCenter.shared.pendingActivity = false
            nav.landActivity()
        }
        .onChange(of: PushCenter.shared.pendingAttendance, initial: true) { _, pending in
            // The 在室状況 widget was tapped: 「在室状況」, as its pill's 「在室状況を開く」.
            guard pending else { return }
            PushCenter.shared.pendingAttendance = false
            openAttendance()
        }
        .onChange(of: controller.attendanceWidgetSnapshot(now: .distantPast), initial: true) { _, _ in
            // The 在室状況 widget follows the board, my state and the count (AppController+Widget.swift).
            controller.publishAttendanceWidget()
        }
        .onChange(of: controller.unreadWidgetSnapshot(stamp: .distantPast), initial: true) { _, _ in
            // The 未読・メンション widget follows the counts and the conversations (AppController+UnreadWidget.swift).
            controller.publishUnreadWidget()
        }
        .onChange(of: pendingChannelReady, initial: true) { _, id in
            // A tapped notification opens its channel once the store knows it (after bootstrap / catch_up).
            if let id {
                land(id, parentId: PushCenter.shared.pendingParentId) // a reply's thread (M28d)
                PushCenter.shared.pendingChannelId = nil
                PushCenter.shared.pendingParentId = nil
            }
        }
    }

    /// 2026-12-21 (MOBILE_UI.md §37): a place's link: the place as its tile or tab opens it — a list on the home tab (its
    /// stack replaced, where a notice's tap lands it too), the DM tab, the activity tab; alone in the split's detail column.
    /// What covers the screens goes first (the search, a canvas, a page or a drive item shown from its link), as for a
    /// message link (chikuwaOpenChannel), so the place shows.
    private func openPlace(_ screen: PlaceLink.Screen) {
        if sheet == .search || sheet?.isCanvasSearch == true || sheet?.isPageSearch == true { sheet = nil }
        jumpShown = false
        controller.canvasLink = nil
        controller.pageLink = nil
        controller.driveLink = nil
        switch screen {
        case .list(let id): nav.landList(id)
        case .dms: nav.landDms()
        case .activity: nav.landActivity()
        }
    }

    /// 「移動・検索」 (the home's entry, ⌘K): on the phone the 検索 tab, emptied and its field focused (MOBILE_UI.md §6.2,
    /// 2026-10-27); in the split the full-screen cover as before.
    private func openJump() {
        if nav.layout == .tabs { nav.openSearch() } else { jumpShown = true }
    }

    /// The hardware keyboard's shortcuts (KeyCommand), only with nothing presented over the screen.
    private func keyCommand(_ command: KeyCommand) {
        guard sheet == nil, !jumpShown, !nav.youSheet, !myStatusShown else { return }
        switch command {
        case .jump: openJump()
        case .compose: sheet = .compose
        case .search: if nav.layout == .tabs { nav.openSearch() } else { sheet = .search }
        case .back: nav.back()
        case .closeThread: if nav.layout == .split { nav.openThread = nil }
        }
    }

    // MARK: the phone's tabs

    private var tabView: some View {
        TabView(selection: Binding(get: { nav.tab }, set: { selected in
            // Tapping the open tab again (where SwiftUI still reports it): back to its first screen. The 検索 tab's is
            // `TabReselectProbe`'s alone, which knows where the tab was as the tap began.
            if selected == nav.tab, selected != .search {
                _ = nav.reselect(selected)
                if selected == .you { youPath = [] }
            }
            nav.tab = selected
        })) {
            homeTab
                .tabItem { Label("ホーム", systemImage: "house") }
                .badge(TabBadges.homeDot(Array(store.channels.values), meId: store.me?.id, timesDefault: store.me?.timesDefault ?? "mentions") ? " " : nil) // a dot, no number
                .tag(MainTab.home)
            dmTab
                .tabItem { Label("DM", systemImage: "bubble.left.and.bubble.right") }
                .badge(TabBadges.dms(Array(store.channels.values), meId: store.me?.id))
                .tag(MainTab.dms)
            activityTab
                .tabItem { Label(ActivityRules.title, systemImage: "bell") }
                .badge(activityBadge.count)
                .tag(MainTab.activity)
            // 2026-10-27 (MOBILE_UI.md §6.2): the message search as a tab, on a stack of its own. Not `Tab(role:
            // .search)`: iOS 26 draws that one apart at the bar's end, and the order is ホーム・DM・アクティビティ・検索・自分.
            SearchTabView(controller: controller, path: $nav.searchPath, command: nav.searchCommand)
                .environment(\.screenTab, .search) // M238 (FocusHold)
                .tabItem { Label("検索", systemImage: "magnifyingglass") }
                .tag(MainTab.search)
            YouView(controller: controller, path: $youPath, onOpenAttendance: openAttendance)
                .tabItem { Label("自分", systemImage: "person.crop.circle") }
                .tag(MainTab.you)
        }
        // M39: the activity badge is red only with a mention among its items.
        .background(TabBadgeTint(index: 2, count: activityBadge.count, mention: activityBadge.mention))
        // The selected tab tapped again: back to its first screen; the 検索 tab already there focuses its field.
        .background(TabReselectProbe(onTouch: { reselect.searchAtRoot = nav.searchPath.isEmpty }, onReselect: { index in
            guard MainTab.order.indices.contains(index) else { return }
            let tab = MainTab.order[index]
            if tab == .search && !reselect.searchAtRoot {
                nav.searchPath = [] // UIKit pops it too; never a focus with this tap
            } else {
                _ = nav.reselect(tab)
            }
            if tab == .you { youPath = [] }
        }))
        .overlay { forwardSwipeOverlay }
    }

    // MARK: the left swipe on a tab's root (issue #1, MOBILE_UI.md §5.1)

    /// The conversation a left swipe on `tab`'s root brings back, if any (not with a sheet or 移動・検索 over the screen).
    private func forwardTarget(_ tab: MainTab) -> String? {
        guard nav.layout == .tabs, sheet == nil, !jumpShown else { return nil }
        return SwipeNav.forwardTarget(tab: tab, path: nav.paths[tab] ?? [], last: lastConversations) { store.channel($0) != nil }
    }

    /// The recognizer on `tab`'s navigation (ForwardSwipeProbe), as the background of its root screen.
    private func forwardProbe(_ tab: MainTab) -> some View {
        ForwardSwipeProbe(canForward: forwardTarget(tab) != nil, enabled: swipeNavigation, onChange: { shift in
            if forwardSwipe == nil, let id = forwardTarget(tab) { forwardSwipe = ForwardSwipe(tab: tab, channelId: id) }
            forwardSwipe?.shift = shift
        }, onEnd: { complete in finishForwardSwipe(complete) })
    }

    /// Let go: the page slides the rest of the way and the conversation is pushed under it without an animation (then
    /// the page goes), or it slides back out.
    private func finishForwardSwipe(_ complete: Bool) {
        guard let swipe = forwardSwipe else { return }
        guard complete else {
            withAnimation(.easeOut(duration: 0.2)) { forwardSwipe?.shift = 1 } completion: { forwardSwipe = nil }
            return
        }
        withAnimation(.easeOut(duration: 0.2)) { forwardSwipe?.shift = 0 } completion: {
            var transaction = Transaction()
            transaction.disablesAnimations = true
            withTransaction(transaction) { nav.paths[swipe.tab, default: []].append(.channel(swipe.channelId)) }
            // The conversation draws under the page first; the page then fades out over it.
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                withAnimation(.easeOut(duration: 0.15)) { forwardSwipe = nil }
            }
        }
    }

    @ViewBuilder
    private var forwardSwipeOverlay: some View {
        if let swipe = forwardSwipe, let channel = store.channel(swipe.channelId) {
            GeometryReader { geometry in
                ZStack(alignment: .topLeading) {
                    Color.black.opacity(SwipeNav.scrimOpacity(shift: swipe.shift)).ignoresSafeArea()
                    ForwardSwipePage(title: channelTitle(channel, store: store))
                        .background(Color(.systemBackground).ignoresSafeArea())
                        .shadow(color: .black.opacity(0.16), radius: 8, x: -3)
                        .offset(x: swipe.shift * geometry.size.width)
                }
            }
            .allowsHitTesting(false)
            .accessibilityHidden(true)
        }
    }

    private var homeTab: some View {
        NavigationStack(path: path(.home)) {
            homeList(sidebar: false)
                .background(forwardProbe(.home))
                .navigationDestination(for: MainRoute.self) { route in screen(route, on: .home) }
        }
        .environment(\.screenTab, .home) // also for what the screens push themselves (a thread over its conversation)
    }

    /// The home's list: the home tab's first screen, or the split's sidebar.
    private func homeList(sidebar: Bool) -> some View {
        ChannelListView(controller: controller, selection: $homeSelection, onJump: openJump, onAllDms: {
            if sidebar {
                nav.select(.list(MainNavigation.dmsId))
            } else {
                nav.paths[.dms] = []
                nav.tab = .dms
            }
        }, current: sidebar ? sidebarCurrent : nil,
           activity: sidebar ? .init(count: activityBadge.count, mention: activityBadge.mention, selected: nav.sidebarSelection == .list(MainNavigation.activityId),
                                     open: { nav.select(.list(MainNavigation.activityId)) }) : nil,
           onSearch: sidebar ? { sheet = .search } : nil)
        .overlay(alignment: .bottomTrailing) { composeButton }
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { homeWidth = $0 }
        .navigationTitle(controller.workspaceName)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            // M16c / M37: the workspace on screen; with two or more, a tap opens the switcher.
            // PRESENCE.md §9.1: my 在室状況 pill right beside the name (while the board is on for me).
            ToolbarItem(placement: .principal) {
                HomeHeaderTitle(controller: controller, room: AttendanceRules.headerRoom(barWidth: homeWidth), onSwitch: { sheet = .workspaces },
                                onOpenBoard: openAttendance)
            }
            // M38: my picture (to the 自分 tab) with my presence, and the connection while it is down. Without the
            // glass circle iOS 26 puts behind a bar item: a rounded-square picture in a circle looked odd, and the
            // glass washed the badge's colour out (testers, 2026-09-30).
            if #available(iOS 26.0, *) {
                ToolbarItem(placement: .topBarLeading) {
                    HomeAvatarButton(controller: controller, status: status) { myStatusShown = true }
                }
                .sharedBackgroundVisibility(.hidden)
            } else {
                ToolbarItem(placement: .topBarLeading) {
                    HomeAvatarButton(controller: controller, status: status) { myStatusShown = true }
                }
            }
            ToolbarItem(placement: .topBarTrailing) { homeMenu }
        }
        .alert("すべて既読にしますか？", isPresented: $confirmMarkAll) {
            Button("既読にする") { Task { await controller.markAllRead() } }
            Button("キャンセル", role: .cancel) {}
        } message: {
            Text("すべてのチャンネルと DM の未読がなくなります。")
        }
    }

    /// The sidebar row of the detail column's first screen (a conversation, or one of the lists).
    private var sidebarCurrent: String? {
        switch nav.sidebarSelection {
        case .channel(let id)?: id
        case .list(let id)?: id
        case .thread(let id, _)?: id
        case .page?: DocsView.selectionId
        case .drive?: DriveLocationsView.selectionId
        case .lending?: LendingView.selectionId
        case nil: nil
        }
    }

    /// 自分 (the tab, or the sheet over the split), at its first screen or at `route` (the quick status menu's rows).
    private func openYou(_ route: YouRoute? = nil) {
        youPath = route.map { [$0] } ?? []
        if nav.layout == .split { nav.youSheet = true } else { nav.tab = .you }
    }

    /// The pill's 「在室状況を開く」 (the home header or 自分): the page alone on the home tab, or in the detail column.
    private func openAttendance() {
        if nav.layout == .split {
            nav.youSheet = false
            nav.select(.list(AttendanceView.selectionId))
        } else {
            nav.paths[.home] = [.list(AttendanceView.selectionId)]
            nav.tab = .home
        }
    }

    /// M37 (1): the home's ⋯ (MOBILE_UI.md §6.1), with what the old ＋ menu had.
    private var homeMenu: some View {
        Menu {
            Button("すべて既読にする", systemImage: "checkmark.circle") { confirmMarkAll = true }
            Toggle(isOn: $groupUnread) { Label("未読をまとめる", systemImage: "tray.full") }
            Divider()
            // M244: a guest browses too (the channels open to guests), but creates none.
            Button("チャンネルを探す", systemImage: "safari") { sheet = .browse }
            if !controller.isGuest {
                Button("チャンネルを作成", systemImage: "number") { sheet = .newChannel }
            }
            Button("メンバー一覧", systemImage: "person.3") { sheet = .directory }
            Divider()
            Button("ダイレクトメッセージ", systemImage: "person.2") { sheet = .newDm }
            Button("新しいセクション", systemImage: "folder.badge.plus") { sheet = .newSection }
        } label: {
            Image(systemName: "ellipsis")
        }
        .accessibilityLabel("その他")
    }

    /// M37 (6): ✏️ 新しいメッセージ, bottom right over the list (the tab bar is below it).
    private var composeButton: some View {
        Button { sheet = .compose } label: {
            Image(systemName: "square.and.pencil")
                .font(.system(size: 22, weight: .semibold))
                .foregroundStyle(.white)
                .frame(width: 56, height: 56)
                .background(themeColors.solid, in: Circle())
                .shadow(color: .black.opacity(0.22), radius: 6, y: 3)
        }
        .buttonStyle(.plain)
        .hoverEffect(.lift)
        .padding(.trailing, 16)
        .padding(.bottom, 16)
        .accessibilityLabel("新しいメッセージ")
    }

    private var dmTab: some View {
        NavigationStack(path: path(.dms)) {
            dmList(on: .dms)
                .background(forwardProbe(.dms))
                .navigationDestination(for: MainRoute.self) { route in screen(route, on: .dms) }
        }
        .environment(\.screenTab, .dms)
    }

    private func dmList(on tab: MainTab) -> some View {
        DMListView(controller: controller, onOpen: { push(.channel($0), on: tab) }, onNew: { sheet = .newDm })
    }

    private var activityTab: some View {
        NavigationStack(path: path(.activity)) {
            activityList(on: .activity)
                .background(forwardProbe(.activity))
                .navigationDestination(for: MainRoute.self) { route in screen(route, on: .activity) }
        }
        .environment(\.screenTab, .activity)
    }

    private func activityList(on tab: MainTab) -> some View {
        ActivityView(controller: controller, onOpenMention: { message in
            Task { if await controller.revealMessage(message) { showFromActivity(message, on: tab) } }
        }, onOpenItem: { item in
            // M122: a page that mentions me or was shared with me: the page on this tab's stack. M227: a comment's
            // opens the page's comments at its thread.
            if let page = item.page {
                if let threadId = page.threadId { controller.wiki?.comments.requestThread(pageId: page.pageId, threadId: threadId) }
                nav.openPage(page.pageId, on: tab)
                return
            }
            // M171: an equipment notice opens its loan (else the item, else the overdue list) on this tab's stack.
            if let lending = item.lending {
                nav.push(.lending(LendingRules.target(loanId: lending.loanId, itemId: lending.lendingItemId)), on: tab)
                return
            }
            // M112: a reservation notice opens 「予約」 on this tab's stack.
            if item.reservation != nil {
                if nav.layout == .split { nav.landList(ReservationsView.selectionId) } else { nav.paths[tab, default: []].append(.list(ReservationsView.selectionId)) }
                return
            }
            // M77: a canvas, in its conversation's 「キャンバス」 tab on this tab's stack (Back: the activity), or its
            // own sheet for a conversation I am not in.
            if let canvas = item.canvas {
                Task { if await controller.openActivityCanvas(item) { show(canvas.channelId, parentId: nil, on: tab) } }
                return
            }
            // M39: the message in its conversation, a reply in its thread (alone: Back returns here), on this tab's stack.
            guard let message = item.message else { return }
            Task { if await controller.revealMessage(message) { showFromActivity(message, on: tab) } }
        }, onOpenThreadConversation: { showThreadConversation($0, on: tab) })
    }

    // MARK: the iPad's split (MOBILE_UI.md §13)

    private var splitView: some View {
        NavigationSplitView(columnVisibility: $columns) {
            homeList(sidebar: true)
                .navigationSplitViewColumnWidth(min: 280, ideal: 320, max: 400)
                // The sidebar's own buttons instead of the system's toggle (MOBILE_UI.md §13.4): on iOS 26 the system
                // puts no 「サイドバーを表示」 in the detail column's bar while that column carries the thread pane's
                // inspector, so a hidden sidebar could not be brought back. Hide here, show from every detail screen
                // (`SidebarShowButton`). ⌃⌘S is the system's (`SidebarCommands` in ChikuwaChatApp).
                .toolbar(removing: .sidebarToggle)
                .toolbar {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button("サイドバーを非表示", systemImage: "sidebar.left") { withAnimation { columns = .detailOnly } }
                            .labelStyle(.iconOnly)
                    }
                }
        } detail: {
            NavigationStack(path: Binding(get: { Array(nav.split.dropFirst()) }, set: { tail in
                splitStackWrites.tail = tail
                nav.split = Array(nav.split.prefix(1)) + tail
            })) {
                Group {
                    if let root = nav.split.first {
                        screen(root, on: .home).id(root)
                            .modifier(SidebarShowButton(columns: $columns))
                    } else {
                        ContentUnavailableView("会話を選んでください", systemImage: "bubble.left.and.bubble.right",
                                               description: Text("左の一覧からチャンネルや DM を開きます。⌘K で移動・検索、⌘N で新しいメッセージ。"))
                            .modifier(SidebarShowButton(columns: $columns))
                    }
                }
                .navigationDestination(for: MainRoute.self) { route in
                    screen(route, on: .home).modifier(SidebarShowButton(columns: $columns))
                }
            }
            .id(splitStackGeneration)
            .environment(\.threadInPane, true)
            .environment(\.screenTab, .home)
            // The front conversation's thread, in a pane beside it (Slack's right panel); the conversation stays read.
            // Not shown while the window is compact (a fold, a narrower window, before the layout follows): a compact
            // inspector is a sheet, which stayed over the screens, empty, after the layout changed (iPhone Duo, MOBILE_UI.md
            // §26). Closed by the system for that change, its thread stays open: the phone's layout opens it again over
            // its conversation (MainNavigation.setLayout); only a close in the split closes it.
            .inspector(isPresented: Binding(get: { paneThread != nil && !paneLeaving && sizeClass == .regular && windowSizeClass != .compact }, set: { shown in
                if !shown, MainLayout.of(windowSizeClass ?? sizeClass, width: windowWidth) == .split { nav.openThread = nil }
            })) {
                threadPane
            }
        }
        .navigationSplitViewStyle(.balanced)
        // Several screens taken off the detail column's path at once (a breadcrumb, the sidebar deep in a stack): its
        // NavigationStack does not follow such a change, so it is built again on the new path.
        .onChange(of: nav.split) { old, new in
            let fromStack = splitStackWrites.tail == Array(new.dropFirst())
            splitStackWrites.tail = nil
            if !fromStack, MainNavigation.splitStackRebuilds(from: old, to: new) { splitStackGeneration += 1 }
        }
        .onGeometryChange(for: CGFloat.self, of: { $0.size.width }) { width in splitWidth = width }
        // Sidebar, conversation and thread need about 1180 pt; narrower (portrait) the sidebar steps aside while the
        // pane is open and comes back with its close — unless it was changed by hand meanwhile (SidebarVisibility).
        .onChange(of: PaneRoom(thread: paneThread != nil, width: splitWidth)) { _, room in
            if let next = sidebar.room(thread: room.thread, width: room.width, columns: columns) { columns = next }
        }
        .onChange(of: columns) { _, new in
            sidebar.changed(to: new, paneOpen: paneThread != nil)
        }
        .sheet(isPresented: $nav.youSheet) {
            YouView(controller: controller, path: $youPath, onClose: { nav.youSheet = false }, onOpenAttendance: openAttendance)
        }
    }

    /// 「サイドバーを表示」 at the start of a detail screen's bar while the sidebar is put away (by hand, or for the
    /// thread pane): the system's toggle is removed (see `splitView`).
    private struct SidebarShowButton: ViewModifier {
        @Binding var columns: NavigationSplitViewVisibility

        func body(content: Content) -> some View {
            content.toolbar {
                if columns == .detailOnly {
                    ToolbarItem(placement: .topBarLeading) {
                        Button("サイドバーを表示", systemImage: "sidebar.left") { withAnimation { columns = .all } }
                            .labelStyle(.iconOnly)
                    }
                }
            }
        }
    }

    private struct PaneRoom: Equatable {
        let thread: Bool
        let width: CGFloat
    }

    /// The thread the split's pane shows: the one open in the conversation in front, while that conversation is there.
    private var paneThread: ThreadRef? {
        guard nav.layout == .split, let open = nav.openThread, open.channelId == nav.frontChannelId,
              store.channel(open.channelId) != nil else { return nil }
        return open
    }

    /// The split's thread pane (MOBILE_UI.md §13). The inspector shares the detail column's bar (the thread's follow
    /// and ⋯ go to its end, over the pane), so the pane says what it is and closes from a header row of its own.
    @ViewBuilder
    private var threadPane: some View {
        if let thread = paneThread {
            VStack(spacing: 0) {
                HStack(spacing: 8) {
                    VStack(alignment: .leading, spacing: 1) {
                        Text("スレッド").font(.headline)
                        if let channel = store.channel(thread.channelId) {
                            // The conversation beside it: its parent revealed there, the thread stays open (§6.7).
                            let title = channelTitle(channel, store: store)
                            if store.deletedThreadRoots.contains(thread.parentId) {
                                Text(title).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                            } else {
                                Button {
                                    Task { _ = await controller.revealMessage(id: thread.parentId, channelId: thread.channelId, parentId: nil) }
                                } label: {
                                    HStack(spacing: 2) {
                                        Text(title).lineLimit(1)
                                        Image(systemName: "chevron.right").font(.caption2.weight(.semibold))
                                    }
                                    .font(.caption)
                                    .foregroundStyle(.tint)
                                    .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)
                                .hoverEffect(.highlight)
                                .accessibilityLabel(Text("\(title) を開く"))
                            }
                        }
                    }
                    Spacer(minLength: 0)
                    Button { nav.openThread = nil } label: {
                        Image(systemName: "xmark").font(.body.weight(.semibold)).frame(width: 36, height: 36).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(.secondary)
                    .hoverEffect(.highlight)
                    .accessibilityLabel("スレッドを閉じる")
                }
                .padding(.leading, 16)
                .padding(.trailing, 8)
                .padding(.vertical, 6)
                Divider()
                ThreadView(controller: controller, channelId: thread.channelId, parentId: thread.parentId, onClose: { nav.openThread = nil })
            }
            .environment(\.screenTab, .home) // the detail column's (M238)
            .id(thread.parentId)
            .inspectorColumnWidth(min: 340, ideal: 400, max: 520)
        }
    }

    /// A screen of a tab's stack (or the detail column's): a list, or a conversation (or its preview), a thread or a page
    /// without the tab bar (`MainRoute.hidesTabBar`).
    private func screen(_ route: MainRoute, on tab: MainTab) -> some View {
        screenContent(route, on: tab).modifier(HidesTabBar(when: route.hidesTabBar))
            .environment(\.screenTab, tab) // M238: the reveals for this tab's screens (FocusHold)
    }

    @ViewBuilder
    private func screenContent(_ route: MainRoute, on tab: MainTab) -> some View {
        switch route {
        case .list(let id): list(id, on: tab)
        case .page(let pageId):
            // M122: a wiki page; its links, breadcrumbs and child pages go on this stack.
            WikiPageScreen(controller: controller, pageId: pageId, onOpenPage: { nav.openPage($0, on: tab) })
                .id(pageId)
        case .drive(let folderId):
            // M166: a drive's folder; its folders (and the steps of its path) go on this stack.
            DriveFolderView(controller: controller, folderId: folderId, onOpenFolder: { nav.openDriveFolder($0, on: tab) })
                .id(folderId)
        case .lending(let screen):
            // M171: an item, a loan, the overdue or the active loans of 「備品」; their rows go on this stack.
            LendingScreenView(controller: controller, screen: screen)
        case .thread(let channelId, let parentId):
            // Pushed with its conversation under it (MainNavigation.show / land): Back goes to the conversation. From the
            // activity it is pushed alone (MainNavigation.showFromActivity): Back goes to the activity.
            if store.channel(channelId) != nil {
                ThreadView(controller: controller, channelId: channelId, parentId: parentId, onOpenConversation: {
                    openThreadConversation(channelId, parentId: parentId, on: tab)
                })
            } else {
                ContentUnavailableView("会話が見つかりません", systemImage: "bubble.left.and.bubble.right")
            }
        case .channel(let id):
            if let channel = store.channel(id) {
                Group {
                    if !channel.isMember && channel.channel.type == "public" && !controller.isGuest {
                        // M27: a public channel I have not joined is read before joining (Slack); joining shows the channel.
                        ChannelPreviewView(controller: controller, channelId: channel.id, focusMessageId: previewMessageId).id("preview " + channel.id)
                    } else {
                        // View state resets; conversation drafts live in the persistent Store.
                        ChannelView(controller: controller, channelId: channel.id, pendingThreadId: Binding(
                            get: { nav.pendingThread?.channelId == id ? nav.pendingThread?.parentId : nil },
                            set: { value in if value == nil, nav.pendingThread?.channelId == id { nav.pendingThread = nil } }),
                            onThreadChange: { parentId in
                                // Only the front conversation's thread is carried across a change of layout.
                                guard nav.frontChannelId == id else { return }
                                nav.openThread = parentId.map { ThreadRef(channelId: id, parentId: $0) }
                            })
                            .id(channel.id)
                    }
                }
            } else {
                ContentUnavailableView("会話が見つかりません", systemImage: "bubble.left.and.bubble.right")
            }
        }
    }

    /// The lists the home screen's chips open (threads, saved, reminders, files, drafts; mentions from anywhere).
    @ViewBuilder
    private func list(_ id: String, on tab: MainTab) -> some View {
        switch id {
        case MainNavigation.dmsId: dmList(on: tab)
        case MainNavigation.activityId: activityList(on: tab)
        case ThreadsListView.selectionId:
            ThreadsListView(controller: controller, onOpenConversation: { showThreadConversation($0, on: tab) })
        case TimesFeedView.selectionId:
            // L8: a row shows its message in the channel (a reply shared there too, as the channel's row), on this stack.
            TimesFeedView(controller: controller, onOpen: { message in
                let parentId = message.alsoInChannel ? nil : message.parentId
                Task {
                    if await controller.revealMessage(id: message.id, channelId: message.channelId, parentId: parentId) {
                        show(message.channelId, parentId: parentId, on: tab)
                    }
                }
            }, onOpenChannel: { id in show(id, parentId: nil, on: tab) })
        case SavedView.selectionId:
            SavedView(controller: controller) { message in
                Task { if await controller.revealMessage(message) { show(message.channelId, parentId: message.parentId, on: tab) } }
            }
        case MentionsView.selectionId:
            MentionsView(controller: controller) { message in
                Task { if await controller.revealMessage(message) { show(message.channelId, parentId: message.parentId, on: tab) } }
            }
        case RemindersView.selectionId:
            RemindersView(controller: controller) { row in
                // M233: a page's date opens the page (over everything, as a page link), a message's the message.
                if let pageId = row.pageId {
                    controller.pageLink = PageLinkTarget(id: pageId)
                } else if let messageId = row.messageId {
                    Task { await controller.openPermalink(messageId) }
                }
            }
        case CalendarView.selectionId:
            CalendarView(controller: controller)  // M52
        case MyTasksView.selectionId:
            MyTasksView(controller: controller) { channelId in  // M56: 「自分の担当」's channel name opens its 「タスク」 tab
                controller.taskOpen = TaskOpen(taskId: nil, channelId: channelId)
                show(channelId, parentId: nil, on: tab)
            }
        case DeadlinesView.selectionId:
            DeadlinesView(controller: controller)  // M86: a row opens the deadline over the list, on this stack
        case ReservationsView.selectionId:
            ReservationsView(controller: controller)  // M112
        case LendingView.selectionId:
            LendingView(controller: controller)  // M171: its rows push .lending screens on this stack
        case AttendanceView.selectionId:
            AttendanceView(controller: controller)  // M140
        case ActionsView.selectionId:
            ActionsView(controller: controller)  // M143
        case FilesView.selectionId:
            FilesView(controller: controller) { messageId, channelId, parentId in
                Task {
                    if await controller.revealMessage(id: messageId, channelId: channelId, parentId: parentId) { show(channelId, parentId: parentId, on: tab) }
                }
            }
        case DraftsView.selectionId:
            DraftsView(controller: controller) { channelId, parentId in show(channelId, parentId: parentId, on: tab) }
        case DriveLocationsView.selectionId:
            // M166 (docs/DRIVE.md §26): the drives; a drive's top folder goes on this stack.
            DriveLocationsView(controller: controller, onOpenFolder: { nav.openDriveFolder($0, on: tab) })
        case DocsView.selectionId:
            // M122: the wiki's tree; a page goes on this stack.
            DocsView(controller: controller, onOpen: { nav.openPage($0, on: tab) }, onSearch: { params in sheet = .pageSearch(params) })
        case CanvasesView.selectionId:
            // M78: a canvas in its conversation's 「キャンバス」 tab on this stack (Back: the list), or its own sheet for a
            // conversation not on this device.
            CanvasesView(controller: controller, onOpen: { canvas in
                Task { if await controller.openListedCanvas(canvas) { show(canvas.channelId, parentId: nil, on: tab) } }
            }, onSearch: { params in sheet = .canvasSearch(params) })
        default:
            EmptyView()
        }
    }
}

/// Where the 検索 tab was as a tap on the tab bar began (TabReselectProbe): UIKit pops the stack before the tap is
/// reported, and a tap that popped must not also focus the field.
private final class ReselectSnapshot {
    var searchAtRoot = true
}

/// The path the split's detail NavigationStack last set itself (a Back, its long-press menu, a NavigationLink).
private final class SplitStackWrites {
    var tail: [MainRoute]?
}

private extension MainView.Sheet {
    var isCanvasSearch: Bool { if case .canvasSearch = self { true } else { false } }
    var isPageSearch: Bool { if case .pageSearch = self { true } else { false } }
}

private extension String {
    /// A selection naming one of the lists rather than a conversation.
    var isListId: Bool {
        [DraftsView.selectionId, FilesView.selectionId, MentionsView.selectionId, RemindersView.selectionId,
         SavedView.selectionId, ThreadsListView.selectionId, CalendarView.selectionId, MyTasksView.selectionId,
         TimesFeedView.selectionId, CanvasesView.selectionId, DeadlinesView.selectionId, ReservationsView.selectionId,
         DocsView.selectionId, AttendanceView.selectionId, ActionsView.selectionId, DriveLocationsView.selectionId,
         LendingView.selectionId].contains(self)
    }
}

/// What the badge on my picture at the home's top left says (M38): my presence as others see it while connected
/// (取り込み中's red dot over it, PRESENCE.md §11.5; then the quiet hours' bell; then the grey ring of オフライン表示),
/// else the connection, which the green dot it replaced stood for alone.
enum HomeAvatarBadge: Equatable {
    case online, away, dnd, quiet, invisible, connecting, offline, none

    /// `presence`: my look (Store.presenceOf, "dnd" while my pause runs); `quiet`: the quiet hours hold my pushes now;
    /// `invisible`: I chose オフライン表示.
    static func of(status: EngineStatus, presence: String, quiet: Bool = false, invisible: Bool = false) -> HomeAvatarBadge {
        switch status {
        case .offline: return .offline
        case .connecting: return .connecting
        case .online:
            if presence == "dnd" { return .dnd }
            if quiet { return .quiet }
            if invisible { return .invisible }
            return presence == "online" ? .online : presence == "away" ? .away : .none
        case .idle, .signedOut: return .none
        }
    }

    /// What VoiceOver says after 「自分のステータスを変える」.
    var spoken: String? {
        switch self {
        case .online: tr("オンライン")
        case .away: tr("離席中")
        case .dnd: tr("取り込み中")
        case .quiet: tr("通知を一時停止中")
        case .invisible: tr("オフライン表示")
        case .connecting: tr("接続中")
        case .offline: tr("オフライン、再接続中")
        case .none: nil
        }
    }

    /// The picture fades while the connection is down.
    var disconnected: Bool { self == .offline || self == .connecting }
}

/// M38: the home's top left: my picture, a tap to the quick status menu (PRESENCE.md §11.7, whose 設定 leads to 自分),
/// and a badge at its bottom right (HomeAvatarBadge). While the connection is down the picture fades and the badge is
/// an orange ring; the strip at the top (ConnectionBanner) says it in words after 2 s.
struct HomeAvatarButton: View {
    @Bindable var controller: AppController
    let status: EngineStatus
    let action: () -> Void
    static let size: CGFloat = 30

    var body: some View {
        let store = controller.store
        let meId = store.me?.id ?? ""
        let me = store.currentMe
        let quiet = me?.quietHours.map { DND.inQuietHours($0) } ?? false
        let badge = HomeAvatarBadge.of(status: status, presence: store.presenceOf(meId), quiet: quiet,
                                       invisible: PresenceRules.myChoice(me) == .invisible)
        Button(action: action) {
            let hole = Self.hole(badge)
            AvatarView(id: meId, name: store.me?.displayName ?? "?", size: Self.size)
                .opacity(badge.disconnected ? 0.5 : 1)
                // The badge sits in a hole cut out of the picture (badgeHole): the bar behind is its ring, and the
                // picture does not show through it where iOS 26's bar blends what it draws.
                .badgeHole(dot: hole.dot, gap: hole.gap, offset: hole.offset)
                .overlay(alignment: .bottomTrailing) { dot(badge, side: hole.dot).offset(x: hole.offset, y: hole.offset) }
                .padding(3)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(badge.spoken.map { tr("自分のステータスを変える（\($0)）") } ?? tr("自分のステータスを変える"))
    }

    /// The badge's diameter, the ring around it (the hole is that much wider) and how far it sits past the corner.
    private static func hole(_ badge: HomeAvatarBadge) -> (dot: CGFloat, gap: CGFloat, offset: CGFloat) {
        switch badge {
        case .online, .away, .dnd, .invisible, .connecting: (9, 2, 2)
        case .quiet: (11, 2, 2)
        case .offline: (11, 0, 3)  // an orange ring right on the faded picture
        case .none: (0, 0, 0)
        }
    }

    @ViewBuilder
    private func dot(_ badge: HomeAvatarBadge, side: CGFloat) -> some View {
        switch badge {
        case .online, .away, .dnd, .invisible:
            PresenceDot(style: badge == .online ? .online : badge == .away ? .away : badge == .dnd ? .dnd : .offline, side: side)
        case .quiet:
            Image(systemName: "bell.slash.fill")
                .font(.system(size: 7, weight: .bold)).foregroundStyle(.white)
                .frame(width: side, height: side)
                .background(Color.gray, in: Circle())
        case .offline:
            Circle().strokeBorder(Color.orange, lineWidth: 2.5)
                .frame(width: side, height: side)
        case .connecting:
            Circle().fill(Color.gray)
                .frame(width: side, height: side)
        case .none:
            EmptyView()
        }
    }
}

/// Thin strip at the top while the socket stays down. A reconnect that finishes within `grace` (launch, return
/// from the background) shows nothing: the strip would only flash and push the screen down and back. Once shown,
/// it follows the status until the socket is live again (same 2 s on every client).
struct ConnectionBanner: View {
    let status: EngineStatus
    static let grace: Duration = .seconds(2)
    @State private var shown: EngineStatus?

    var body: some View {
        Group {
            switch shown {
            case .connecting: strip(tr("サーバに接続しています…"), color: .accentColor)
            case .offline: strip(tr("オフラインです。再接続を待っています…"), color: .orange)
            default: EmptyView()
            }
        }
        .animation(.easeInOut(duration: 0.2), value: shown)
        .task(id: status) {
            guard status == .connecting || status == .offline else {
                shown = nil
                return
            }
            if shown == nil {
                try? await Task.sleep(for: Self.grace)
                if Task.isCancelled { return }
            }
            shown = status
        }
    }

    private func strip(_ text: String, color: Color) -> some View {
        Text(text)
            .font(.caption)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 4)
            .background(color)
            .foregroundStyle(.white)
    }
}

/// Transient error banner for actions that fail after login (edit, upload, settings…).
struct ErrorToast: View {
    @Bindable var controller: AppController

    var body: some View {
        if let message = controller.error {
            HStack(spacing: 12) {
                Text(message).font(.footnote)
                Spacer(minLength: 0)
                Button { controller.error = nil } label: { Image(systemName: "xmark") }
                    .accessibilityLabel("閉じる")
            }
            .padding(12)
            .foregroundStyle(.white)
            .background(Color.red.opacity(0.92), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .padding()
            .task(id: message) {
                try? await Task.sleep(for: .seconds(6))
                if controller.error == message { controller.error = nil }
            }
        }
    }
}

@MainActor
func channelTitle(_ channel: ChannelState, store: Store) -> String {
    if !channel.channel.isDm { return "#\(channel.channel.name ?? "")" }
    let others = (channel.channel.dmUserIds ?? []).filter { $0 != store.me?.id }
    // A DM with only me (notes to self) goes by my own name, as in Slack and Mattermost.
    if others.isEmpty { return store.me.map { $0.displayName.isEmpty ? $0.username : $0.displayName } ?? "…" }
    return others.map { store.users[$0]?.displayName ?? "…" }.joined(separator: ", ")
}

/// Muted when the level is "none" or a timed mute is active.
@MainActor
func isMuted(_ channel: ChannelState) -> Bool { channel.isMuted }

