import SwiftUI
import UIKit
import XCTest
@testable import ChikuwaChat

/// M238 (MOBILE_UI.md §33.8): the moves on the phone that made a screen "jump" — a reveal answering after the person
/// moved on, a revealed message lost (and the conversation landing afresh) when another tab came in front, another tab's
/// reveal moving a conversation open here, and a page or a canvas built again at its top when it came back in front.
@MainActor
final class NavigationJumpTests: XCTestCase {
    typealias Focus = AppController.MessageFocus

    private func focus(_ id: String, channel: String = "c1", parent: String? = nil, threadOnly: Bool = false, serial: Int,
                       tab: MainTab?) -> Focus {
        Focus(channelId: channel, messageId: id, parentId: parent, context: [], threadOnly: threadOnly, serial: serial, tab: tab)
    }

    /// ChannelView's rule: a message of its conversation shown in the timeline.
    private let timeline: (Focus) -> Bool = { $0.channelId == "c1" && !$0.threadOnly }

    // MARK: FocusHold (§33.8 2. / 3.)

    func testAConversationKeepsItsRevealWhenAnotherTabLetsGoOfIt() {
        let mention = focus("m5", serial: 1, tab: .activity)
        var hold = FocusHold()
        // Opened for the reveal (its first drawing, then as it appears).
        XCTAssertEqual(hold.current(mention, tab: .activity, matches: timeline)?.request, mention.request)
        hold.see(mention, tab: .activity, matches: timeline)
        XCTAssertEqual(hold.focus?.request, mention.request)
        // Another tab in front: MainView lets go of AppController.messageFocus. The conversation keeps its message (it
        // used to land afresh, at the first unread row or the newest, out of sight).
        hold.see(nil, tab: .activity, matches: timeline)
        XCTAssertEqual(hold.current(nil, tab: .activity, matches: timeline)?.request, mention.request)
    }

    func testARevealForAnotherTabLeavesTheConversationAsItIs() {
        var home = FocusHold()
        home.see(nil, tab: .home, matches: timeline) // #general open on the home tab, at its own rows
        // A mention in #general opened from the activity tab: the home tab's #general is not moved (nor its thread closed).
        home.see(focus("m5", serial: 1, tab: .activity), tab: .home, matches: timeline)
        XCTAssertNil(home.focus)
        // A link tapped in it (a reveal on the home tab) is its own.
        let link = focus("m9", serial: 2, tab: .home)
        home.see(link, tab: .home, matches: timeline)
        XCTAssertEqual(home.focus?.request, link.request)
        // Another tab's next reveal leaves that one too; a reveal of another conversation is not taken.
        home.see(focus("m7", serial: 3, tab: .search), tab: .home, matches: timeline)
        home.see(focus("x1", channel: "c2", serial: 4, tab: .home), tab: .home, matches: timeline)
        XCTAssertEqual(home.focus?.request, link.request)
        // The split (no tabs) and sheets: any screen.
        XCTAssertTrue(FocusHold.forTab(focus("m1", serial: 5, tab: nil), tab: .home))
        XCTAssertTrue(FocusHold.forTab(focus("m1", serial: 5, tab: .home), tab: nil))
        // A screen opened later for a reveal of another tab does not show it either.
        XCTAssertNil(FocusHold().current(focus("m5", serial: 1, tab: .activity), tab: .home, matches: timeline))
    }

    func testLeavingLetsGoAndTheSameRevealIsNotTakenAgain() {
        let pin = focus("m5", serial: 1, tab: .home)
        var hold = FocusHold()
        hold.see(pin, tab: .home, matches: timeline)
        hold.leave() // 「最新の会話へ」
        hold.see(pin, tab: .home, matches: timeline) // seen again as the screen comes back in front
        XCTAssertNil(hold.focus)
        let again = focus("m5", serial: 2, tab: .home) // the same link tapped again: a new request
        hold.see(again, tab: .home, matches: timeline)
        XCTAssertEqual(hold.focus?.request, again.request)
    }

    func testAThreadTakesOnlyRevealsIntoItself() {
        let thread: (Focus) -> Bool = { $0.channelId == "c1" && $0.parentId == "p1" }
        var hold = FocusHold()
        hold.see(focus("r1", parent: "p1", serial: 1, tab: .search), tab: .search, matches: thread)
        XCTAssertEqual(hold.focus?.messageId, "r1")
        hold.see(focus("r9", parent: "p2", serial: 2, tab: .search), tab: .search, matches: thread)
        hold.see(focus("m1", serial: 3, tab: .search), tab: .search, matches: thread)
        hold.see(nil, tab: .search, matches: thread)
        XCTAssertEqual(hold.focus?.messageId, "r1")
        hold.see(focus("r2", parent: "p1", threadOnly: true, serial: 4, tab: .search), tab: .search, matches: thread) // a link in it
        XCTAssertEqual(hold.focus?.messageId, "r2")
    }

    func testAPostOfMineLeavesTheRevealOfItsConversationOnTheTabItWasSentOn() {
        var hold = FocusHold()
        XCTAssertFalse(hold.leftByPost(.init(channelId: "c1", serial: 1, tab: .home), channelId: "c1", tab: .home)) // nothing held
        hold.see(focus("m5", serial: 2, tab: .home), tab: .home, matches: timeline)
        XCTAssertTrue(hold.leftByPost(.init(channelId: "c1", serial: 3, tab: .home), channelId: "c1", tab: .home))
        XCTAssertFalse(hold.leftByPost(.init(channelId: "c2", serial: 3, tab: .home), channelId: "c1", tab: .home))
        XCTAssertFalse(hold.leftByPost(.init(channelId: "c1", serial: 3, tab: .dms), channelId: "c1", tab: .home))
        XCTAssertTrue(hold.leftByPost(.init(channelId: "c1", serial: 3, tab: nil), channelId: "c1", tab: .home))
    }

    func testAPostFromHereIsSaidAlsoWhenTheFocusWasLetGoAlready() {
        let controller = AppController(defaults: UserDefaults(suiteName: "post-leave-\(UUID())")!)
        controller.revealTab = .activity
        controller.postedFromHere(in: "c1")
        XCTAssertEqual(controller.postLeave?.channelId, "c1")
        XCTAssertEqual(controller.postLeave?.tab, .activity)
        XCTAssertNil(controller.focusLeftByPost) // no focus here: the screen that holds one says so itself
    }

    func testWhatCountsAsAMoveOfThePersons() {
        var nav = MainNavigation()
        var next = nav
        next.paths[.home] = [.channel("c1")]
        XCTAssertTrue(MainNavigation.isMove(from: nav, to: next)) // a push
        next = nav
        next.tab = .dms
        XCTAssertTrue(MainNavigation.isMove(from: nav, to: next)) // another tab
        XCTAssertFalse(MainNavigation.isMove(from: nav, to: nav))
        next = nav
        next.setLayout(.split, isDm: { _ in false })
        XCTAssertFalse(MainNavigation.isMove(from: nav, to: next)) // a rotation, the split set up
        nav.setLayout(.split, isDm: { _ in false })
        nav.youSheet = true
        next = nav
        next.youSheet = false
        XCTAssertFalse(MainNavigation.isMove(from: nav, to: next)) // 自分 closed (a notification's tap closes covers first)
        XCTAssertTrue(MainNavigation.isMove(from: next, to: nav)) // … opened: a move
    }

    // MARK: a list read past its first page keeps it when it comes back (§33.8 6.)

    func testAListsFirstPageReadAgainKeepsThePagesReadFurther() {
        let held = (1...120).map { "a\($0)" } // three pages read (a1 newest)
        // Back from a row: the first page again, two new items on top.
        let page = ["n2", "n1"] + (1...48).map { "a\($0)" }
        let next = FirstPage.refreshed(held, heldCursor: "c120", page: page, pageCursor: "c48", id: { $0 })
        XCTAssertTrue(next.kept)
        XCTAssertEqual(next.items.count, 122)
        XCTAssertEqual(next.items.last, "a120")
        XCTAssertEqual(next.cursor, "c120") // 「さらに読み込む」 goes on after the rows held
        // Rows let go of meanwhile (a bookmark removed) leave the part kept.
        let saved = FirstPage.refreshed(held, heldCursor: "c120", page: Array(held.prefix(50)), pageCursor: "c50", id: { $0 },
                                        keep: { $0 != "a99" })
        XCTAssertEqual(saved.items.count, 119)
        XCTAssertFalse(saved.items.contains("a99"))
        // Only the first page held, the whole list in one page, or a page that does not reach the rows held: replaced.
        XCTAssertFalse(FirstPage.refreshed(Array(held.prefix(50)), heldCursor: "c50", page: Array(held.prefix(50)), pageCursor: "c50", id: { $0 }).kept)
        XCTAssertEqual(FirstPage.refreshed(held, heldCursor: "c120", page: ["a1", "a2"], pageCursor: nil, id: { $0 }).items, ["a1", "a2"])
        let flood = (1...50).map { "z\($0)" }
        XCTAssertEqual(FirstPage.refreshed(held, heldCursor: "c120", page: flood, pageCursor: "z50", id: { $0 }).items, flood)
        XCTAssertEqual(FirstPage.refreshed(nil as [String]?, heldCursor: nil, page: flood, pageCursor: "z50", id: { $0 }).cursor, "z50")
    }

    // MARK: a reveal that answers after a move (§33.8 1.)

    private func message(_ id: String, seq: Int, parent: String? = nil) -> MessageOut {
        MessageOut(id: id, channelId: "c1", senderId: "u2", seq: seq, updatedSeq: seq, clientMsgId: "k-\(id)", body: "本文 \(seq)",
                   createdAt: "2026-12-05T10:00:00Z", editedAt: nil, deleted: false, parentId: parent)
    }

    private func json<T: Encodable>(_ value: T) -> Data { (try? JSON.snakeEncoder.encode(value)) ?? Data() }

    /// A controller signed in to a stubbed server that holds #c1 (so no channel is asked for).
    private func controller(answer: @escaping (String) -> (Int, Data)) -> AppController {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubProtocol.self]
        let api = ApiClient(baseUrl: URL(string: "http://server")!, session: URLSession(configuration: configuration))
        api.accessToken = "a"
        StubProtocol.handler = { request in answer(request.url!.path) }
        let controller = AppController(defaults: UserDefaults(suiteName: "reveal-\(UUID())")!)
        controller.api = api
        controller.store.upsertChannel(ChannelOut(id: "c1", type: "public", name: "general", topic: nil, purpose: nil, archived: false,
                                                  createdBy: "u2", lastSeq: 50, lastMessageAt: nil, createdAt: "", updatedAt: "",
                                                  membership: MembershipOut(role: "member", joinedAt: ""), dmUserIds: nil), isMember: true)
        return controller
    }

    /// Runs `action` on the main thread from the stub's thread while the request is on its way (the test is suspended).
    private nonisolated static func meanwhile(_ action: @escaping @MainActor () -> Void) {
        DispatchQueue.main.sync { MainActor.assumeIsolated { action() } }
    }

    func testARevealThatAnswersAfterTheScreenMovedDoesNothing() async {
        var app: AppController?
        let context = json([message("m4", seq: 4), message("m5", seq: 5)])
        let controller = controller { path in
            if path == "/api/v1/messages/m5/context" { Self.meanwhile { app?.screenMoved() } } // Back, another tab, …
            return (200, context)
        }
        app = controller
        defer { StubProtocol.handler = nil }
        let outcome = await controller.reveal(id: "m5", channelId: "c1", parentId: nil)
        XCTAssertEqual(outcome, .superseded)
        XCTAssertNil(controller.messageFocus) // no conversation pulled to it, nothing pushed by the caller
        XCTAssertNil(controller.error)
        // Nothing moved: shown.
        let shown = await controller.reveal(id: "m4", channelId: "c1", parentId: nil)
        XCTAssertEqual(shown, .shown)
        XCTAssertEqual(controller.messageFocus?.messageId, "m4")
    }

    func testOfTwoRevealsTheLaterTapWinsWhicheverAnswersLast() async {
        var app: AppController?
        let context = json([message("m5", seq: 5)])
        let controller = controller { path in
            // The first row's context is slow: the second row is tapped meanwhile (its reveal starts a move).
            if path == "/api/v1/messages/m5/context" { Self.meanwhile { _ = app?.startMove() } }
            return (200, context)
        }
        app = controller
        defer { StubProtocol.handler = nil }
        // The second row's reveal (started while the first loaded: `startMove` above) answers first …
        let first = await controller.revealMessage(id: "m5", channelId: "c1", parentId: nil)
        XCTAssertFalse(first) // … and the first, answering after it, pushes nothing and takes no focus
        XCTAssertNil(controller.messageFocus)
        let second = await controller.revealMessage(id: "m6", channelId: "c1", parentId: nil)
        XCTAssertTrue(second)
        XCTAssertEqual(controller.messageFocus?.messageId, "m6")
    }

    func testAPermalinkThatAnswersAfterTheScreenMovedOpensNothing() async {
        var app: AppController?
        let controller = controller { path in
            switch path {
            case "/api/v1/messages/m5":
                Self.meanwhile { app?.screenMoved() }
                return (200, self.json(self.message("m5", seq: 5)))
            case "/api/v1/messages/m5/context": return (200, self.json([self.message("m5", seq: 5)]))
            default: return (404, Data())
            }
        }
        app = controller
        defer { StubProtocol.handler = nil }
        var opened = 0
        let observer = NotificationCenter.default.addObserver(forName: .chikuwaOpenChannel, object: nil, queue: nil) { _ in opened += 1 }
        defer { NotificationCenter.default.removeObserver(observer) }
        await controller.openPermalink("m5")
        XCTAssertEqual(opened, 0)
        XCTAssertNil(controller.messageFocus)
        // Tapped again with nothing moving meanwhile: it lands, for the screens of the tab it lands on.
        app = nil
        controller.revealTab = .dms
        await controller.openPermalink("m5")
        XCTAssertEqual(opened, 1)
        XCTAssertEqual(controller.messageFocus?.tab, .dms)
        controller.retargetFocus("c1", to: .home) // MainView.land: a channel lands on the home tab
        XCTAssertEqual(controller.messageFocus?.tab, .home)
        controller.retargetFocus("c2", to: .search) // another conversation's landing leaves it
        XCTAssertEqual(controller.messageFocus?.tab, .home)
    }

    // MARK: a conversation on another tab keeps its revealed message (§33.8 2.)

    @Observable
    final class TabModel {
        var tab: MainTab = .activity
    }

    private func settle(_ seconds: TimeInterval = 0.8) { RunLoop.current.run(until: Date().addingTimeInterval(seconds)) }

    private func show<V: View>(_ view: V) -> (UIWindow, UIHostingController<V>) {
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 393, height: 852))
        window.frame = CGRect(x: 0, y: 0, width: 393, height: 852)
        let host = UIHostingController(rootView: view)
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.frame = window.bounds
        host.view.layoutIfNeeded()
        settle()
        return (window, host)
    }

    /// #c1 with 50 messages held; `focus` is the window around m10 that a mention's reveal brings.
    private func conversation() -> (AppController, Focus) {
        let controller = AppController(defaults: UserDefaults(suiteName: "tab-focus-\(UUID())")!)
        let store = controller.store
        store.setMe(UserMe(id: "me", username: "kano", displayName: "Kano", role: "member", deactivatedAt: nil, createdAt: "", updatedAt: "",
                           email: nil, mustChangePassword: false))
        store.upsertUser(UserPublic(id: "u2", username: "toru", displayName: "Toru", role: "member", deactivatedAt: nil, createdAt: "", updatedAt: ""))
        var channel = ChannelOut(id: "c1", type: "public", name: "general", topic: nil, purpose: nil, archived: false, createdBy: "u2", lastSeq: 50,
                                 lastMessageAt: nil, createdAt: "", updatedAt: "", membership: MembershipOut(role: "member", joinedAt: ""), dmUserIds: nil)
        channel.readState = ReadStateOut(lastReadSeq: 50, unreadCount: 0, mentionCount: 0, firstUnreadAt: nil)
        store.upsertChannel(channel, isMember: true)
        store.updateChannel("c1") { $0.syncedSeq = 50; $0.oldestLoadedSeq = 1; $0.hasOlder = false }
        var rows: [MessageOut] = []
        for seq in 1...50 {
            let row = message("m\(seq)", seq: seq)
            rows.append(row)
            _ = store.upsertMessage(row)
        }
        let mention = Focus(channelId: "c1", messageId: "m10", parentId: nil, context: rows[4...14].map(MessageState.init), serial: 1, tab: .activity)
        return (controller, mention)
    }

    private struct Tabs: View {
        let controller: AppController
        @Bindable var model: TabModel

        var body: some View {
            TabView(selection: $model.tab) {
                NavigationStack { Text("ホーム") }
                    .tag(MainTab.home)
                    .tabItem { Text("ホーム") }
                NavigationStack {
                    ChannelView(controller: controller, channelId: "c1", pendingThreadId: .constant(nil))
                }
                .environment(\.screenTab, .activity)
                .tag(MainTab.activity)
                .tabItem { Text("アクティビティ") }
            }
        }
    }

    /// The conversation's list: the tallest vertical scroll view on screen (the context of a reveal is 11 rows, the
    /// conversation's own rows 50).
    private func timelineHeight(_ view: UIView) -> CGFloat {
        var tallest: CGFloat = 0
        func walk(_ view: UIView) {
            if let scroll = view as? UIScrollView, scroll.window != nil, scroll.bounds.height > 300 { tallest = max(tallest, scroll.contentSize.height) }
            view.subviews.forEach(walk)
        }
        walk(view)
        return tallest
    }

    func testAConversationOpenedAtAMentionKeepsItThroughAnotherTab() {
        let (controller, mention) = conversation()
        let model = TabModel()
        // For comparison: the conversation's own rows.
        let (plainWindow, plainHost) = show(Tabs(controller: controller, model: model))
        let own = timelineHeight(plainHost.view)
        plainWindow.isHidden = true

        controller.messageFocus = mention // the activity row's reveal, then the conversation pushed for it
        let (window, host) = show(Tabs(controller: controller, model: TabModel()))
        defer { window.isHidden = true }
        let atMention = timelineHeight(host.view)
        XCTAssertGreaterThan(atMention, 0)
        XCTAssertLessThan(atMention, own * 0.5, "the reveal's window (11 rows) shows, not the 50 rows")
        let tabs = host.rootView.model

        // The home tab in front: MainView lets go of the reveal (the front conversation changed) …
        tabs.tab = .home
        settle()
        controller.messageFocus = nil
        settle()
        // … and back on the activity tab the conversation is still at the mention (it landed on the newest rows).
        tabs.tab = .activity
        settle()
        XCTAssertEqual(timelineHeight(host.view), atMention, accuracy: 1)

        // A reveal into #c1 made on another tab leaves it there too.
        controller.messageFocus = Focus(channelId: "c1", messageId: "m45", parentId: nil, context: [MessageState(message("m45", seq: 45))],
                                        serial: 2, tab: .home)
        settle()
        XCTAssertEqual(timelineHeight(host.view), atMention, accuracy: 1)
        // Let go again: only the conversation's 「最新の会話へ」 or a post from it leaves it.
        controller.messageFocus = nil
        settle()
        XCTAssertEqual(timelineHeight(host.view), atMention, accuracy: 1)
        // A reveal for its own tab is taken (the 1 row around m45).
        controller.messageFocus = Focus(channelId: "c1", messageId: "m45", parentId: nil, context: [MessageState(message("m45", seq: 45))],
                                        serial: 3, tab: .activity)
        settle()
        XCTAssertLessThan(timelineHeight(host.view), atMention)
    }

    // MARK: a page or a canvas covered by a push keeps its place (§33.8 4.)

    private final class Box {}

    private final class HubLog {
        var holds = 0
        var releases = 0
        /// The hub's saver: a new one after it let the last go (released and idle).
        var current: Box? = Box()
    }

    @Observable
    final class StackModel {
        var path: [Int] = []
    }

    /// The screen's side, as WikiPageScreen and CanvasScreen use it: a long document under its saver.
    private struct HeldScreen: View {
        let log: HubLog
        @State private var hold = SaverHold<Box>()

        var body: some View {
            Group {
                if hold.saver != nil {
                    ScrollView {
                        VStack(spacing: 0) { ForEach(0..<80) { Text("段落 \($0)").frame(height: 44) } }.frame(maxWidth: .infinity)
                    }
                } else {
                    ProgressView()
                }
            }
            .onAppear {
                hold.appeared {
                    log.holds += 1
                    return log.current
                }
            }
            .onDisappear {
                hold.disappeared {
                    log.releases += 1
                    log.current = Box() // the hub dropped the idle saver: the next hold makes a new one
                }
            }
        }
    }

    private struct Stack: View {
        let log: HubLog
        @Bindable var model: StackModel

        var body: some View {
            NavigationStack(path: $model.path) {
                HeldScreen(log: log)
                    .navigationDestination(for: Int.self) { Text("リンク先 \($0)") }
            }
        }
    }

    private func scrollView(_ view: UIView) -> UIScrollView? {
        if let scroll = view as? UIScrollView, scroll.contentSize.height > 1000 { return scroll }
        for child in view.subviews { if let found = scrollView(child) { return found } }
        return nil
    }

    func testAPageCoveredByAPushKeepsItsPlaceAndTakesTheHubsSaverAgain() throws {
        let log = HubLog()
        let model = StackModel()
        let (window, host) = show(Stack(log: log, model: model))
        defer { window.isHidden = true }
        let before = try XCTUnwrap(scrollView(host.view))
        before.setContentOffset(CGPoint(x: 0, y: 900), animated: false)
        settle(0.3)
        let first = log.current

        model.path = [1] // a link in the page: another page over it
        settle()
        XCTAssertEqual(log.releases, 1) // what is typed is saved, the hub may stop reading it
        model.path = [] // Back
        settle()

        XCTAssertEqual(log.holds, 2)
        let after = try XCTUnwrap(scrollView(host.view))
        XCTAssertTrue(after === before) // the same document, not built again …
        XCTAssertEqual(after.contentOffset.y, 900, accuracy: 1) // … where it was read (it was at its top)
        XCTAssertFalse(log.current === first) // the hub's new saver is the one held now
    }

    func testSaverHoldBalancesItsHolds() {
        var hold = SaverHold<Box>()
        var holds = 0, releases = 0
        let a = Box(), b = Box()
        hold.disappeared { releases += 1 } // never held: nothing to let go
        hold.appeared { holds += 1; return a }
        hold.appeared { holds += 1; return b } // appeared twice in a row: held once
        XCTAssertTrue(hold.saver === a)
        hold.disappeared { releases += 1 }
        hold.disappeared { releases += 1 }
        XCTAssertTrue(hold.saver === a) // still shown
        hold.appeared { holds += 1; return nil } // the hub has none now (stopped): the one shown stays
        XCTAssertTrue(hold.saver === a)
        hold.disappeared { releases += 1 }
        hold.appeared { holds += 1; return b }
        XCTAssertTrue(hold.saver === b)
        XCTAssertEqual(holds, 3)
        XCTAssertEqual(releases, 2)
    }
}
