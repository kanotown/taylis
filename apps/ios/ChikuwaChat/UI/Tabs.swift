import SwiftUI

/// M34 (MOBILE_UI.md §5): the phone's tabs, each with its own stack of screens. 「検索」 (2026-10-27, §6.2) is the
/// message search (SearchView) on a stack of its own (`MainNavigation.searchPath`).
enum MainTab: Hashable {
    case home, dms, activity, search, you

    /// The bar's order (its item indices).
    static let order: [MainTab] = [.home, .dms, .activity, .search, .you]
}

/// A screen on a tab's stack: a conversation (a channel or a DM, or a public channel's preview), or one of the lists
/// (its `selectionId`: threads, saved, files, drafts, reminders, mentions), or a thread over its conversation: a reply
/// opened from a list or a notification pushes both at once (the phone's stacks only; the split shows it in its pane).
enum MainRoute: Hashable {
    case channel(String)
    case list(String)
    case thread(channelId: String, parentId: String)
    /// M122: a wiki page (docs/WIKI.md §9.2), over 「ドキュメント」 or wherever it was opened.
    case page(String)
    /// M166 (docs/DRIVE.md §26): a drive's folder, over 「ドライブ」 (each folder opened goes on the stack: Back is up).
    case drive(String)
    /// M171 (docs/LENDING.md §12.3): a screen of 「備品」 over its list (an item, a loan, the overdue or active loans).
    case lending(LendingScreen)

    /// The tab bar shows on the lists and leaves inside a conversation (or its preview), a thread and a wiki page, from
    /// every entry (MOBILE_UI.md §5; 2026-10-27: a thread from the home's 「スレッド」 kept it).
    var hidesTabBar: Bool {
        switch self {
        case .channel, .thread, .page: true
        case .list, .drive, .lending: false
        }
    }
}

/// The tab badges (the same rules on the three clients, IMPLEMENTATION_PLAN.md M34 (6)). Pure over the store's
/// conversations; the unread rule itself is ChannelState.hasUnread (unchanged).
enum TabBadges {
    /// DM: the conversations with someone (or myself) that count as unread (a DM is never a times: my times
    /// setting does not matter).
    static func dms(_ channels: [ChannelState], meId: String?, now: Date = Date()) -> Int {
        channels.filter { $0.isMember && $0.channel.isDm && $0.hasUnread(meId: meId, timesDefault: "mentions", now: now) }.count
    }

    /// Activity. Stage B (M39, the server sends `activity`): its unread items, red with a mention among them. Stage A (a
    /// server before M39): followed threads with unread replies, plus channels (not DMs) where I am mentioned; red with
    /// a mention.
    static func activity(_ channels: [ChannelState], threads: ThreadSummary, activity: ActivitySummary? = nil) -> (count: Int, mention: Bool) {
        if let activity { return (activity.unreadCount, activity.unreadCount > 0 && activity.mentionUnread) }
        let mentioned = channels.filter { $0.isMember && !$0.channel.isDm && $0.mentionCount > 0 }.count
        return (threads.unreadCount + mentioned, mentioned > 0 || threads.mentionCount > 0)
    }

    /// Home: a dot while a channel (not a DM) counts as unread.
    static func homeDot(_ channels: [ChannelState], meId: String?, timesDefault: String = "mentions", now: Date = Date()) -> Bool {
        // Not an archived channel: the home list does not show it, so its dot would point at nothing.
        channels.contains { $0.isMember && !$0.channel.archived && !$0.channel.isDm && $0.hasUnread(meId: meId, timesDefault: timesDefault, now: now) }
    }
}

/// M34 (MOBILE_UI.md §6.3): the DM tab's list and its time labels.
enum DMList {
    /// M118: the pinned ones first, oldest pin first (`pins`, bootstrap's `dm_pins`); then my DM with myself (unless
    /// pinned), then the newest conversation first.
    /// M141: closed ones (`closed`, SYNC_PROTOCOL.md §7.9) are left out.
    static func ordered(_ channels: [ChannelState], meId: String?, pins: [String] = [], closed: Set<String> = []) -> [ChannelState] {
        let sorted = channels.filter { $0.isMember && $0.channel.isDm && !closed.contains($0.id) }.sorted { a, b in
            let selfA = isNotesToSelf(a, meId: meId), selfB = isNotesToSelf(b, meId: meId)
            if selfA != selfB { return selfA }
            return SidebarOrder.newestFirst(a, b)
        }
        return SidebarOrder.pinnedFirst(sorted, pins: pins)
    }

    static func isNotesToSelf(_ channel: ChannelState, meId: String?) -> Bool {
        (channel.channel.dmUserIds ?? []).allSatisfy { $0 == meId }
    }

    /// M38: whose status emoji (and presence) a DM row shows: the other person's, mine in my DM with myself (as other
    /// rows show theirs; testers, 2026-09-30), nobody's in a group DM.
    static func statusUserId(_ channel: ChannelState, meId: String?) -> String? {
        let others = (channel.channel.dmUserIds ?? []).filter { $0 != meId }
        if others.count == 1 { return others[0] }
        return others.isEmpty ? meId : nil
    }

    /// No DM with only me is mine yet: the lists show a row for it first all the same, made on its first open.
    static func notesMissing(_ channels: [ChannelState], meId: String?) -> Bool {
        meId != nil && !channels.contains { $0.isMember && $0.channel.isDm && isNotesToSelf($0, meId: meId) }
    }

    /// M49: the preview's excerpt length, the server's (messages/service.py PREVIEW_LENGTH); the row cuts it to one line.
    static let previewLength = 140

    /// M49 (MOBILE_UI.md §6.3): the line under the conversation's name. Nothing without a last message or with an empty
    /// excerpt; a system message as it is; mine 「あなた: 」 (not in my DM with myself, where every message is mine);
    /// someone else's in a 1:1 DM as it is (the row already names them, as Slack); elsewhere 「<表示名>: 」 (an unknown
    /// sender 「メンバー: 」). The web's `previewLine`; cases in apps/shared/dm-preview.json.
    static func previewLine(_ last: LastMessageOut?, type: String, dmUserIds: [String]?, meId: String?, users: [String: UserPublic]) -> String {
        guard let last, !last.excerpt.isEmpty else { return "" }
        if last.type != "user" { return last.excerpt }
        if let meId, last.senderId == meId {
            let notesToSelf = type == "dm" && (dmUserIds ?? []).allSatisfy { $0 == meId }
            return notesToSelf ? last.excerpt : tr("あなた：") + last.excerpt
        }
        if type == "dm" { return last.excerpt }
        let name = users[last.senderId]?.displayName.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return (name.isEmpty ? tr("メンバー") : name) + ": " + last.excerpt
    }

    static func previewLine(_ channel: ChannelState, meId: String?, users: [String: UserPublic]) -> String {
        previewLine(channel.channel.lastMessage, type: channel.channel.type, dmUserIds: channel.channel.dmUserIds, meId: meId, users: users)
    }

    /// A DM row's second line while there is no preview (as the web's): how many are in a group DM, else the person's
    /// status text (its emoji is beside the name already), else their presence.
    static func fallbackLine(memberCount: Int, status: (emoji: String, text: String)?, presence: String?) -> String {
        if memberCount > 2 { return tr("\(memberCount) 人") }
        if let text = status?.text, !text.isEmpty { return text }
        return presence.map(presenceLabel) ?? ""
    }

    /// What the notes to self are for, where the conversation starts (as Slack and Mattermost say it).
    static var notesIntro: String { tr("ここはあなただけのスペースです。メモや下書き、あとで見返したいリンクやファイルを置いておけます。ほかの人には見えません。") }

    /// 「14:32」 today, 「昨日」, 「火曜日」 within the week, 「9/3」 this year, 「2025/9/3」 before.
    static func timeLabel(_ iso: String?, now: Date = Date(), calendar: Calendar = .current) -> String? {
        guard let iso, let date = parseIsoDate(iso) else { return nil }
        let days = calendar.dateComponents([.day], from: calendar.startOfDay(for: date), to: calendar.startOfDay(for: now)).day ?? 0
        let parts = calendar.dateComponents([.year, .month, .day, .hour, .minute, .weekday], from: date)
        switch days {
        case ...0: return String(format: "%d:%02d", parts.hour ?? 0, parts.minute ?? 0)
        case 1: return tr("昨日")
        case 2...6: return AppDates.weekdaysFullSundayFirst[((parts.weekday ?? 1) - 1) % 7]
        default:
            let thisYear = calendar.component(.year, from: now)
            return parts.year == thisYear ? "\(parts.month ?? 1)/\(parts.day ?? 1)" : "\(parts.year ?? thisYear)/\(parts.month ?? 1)/\(parts.day ?? 1)"
        }
    }
}

/// The DM tab: my conversations with people, newest first, a name filter and 「新しいメッセージ」.
struct DMListView: View {
    @Environment(\.themeColors) private var themeColors
    @Bindable var controller: AppController
    let onOpen: (String) -> Void
    let onNew: () -> Void
    @State private var filter = ""
    @State private var openingNotes = false

    private var store: Store { controller.store }

    var body: some View {
        let meId = store.me?.id
        let query = filter.trimmingCharacters(in: .whitespaces).lowercased()
        let all = DMList.ordered(Array(store.channels.values), meId: meId, pins: store.dmPins, closed: store.closedDms)
        let rows = all.filter { query.isEmpty || channelTitle($0, store: store).lowercased().contains(query) }
        // The DM with only me is always first, under my own name (as in Slack), made on its first open.
        let myName = store.me?.displayName ?? ""
        let notesMissing = DMList.notesMissing(Array(store.channels.values), meId: meId)
            && (query.isEmpty || myName.lowercased().contains(query))
        List {
            if notesMissing, let meId {
                Button { openNotes(meId) } label: { notesRow(meId) }
                    .buttonStyle(.plain)
                    .disabled(openingNotes)
                    .listRowInsets(Self.rowInsets)
            }
            if rows.isEmpty && !notesMissing {
                ContentUnavailableView(filter.isEmpty ? "ダイレクトメッセージはまだありません" : "見つかりません", systemImage: "bubble.left.and.bubble.right",
                                       description: Text("右上の「新しいメッセージ」から始められます。"))
                    .listRowSeparator(.hidden)
            }
            ForEach(rows) { channel in
                Button { onOpen(channel.id) } label: { row(channel, meId: meId) }
                    .buttonStyle(.plain)
                    .listRowInsets(Self.rowInsets)
                    // M118: 「上に固定」/「固定を外す」 (MOBILE_UI.md §6.3), from a long press or a swipe.
                    .contextMenu {
                        DmPinButton(controller: controller, channel: channel)
                        DmCloseButton(controller: controller, channel: channel)  // M141
                    }
                    .swipeActions(edge: .leading) {
                        if store.dmPinsSupported {
                            let pinned = store.isDmPinned(channel.id)
                            Button(pinned ? "固定を外す" : "上に固定", systemImage: pinned ? "pin.slash" : "pin") {
                                Task { await controller.setDmPinned(channel.id, on: !pinned) }
                            }
                            // White label: a dark orange (#C2410C, 5.2:1) instead of .orange (2.2:1).
                            .tint(Color(red: 0xC2 / 255, green: 0x41 / 255, blue: 0x0C / 255))
                        }
                    }
                    // M141 (MOBILE_UI.md §6.3): 「会話を閉じる」 from right to left as well.
                    .swipeActions(edge: .trailing) {
                        if store.closedDmsSupported {
                            Button("会話を閉じる", systemImage: "xmark.circle") {
                                Task { await controller.closeDm(channel.id) }
                            }
                            .tint(.gray)
                        }
                    }
            }
        }
        .listStyle(.plain)
        .searchable(text: $filter, placement: .navigationBarDrawer(displayMode: .automatic), prompt: "DM を絞り込む")
        .navigationTitle("DM")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button(action: onNew) { Image(systemName: "square.and.pencil") }.accessibilityLabel("新しいメッセージ")
            }
        }
    }

    private func openNotes(_ meId: String) {
        openingNotes = true
        Task {
            if let id = await controller.openDmWith(meId) { onOpen(id) }
            openingNotes = false
        }
    }

    /// Every row is two lines at the same height (MOBILE_UI.md §6.3: 64 pt), with a preview or without; the row itself
    /// is that high (no list insets above and below).
    private static let rowHeight: CGFloat = 64
    private static let rowInsets = EdgeInsets(top: 0, leading: 16, bottom: 0, trailing: 16)

    /// My DM with myself before it exists: a row like the others.
    private func notesRow(_ meId: String) -> some View {
        HStack(spacing: 12) {
            AvatarView(id: meId, name: store.me?.displayName ?? "?", size: 36, presence: store.dotLook(meId))
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(store.me?.displayName ?? "…").lineLimit(1)
                    StatusEmojiView(user: store.me?.asPublic, controller: controller)
                    Spacer(minLength: 4)
                }
                Text(DMList.fallbackLine(memberCount: 1, status: activeStatus(store.me?.asPublic), presence: store.presenceOf(meId)))
                    .font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
            }
        }
        .padding(.vertical, 6)
        .frame(minHeight: Self.rowHeight)
        .contentShape(Rectangle())
    }

    private func row(_ channel: ChannelState, meId: String?) -> some View {
        let others = (channel.channel.dmUserIds ?? []).filter { $0 != meId }
        let avatarId = others.first ?? meId ?? channel.id
        let statusId = DMList.statusUserId(channel, meId: meId)
        let unread = channel.hasUnread(meId: meId, timesDefault: store.me?.timesDefault ?? "mentions")
        let badge = channel.badgeContribution
        // M49: the last message (「あなた: …」 / 「佐藤: …」); without one, the status, presence or size as before.
        let preview = DMList.previewLine(channel, meId: meId, users: store.users)
        let second = preview.isEmpty
            ? DMList.fallbackLine(memberCount: others.count + 1, status: statusId.flatMap { activeStatus(store.statusUser($0)) },
                                  presence: statusId.map { store.presenceOf($0) })
            : preview
        return HStack(spacing: 12) {
            AvatarView(id: avatarId, name: store.users[avatarId]?.displayName ?? store.me?.displayName ?? "?", size: 36,
                       presence: statusId.flatMap { store.dotLook($0) })
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(channelTitle(channel, store: store)).fontWeight(unread ? .semibold : .regular).lineLimit(1)
                    if let statusId { StatusEmojiView(user: store.statusUser(statusId), controller: controller) }
                    if channel.isMuted { Image(systemName: "bell.slash").font(.caption).foregroundStyle(.secondary).accessibilityLabel("ミュート中") }
                    if store.isDmPinned(channel.id) { DmPinMark() }  // M118
                    Spacer(minLength: 4)
                    if let time = DMList.timeLabel(channel.channel.lastMessageAt) {
                        Text(time).font(.caption).foregroundStyle(unread ? .primary : .secondary)
                    }
                }
                HStack(spacing: 6) {
                    // Bold while unread (Slack), the text itself, not the status or presence.
                    CustomEmoji.excerpt(second, controller: controller)
                        .font(.subheadline)
                        .fontWeight(!preview.isEmpty && unread ? .semibold : .regular)
                        .foregroundStyle(!preview.isEmpty && unread ? .primary : .secondary)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    if unread && badge > 0 {
                        Text("\(badge)").font(.caption2).bold().foregroundStyle(.white)
                            .padding(.horizontal, 7).padding(.vertical, 2)
                            .background(themeColors.solid, in: Capsule())
                    }
                }
            }
        }
        .padding(.vertical, 6)
        .frame(minHeight: Self.rowHeight)
        .contentShape(Rectangle())
        .opacity(channel.isMuted && !unread ? 0.6 : 1)
    }
}

/// The activity tab (MOBILE_UI.md §6.4). With a server of M39 or later (bootstrap `activity`), stage B: the activity
/// list (ActivityFeedView). A server before it: stage A, mentions and followed threads from the existing lists.
struct ActivityView: View {
    @Bindable var controller: AppController
    /// Stage A: a mention opens its message.
    let onOpenMention: (MessageOut) -> Void
    /// Stage B: an item opens its message (in its thread when it is a reply).
    let onOpenItem: (ActivityItem) -> Void
    /// Stage A: a followed thread's conversation link opens the conversation at the thread's parent.
    var onOpenThreadConversation: ((ThreadEntry) -> Void)?
    @State private var segment = "mentions"

    var body: some View {
        if controller.store.activity != nil {
            ActivityFeedView(controller: controller, onOpen: onOpenItem)
        } else {
            stageA
        }
    }

    private var stageA: some View {
        VStack(spacing: 0) {
            Picker("表示", selection: $segment) {
                Text("メンション").tag("mentions")
                Text("スレッド").tag("threads")
            }
            .pickerStyle(.segmented)
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
            if segment == "mentions" {
                MentionsView(controller: controller, onOpen: onOpenMention, embedded: true)
            } else {
                ThreadsListView(controller: controller, embedded: true, onOpenConversation: onOpenThreadConversation)
            }
        }
        .navigationTitle(ActivityRules.title)
        .navigationBarTitleDisplayMode(.inline)
    }
}

/// The selected tab tapped again (2026-10-27): SwiftUI's TabView does not set its selection to the same value again
/// (iOS 18 and later), and UIKit's own pop to the first screen says nothing either. A tap recognizer on the tab bar
/// (alongside the bar's own handling) notes the selected index as the touch begins (`onTouch`) and reports it when it
/// is still selected after the tap (`onReselect`). A tap on the bar outside its items reports it as well: harmless.
struct TabReselectProbe: UIViewRepresentable {
    let onTouch: () -> Void
    let onReselect: (Int) -> Void

    func makeUIView(context: Context) -> Probe { Probe() }

    func updateUIView(_ view: Probe, context: Context) {
        view.onTouch = onTouch
        view.onReselect = onReselect
        DispatchQueue.main.async { view.attach() }
    }

    static func dismantleUIView(_ view: Probe, coordinator: ()) { view.detach() }

    final class Probe: UIView, UIGestureRecognizerDelegate {
        var onTouch: () -> Void = {}
        var onReselect: (Int) -> Void = { _ in }
        private var tap: UITapGestureRecognizer?
        private weak var tabs: UITabBarController?
        private var before: Int?

        override init(frame: CGRect) {
            super.init(frame: frame)
            isUserInteractionEnabled = false
        }
        required init?(coder: NSCoder) { fatalError("not from a nib") }

        func attach() {
            guard tap == nil, let tabs = Self.tabBarController(from: window?.rootViewController) else { return }
            self.tabs = tabs
            let tap = UITapGestureRecognizer(target: self, action: #selector(tapped(_:)))
            tap.cancelsTouchesInView = false
            tap.delaysTouchesEnded = false
            tap.delegate = self
            tabs.tabBar.addGestureRecognizer(tap)
            self.tap = tap
        }

        func detach() {
            if let tap { tap.view?.removeGestureRecognizer(tap) }
            tap = nil
        }

        func gestureRecognizer(_ recognizer: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
            before = tabs?.selectedIndex
            onTouch()
            return true
        }

        func gestureRecognizer(_ recognizer: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }

        @objc private func tapped(_ recognizer: UITapGestureRecognizer) {
            guard recognizer.state == .ended, let before else { return }
            // After the bar has handled the tap (a new selection, or none).
            DispatchQueue.main.async { [weak self] in
                guard let self, self.tabs?.selectedIndex == before else { return }
                self.onReselect(before)
            }
        }

        private static func tabBarController(from controller: UIViewController?) -> UITabBarController? {
            guard let controller else { return nil }
            if let tabs = controller as? UITabBarController { return tabs }
            for child in controller.children {
                if let found = tabBarController(from: child) { return found }
            }
            return nil
        }
    }
}

/// Hides the tab bar while a page pushed on a tab's stack shows (iOS 18's `setTabBarHidden(_:animated:)`): it leaves
/// with the screen underneath on the push and comes back with the pop. SwiftUI's `.toolbar(.hidden, for: .tabBar)` dropped it at once when the push began
/// and showed it only after the pop had ended (testers, 2026-09-29); iOS 17 keeps that.
/// `when` false leaves the bar as it is (`MainRoute.hidesTabBar`); outside a tab bar (a sheet, the iPad's split) it
/// does nothing.
struct HidesTabBar: ViewModifier {
    var when = true

    func body(content: Content) -> some View {
        if !when {
            content
        } else if #available(iOS 18.0, *) {
            content.background(TabBarProbe())
        } else {
            content.toolbar(.hidden, for: .tabBar)
        }
    }
}

@available(iOS 18.0, *)
private struct TabBarProbe: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> Probe { Probe() }
    func updateUIViewController(_ controller: Probe, context: Context) {}

    final class Probe: UIViewController {
        override func viewWillAppear(_ animated: Bool) {
            super.viewWillAppear(animated)
            guard let tabBarController, !tabBarController.isTabBarHidden else { return }
            // Hidden at once, for the conversation to lay out with its final bottom edge; a picture of the bar leaves
            // with the screen underneath, as UIKit's own hide on push does. An animated hide went in one frame as the
            // push began (iOS 27, 2026-09-29).
            let bar = tabBarController.tabBar
            // `animated` is false here (a child of the pushed page); the push's coordinator says whether it animates.
            // Beside the screen underneath, in the view that carries it across (iOS 26–27: a plain view in the
            // transition's card), so it moves as that screen does. Not inside it: a hosting controller's view takes no
            // subviews of its own.
            if let coordinator = transitionCoordinator, coordinator.isAnimated, let from = coordinator.view(forKey: .from),
               let carrier = from.superview, let picture = bar.snapshotView(afterScreenUpdates: false) {
                picture.frame = bar.convert(bar.bounds, to: carrier)
                carrier.insertSubview(picture, aboveSubview: from)
                coordinator.animate(alongsideTransition: nil) { _ in picture.removeFromSuperview() }
            }
            tabBarController.setTabBarHidden(true, animated: false)
        }

        override func viewWillDisappear(_ animated: Bool) {
            super.viewWillDisappear(animated)
            guard let navigation = navigationController, let tabs = tabBarController else { return }
            let reveal = { [self] in
                if Self.revealsTabBar(remaining: navigation.viewControllers, leaving: self) { tabs.setTabBarHidden(false, animated: animated) }
            }
            // With the transition, once the screen underneath has laid out: a conversation pushed under its thread (a
            // thread draft, a reply from 保存) has no probe in it until it first shows.
            if let coordinator = transitionCoordinator {
                coordinator.animate(alongsideTransition: { _ in reveal() })
            } else {
                reveal()
            }
        }

        /// Whether the bar comes back as this page goes: it left the stack (a pop, or a stack replaced) and none of the
        /// screens left hides the bar. A thread or details pushed over it, another tab or a sheet keep this page on the
        /// stack. Back to a list (下書き, 保存, ファイル… pushed on the home tab) brings the bar back as Back to the tab's
        /// first screen does; the old test (one screen left) kept it hidden there and on the home after it (testers,
        /// build 110).
        static func revealsTabBar(remaining: [UIViewController], leaving probe: UIViewController) -> Bool {
            if remaining.contains(where: { probe.isDescendant(of: $0) }) { return false }
            return !remaining.contains { hidesTabBar($0) }
        }

        /// A screen with a probe in it (MainView's conversations, threads and wiki pages).
        static func hidesTabBar(_ controller: UIViewController) -> Bool {
            controller is Probe || controller.children.contains { hidesTabBar($0) }
        }
    }
}

private extension UIViewController {
    func isDescendant(of ancestor: UIViewController) -> Bool {
        var current: UIViewController? = self
        while let controller = current {
            if controller === ancestor { return true }
            current = controller.parent
        }
        return false
    }
}

/// M141 (SYNC_PROTOCOL.md §7.9): 「会話を閉じる」 in a DM's menu (the rows', the conversation's ⋯); nothing for a
/// channel or with a server before M141 (no `closed_dms`).
struct DmCloseButton: View {
    @Bindable var controller: AppController
    let channel: ChannelState

    var body: some View {
        if channel.channel.isDm && channel.isMember && controller.store.closedDmsSupported {
            Button("会話を閉じる", systemImage: "xmark.circle") {
                Task { await controller.closeDm(channel.id) }
            }
        }
    }
}

/// M118: the 📌 on a pinned DM's row (the DM tab, the home's and the sidebar's sections).
struct DmPinMark: View {
    var body: some View {
        Image(systemName: "pin.fill").font(.caption2).foregroundStyle(.orange).accessibilityLabel("上に固定中")
    }
}

/// M118: 「上に固定」/「固定を外す」 in a DM's menu; nothing for a channel or with a server before M118 (no `dm_pins`).
struct DmPinButton: View {
    @Bindable var controller: AppController
    let channel: ChannelState

    var body: some View {
        if channel.channel.isDm && channel.isMember && controller.store.dmPinsSupported {
            let pinned = controller.store.isDmPinned(channel.id)
            Button(pinned ? "固定を外す" : "上に固定", systemImage: pinned ? "pin.slash" : "pin") {
                Task { await controller.setDmPinned(channel.id, on: !pinned) }
            }
        }
    }
}
