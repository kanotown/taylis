import XCTest
@testable import ChikuwaChat

final class PermalinkTests: XCTestCase {
    private let id = "01a0df3f-14b2-7d1a-8759-53c8a8d8a198"

    func testBuildsWithoutDoublingSlashes() {
        XCTAssertEqual(Permalink.url(base: URL(string: "https://chat.example.com/")!, messageId: id), "https://chat.example.com/m/\(id)")
        XCTAssertEqual(Permalink.url(base: URL(string: "http://127.0.0.1:8000")!, messageId: id), "http://127.0.0.1:8000/m/\(id)")
    }

    func testRecognisesOnlyOurServerAndWellFormedIds() {
        let base = URL(string: "https://chat.example.com")!
        XCTAssertEqual(Permalink.messageId(base: base, url: "https://chat.example.com/m/\(id)"), id)
        XCTAssertEqual(Permalink.messageId(base: URL(string: "https://chat.example.com/")!, url: "HTTPS://CHAT.EXAMPLE.COM/m/\(id.uppercased())?x=1#y"), id)
        XCTAssertEqual(Permalink.messageId(base: base, url: "https://chat.example.com/m/\(id)/extra"), id)
        XCTAssertNil(Permalink.messageId(base: base, url: "https://chat.example.com/m/not-an-id"))
        XCTAssertNil(Permalink.messageId(base: base, url: "https://other.example.com/m/\(id)"))
        XCTAssertNil(Permalink.messageId(base: base, url: "https://chat.example.com/files/\(id)"))
        XCTAssertNil(Permalink.messageId(base: nil, url: "https://chat.example.com/m/\(id)"))
    }

    func testEventLinksOfThisServer() {
        let base = URL(string: "https://chat.example.com")!
        XCTAssertEqual(EventLink.eventId(base: base, url: "https://chat.example.com/e/\(id)"), id)
        XCTAssertEqual(EventLink.eventId(base: URL(string: "https://chat.example.com/")!, url: "HTTPS://CHAT.EXAMPLE.COM/e/\(id.uppercased())?x=1#y"), id)
        XCTAssertEqual(EventLink.eventId(base: base, url: "https://chat.example.com/e/\(id)/extra"), id)
        XCTAssertNil(EventLink.eventId(base: base, url: "https://chat.example.com/e/not-an-id"))
        XCTAssertNil(EventLink.eventId(base: base, url: "https://other.example.com/e/\(id)"))
        XCTAssertNil(EventLink.eventId(base: base, url: "https://chat.example.com/m/\(id)"))
        XCTAssertNil(Permalink.messageId(base: base, url: "https://chat.example.com/e/\(id)"))
        XCTAssertNil(EventLink.eventId(base: nil, url: "https://chat.example.com/e/\(id)"))
        XCTAssertEqual(EventLink.internalLink(eventId: id)?.host, id)
    }

    /// User report 2026-10-21: a link to another message of the open thread scrolls the thread there.
    func testALinkInsideTheOpenThreadStaysInIt() {
        let thread = MessageLinkContext.thread(channelId: "c1", parentId: "p1")
        // an older or newer reply of the same thread
        XCTAssertEqual(PermalinkJump.of(channelId: "c1", messageId: "r9", parentId: "p1", from: thread), .thread(parentId: "p1"))
        // its parent (at the thread's top)
        XCTAssertEqual(PermalinkJump.of(channelId: "c1", messageId: "p1", parentId: nil, from: thread), .thread(parentId: "p1"))
        // a reply of another thread, a top-level message, another conversation: opened as before
        XCTAssertEqual(PermalinkJump.of(channelId: "c1", messageId: "r2", parentId: "p2", from: thread), .open)
        XCTAssertEqual(PermalinkJump.of(channelId: "c1", messageId: "m1", parentId: nil, from: thread), .open)
        XCTAssertEqual(PermalinkJump.of(channelId: "c2", messageId: "r9", parentId: "p1", from: thread), .open)
    }

    /// 2026-11-05: the links every client recognises (apps/shared/message-links.json): http and https alike, the default
    /// port written out or not, the server's path, an id that ends there or with `/` `?` `#`; for every kind of link.
    func testTheSharedLinkCases() throws {
        struct Fixture: Decodable {
            struct Case: Decodable { let name: String; let base: String; let url: String; let kind: String; let id: String? }
            let cases: [Case]
        }
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/message-links.json")
        let fixture = try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: file))
        XCTAssertGreaterThan(fixture.cases.count, 20)
        for c in fixture.cases {
            let base = URL(string: c.base)
            let found: String? = switch c.kind {
            case "m": Permalink.messageId(base: base, url: c.url)
            case "c": CanvasLink.canvasId(base: base, url: c.url)
            case "p": PageLink.pageId(base: base, url: c.url)
            case "e": EventLink.eventId(base: base, url: c.url)
            case "d": DriveLink.itemId(base: base, url: c.url)
            case "eq": EquipmentLink.itemId(base: base, url: c.url)
            default: "unknown kind \(c.kind)"
            }
            XCTAssertEqual(found, c.id, c.name)
        }
    }

    /// 2026-12-21 (MOBILE_UI.md §37): a place's link, `<server>/<key>` (apps/shared/place-links.json): every case, and
    /// the keys this app knows are the shared list's.
    func testTheSharedPlaceLinkCases() throws {
        struct Fixture: Decodable {
            struct Case: Decodable { let name: String; let base: String; let url: String; let place: String? }
            let places: [String]
            let cases: [Case]
        }
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/place-links.json")
        let fixture = try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: file))
        XCTAssertGreaterThan(fixture.cases.count, 20)
        XCTAssertEqual(PlaceLink.keys.sorted(), fixture.places.sorted())
        XCTAssertEqual(Set(PlaceLink.keys).count, PlaceLink.keys.count)
        for c in fixture.cases {
            XCTAssertEqual(PlaceLink.key(base: URL(string: c.base), url: c.url), c.place, c.name)
        }
        XCTAssertNil(PlaceLink.key(base: nil, url: "https://chat.example.com/related"))
        XCTAssertEqual(PlaceLink.url(base: URL(string: "https://example.com/taylis/")!, key: "calendar"), "https://example.com/taylis/calendar")
        XCTAssertEqual(PlaceLink.internalLink(key: "times-feed")?.host, "times-feed")
    }

    /// No message, canvas, page, event, drive or equipment link of message-links.json is a place's: the id kinds keep
    /// winning wherever they are checked first.
    func testNoIdLinkIsAPlace() throws {
        struct Fixture: Decodable {
            struct Case: Decodable { let base: String; let url: String }
            let cases: [Case]
        }
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/message-links.json")
        for c in try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: file)).cases {
            XCTAssertNil(PlaceLink.key(base: URL(string: c.base), url: c.url), c.url)
        }
    }

    /// A place opens as its home tile or tab opens it; the desktop's own places go to the browser; one that comes and goes
    /// (turned off in the workspace, not for a guest, no times of my own) says so while I do not have it.
    func testWhatATappedPlaceDoes() {
        let none = PlaceLink.Access()
        let lists: [String: String] = [
            "threads": ThreadsListView.selectionId, "times-feed": TimesFeedView.selectionId, "drafts": DraftsView.selectionId,
            "saved": SavedView.selectionId, "reminders": RemindersView.selectionId, "calendar": CalendarView.selectionId,
            "tasks": MyTasksView.selectionId, "deadlines": DeadlinesView.selectionId, "files": FilesView.selectionId,
            "canvases": CanvasesView.selectionId,
        ]
        for (key, id) in lists { XCTAssertEqual(PlaceLink.target(key, access: none), .screen(.list(id)), key) }
        XCTAssertEqual(PlaceLink.target("dms", access: none), .screen(.dms))
        XCTAssertEqual(PlaceLink.target("activity", access: none), .screen(.activity))
        XCTAssertEqual(PlaceLink.target("related", access: none), .browser)
        XCTAssertEqual(PlaceLink.target("ai-jobs", access: none), .browser)

        let comeAndGo: [String: (name: String, id: String)] = [
            "drive": ("ドライブ", DriveLocationsView.selectionId), "docs": ("ドキュメント", DocsView.selectionId),
            "reservations": ("予約", ReservationsView.selectionId), "lending": ("備品", LendingView.selectionId),
            "attendance": ("在室状況", AttendanceView.selectionId), "actions": ("操作", ActionsView.selectionId),
        ]
        for (key, place) in comeAndGo {
            XCTAssertEqual(PlaceLink.target(key, access: none), .unavailable("「\(place.name)」は今は使えません"), key)
        }
        XCTAssertEqual(PlaceLink.target("my-times", access: none), .unavailable("自分の Times はまだありません"))

        let all = PlaceLink.Access(drive: true, docs: true, reservations: true, lending: true, attendance: true, actions: true, myTimes: "t1")
        for (key, place) in comeAndGo { XCTAssertEqual(PlaceLink.target(key, access: all), .screen(.list(place.id)), key) }
        XCTAssertEqual(PlaceLink.target("my-times", access: all), .channel("t1"))
        // Only the desktop's own places have no screen here, and only they stay plain links in a body.
        XCTAssertEqual(PlaceLink.keys.filter { PlaceLink.target($0, access: all) == .browser }, ["related", "ai-jobs"])
        XCTAssertEqual(PlaceLink.keys.filter { PlaceLink.look($0) == nil }, ["related", "ai-jobs"])
        XCTAssertEqual(PlaceLink.look("lending")?.icon, "shippingbox")
        XCTAssertEqual(PlaceLink.look("saved")?.name, "保存済み")
        XCTAssertEqual(PlaceLink.look("dms")?.name, "DM")
    }

    /// The controller: a place on screen (MainView takes `placeLink`), the notice for one I do not have, the link itself
    /// for the browser.
    @MainActor
    func testTheControllerOpensAPlaceSaysSoOrHandsTheLinkToTheBrowser() {
        let controller = AppController()
        XCTAssertNil(controller.openPlaceLink("calendar"))
        XCTAssertEqual(controller.placeLink, .list(CalendarView.selectionId))
        controller.placeLink = nil
        XCTAssertNil(controller.openPlaceLink("lending"))
        XCTAssertNil(controller.placeLink)
        XCTAssertEqual(controller.notice, "「備品」は今は使えません")
        controller.api = ApiClient(baseUrl: URL(string: "https://example.com/taylis/")!)
        XCTAssertEqual(controller.openPlaceLink("related"), URL(string: "https://example.com/taylis/related"))
        XCTAssertNil(controller.placeLink)
    }

    /// 2026-11-05: a message link written in a Japanese sentence (「…/m/<id>」を見て, …/m/<id>を見て, （…/m/<id>）) is the
    /// app's link, not a URL with the sentence in it that opened in the browser.
    func testALinkInASentenceIsTheMessage() {
        let base = URL(string: "http://127.0.0.1:8766")!
        for line in ["「http://127.0.0.1:8766/m/\(id)」を見て", "http://127.0.0.1:8766/m/\(id)を見て", "（http://127.0.0.1:8766/m/\(id)）",
                     "http://127.0.0.1:8766/m/\(id).", "<http://127.0.0.1:8766/m/\(id)>", "https://127.0.0.1:8766/m/\(id.uppercased())。"] {
            let links = BodyTokenizer.tokenizeInline(line).compactMap { token -> String? in
                if case .link(let url, _) = token { return url } else { return nil }
            }
            XCTAssertEqual(links.count, 1, line)
            XCTAssertEqual(links.first.flatMap { Permalink.messageId(base: base, url: $0) }, id, line)
        }
    }

    /// 2026-11-05: a link to a message of the conversation shown in its timeline, tapped in a thread the conversation
    /// pushed itself, closes that thread (the timeline comes in front); a link to a reply of that thread keeps it.
    func testAMessageToShowClosesTheConversationsOwnThread() {
        XCTAssertTrue(PermalinkJump.closesOwnThread(open: "p1", focusParentId: nil))
        XCTAssertTrue(PermalinkJump.closesOwnThread(open: "p1", focusParentId: "p2"))
        XCTAssertFalse(PermalinkJump.closesOwnThread(open: "p1", focusParentId: "p1"))
        XCTAssertFalse(PermalinkJump.closesOwnThread(open: nil, focusParentId: nil))
        XCTAssertFalse(PermalinkJump.closesOwnThread(open: nil, focusParentId: "p1"))
    }

    /// 2026-11-09 (owner's iPhone): a file posted in a thread, opened from the conversation's 「ファイル」 tab (or a pinned
    /// reply from 「ピン留め」), showed the conversation without the thread. The conversation opens the reply's thread itself.
    func testARevealFromTheConversationsTabOpensTheRepliesThread() {
        for tab in [ChannelTab.files, .pins] {
            var reply = ConversationFront(tab: tab, thread: nil)
            reply.revealedFromTab(parentId: "p1")
            XCTAssertEqual(reply, ConversationFront(tab: .messages, thread: "p1"), "\(tab)")
            var topLevel = ConversationFront(tab: tab, thread: nil)
            topLevel.revealedFromTab(parentId: nil)
            XCTAssertEqual(topLevel, ConversationFront(tab: .messages, thread: nil), "\(tab)")
        }
    }

    /// The reveal's focus reaches the conversation (its onChange) before or after the tab opens the thread: either way the
    /// reply's thread stays open, and a thread of another message still goes.
    func testTheFocusOfARevealedReplyKeepsItsThreadWhicheverComesFirst() {
        var tabFirst = ConversationFront(tab: .files, thread: nil)
        tabFirst.revealedFromTab(parentId: "p1")
        tabFirst.focused(parentId: "p1")
        XCTAssertEqual(tabFirst, ConversationFront(tab: .messages, thread: "p1"))

        var focusFirst = ConversationFront(tab: .files, thread: nil)
        focusFirst.focused(parentId: "p1")
        focusFirst.revealedFromTab(parentId: "p1")
        XCTAssertEqual(focusFirst, ConversationFront(tab: .messages, thread: "p1"))

        var other = ConversationFront(tab: .messages, thread: "p2")
        other.focused(parentId: "p1")
        XCTAssertEqual(other, ConversationFront(tab: .messages, thread: nil))
        var topLevel = ConversationFront(tab: .drive, thread: "p2")
        topLevel.focused(parentId: nil)
        XCTAssertEqual(topLevel, ConversationFront(tab: .messages, thread: nil))
    }

    /// 2026-11-05 (seen in the simulator): the conversation under its own pushed thread is not updated while covered, so the
    /// thread closes itself for a reveal of another message of the conversation; not for its own messages or another
    /// conversation's.
    func testAThreadGoesForARevealElsewhereInItsConversation() {
        func focus(_ channel: String, _ id: String, _ parent: String?, threadOnly: Bool = false) -> AppController.MessageFocus {
            AppController.MessageFocus(channelId: channel, messageId: id, parentId: parent, context: [], threadOnly: threadOnly, serial: 1)
        }
        XCTAssertTrue(PermalinkJump.revealsElsewhere(focus("c1", "m9", nil), channelId: "c1", threadParentId: "p1"))
        XCTAssertTrue(PermalinkJump.revealsElsewhere(focus("c1", "r2", "p2"), channelId: "c1", threadParentId: "p1"))
        XCTAssertFalse(PermalinkJump.revealsElsewhere(focus("c1", "r1", "p1"), channelId: "c1", threadParentId: "p1"))
        XCTAssertFalse(PermalinkJump.revealsElsewhere(focus("c1", "p1", nil), channelId: "c1", threadParentId: "p1"))
        XCTAssertFalse(PermalinkJump.revealsElsewhere(focus("c1", "p1", "p1", threadOnly: true), channelId: "c1", threadParentId: "p1"))
        XCTAssertFalse(PermalinkJump.revealsElsewhere(focus("c2", "m9", nil), channelId: "c1", threadParentId: "p1"))
    }

    func testALinkInsideTheTimelineStaysInIt() {
        let timeline = MessageLinkContext.timeline(channelId: "c1")
        XCTAssertEqual(PermalinkJump.of(channelId: "c1", messageId: "m1", parentId: nil, from: timeline), .timeline)
        // a reply opens its thread; another conversation opens
        XCTAssertEqual(PermalinkJump.of(channelId: "c1", messageId: "r1", parentId: "p1", from: timeline), .open)
        XCTAssertEqual(PermalinkJump.of(channelId: "c2", messageId: "m1", parentId: nil, from: timeline), .open)
        // tapped elsewhere (a canvas, the search): opened
        XCTAssertEqual(PermalinkJump.of(channelId: "c1", messageId: "m1", parentId: nil, from: nil), .open)
    }
}

/// 2026-10-28: a channel topic's links (TopicText, the desktop's topicText.test.tsx): only http(s) and mailto are links,
/// the message dialect's inline look kept, one line; this server's links open in the app.
final class TopicTextTests: XCTestCase {
    private let id = "01a0df3f-14b2-7d1a-8759-53c8a8d8a198"
    private let base = URL(string: "https://chat.example.com")!

    func testMarkdownAndBareLinks() {
        XCTAssertEqual(TopicText.pieces("週次の進捗 [議事録](https://example.com/notes) と https://example.com/a?b=1"), [
            .text("週次の進捗 "), .link(url: "https://example.com/notes", label: "議事録"), .text(" と "),
            .link(url: "https://example.com/a?b=1", label: nil),
        ])
        XCTAssertEqual(TopicText.pieces("[連絡](mailto:lab@example.ac.jp) まで"), [.link(url: "mailto:lab@example.ac.jp", label: "連絡"), .text(" まで")])
        XCTAssertEqual(TopicText.pieces("**重要** `make test` _注意_ ~~旧~~"), [
            .bold("重要"), .text(" "), .code("make test"), .text(" "), .italic("注意"), .text(" "), .strike("旧"),
        ])
    }

    func testOnlyHttpHttpsAndMailtoAreLinks() {
        for unsafe in ["[x](javascript:alert(1))", "[x](data:text/html,hi)", "[x](page:\(id))", "[x](attachment:\(id))", "javascript:alert(1)",
                       "[x](ftp://example.com/a)", "[x](tel:0312345678)"] {
            XCTAssertFalse(TopicText.pieces(unsafe).contains { if case .link = $0 { true } else { false } }, unsafe)
        }
        XCTAssertEqual(TopicText.pieces("[x](page:\(id))"), [.text("x")]) // a canvas / wiki page link reads as its label
        XCTAssertTrue(TopicText.allowed("HTTPS://example.com"))
        XCTAssertTrue(TopicText.allowed("mailto:a@example.com"))
        XCTAssertFalse(TopicText.allowed("javascript:alert(1)"))
        XCTAssertFalse(TopicText.allowed("data:text/html,x"))
    }

    func testOneLineMentionsAndThePlainReading() {
        XCTAssertEqual(TopicText.pieces("一行目\n  二行目 <@\(id)>") { $0 == self.id ? "Kano" : nil }, [.text("一行目 二行目 @Kano")])
        XCTAssertEqual(TopicText.plain("**ゼミ** は [Zoom](https://zoom.us/j/1) で"), "ゼミ は Zoom で")
        XCTAssertEqual(TopicText.plain("https://example.com/x"), "https://example.com/x")
        XCTAssertEqual(TopicText.plain("リンクなし"), "リンクなし")
    }

    func testThisServersLinksOpenInTheApp() {
        XCTAssertEqual(TopicText.internalLink(base: base, url: "https://chat.example.com/m/\(id)"), .message(id))
        XCTAssertEqual(TopicText.internalLink(base: base, url: "https://chat.example.com/c/\(id)"), .canvas(id))
        XCTAssertEqual(TopicText.internalLink(base: base, url: "https://chat.example.com/p/\(id)"), .page(id))
        XCTAssertEqual(TopicText.internalLink(base: base, url: "https://chat.example.com/e/\(id)"), .event(id))
        XCTAssertEqual(TopicText.internalLink(base: base, url: "https://chat.example.com/d/\(id)"), .drive(id))
        XCTAssertEqual(TopicText.internalLink(base: base, url: "https://chat.example.com/eq/\(id)"), .equipment(id))
        XCTAssertEqual(TopicText.internalLink(base: base, url: "https://chat.example.com/Calendar"), .place("calendar"))
        XCTAssertEqual(TopicText.internalLink(base: base, url: "https://chat.example.com/related"), .place("related"))
        XCTAssertNil(TopicText.internalLink(base: base, url: "https://chat.example.com/drive/lab"))
        XCTAssertNil(TopicText.internalLink(base: base, url: "https://other.example.com/m/\(id)"))
        XCTAssertNil(TopicText.internalLink(base: base, url: "https://chat.example.com/files/\(id)"))
        XCTAssertNil(TopicText.internalLink(base: nil, url: "https://chat.example.com/m/\(id)"))
        XCTAssertNil(TopicText.internalLink(base: base, url: "mailto:a@example.com"))
    }
}
