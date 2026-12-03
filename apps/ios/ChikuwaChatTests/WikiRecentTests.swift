import XCTest
@testable import ChikuwaChat

/// M224 (docs/WIKI.md §34.3-6): Docs pages in 移動・検索 (the tree's titles by jump-match.json's rule, their place) and
/// 「最近」 (GET /wiki/recent: decoding, the hub's reads, a page opened here on top, events and the feed).

private func page(_ id: String, parent: String? = nil, kind: String = "page", title: String? = nil, icon: String? = nil,
                  version: Int = 1, template: Bool = false) -> WikiPageItem {
    WikiPageItem(id: id, parentId: parent, kind: kind, title: title ?? id, icon: icon, version: version, headRevId: "r-\(id)-\(version)",
                 isTemplate: template)
}

private func out(_ item: WikiPageItem, body: String = "") -> WikiPageOut {
    WikiPageOut(content: WikiPageContent(item: item, body: body))
}

private func recent(_ item: WikiPageItem, _ visitedAt: String) -> RecentPage { RecentPage(page: item, visitedAt: visitedAt) }

@MainActor
final class WikiJumpPagesTests: XCTestCase {
    func testPagesMatchTheirTitlesByTheJumpRule() {
        let tree = WikiTree(pages: [
            page("a", title: "手順書"),
            page("b", title: "手順"),
            page("c", title: "実験の手順"),       // inside a word: contains (2)
            page("d", title: "GPU 手順"),         // after a space: a word starts (1)
            page("e", title: "研究室"),
            page("f", title: "ゼミ資料", icon: "📘"),
            page("db", kind: "database", title: "手順の一覧"),
        ], cursor: 1)
        // Starts (0) before a word (1) before contains (2); ties by the normalized title (UTF-16), then the id.
        XCTAssertEqual(JumpMatch.pages("手順", tree: tree), ["b", "db", "a", "d", "c"])
        // Kana and width folded as for conversations: hiragana finds katakana.
        XCTAssertEqual(JumpMatch.pages("ぜみ", tree: tree), ["f"])
        XCTAssertEqual(JumpMatch.pages("#ｾﾞﾐ", tree: tree), ["f"])
        // No words, nothing.
        XCTAssertEqual(JumpMatch.pages("  ", tree: tree), [])
        XCTAssertEqual(JumpMatch.pages("存在しない", tree: tree), [])
    }

    func testRowsAndTemplatesAreNeverOfferedAndAtMostEightAre() {
        var pages = (0..<10).map { page("p\($0)", title: "ページ\($0)") }
        pages.append(page("row", parent: "p0", kind: "row", title: "ページの行"))
        pages.append(page("tpl", title: "ページの雛形", template: true))
        let tree = WikiTree(pages: pages, cursor: 1)
        let found = JumpMatch.pages("ページ", tree: tree)
        XCTAssertEqual(found, (0..<8).map { "p\($0)" })
        XCTAssertFalse(JumpMatch.pages("ページの", tree: tree).contains("row"))
        XCTAssertFalse(JumpMatch.pages("ページの", tree: tree).contains("tpl"))
        XCTAssertEqual(JumpMatch.pages("ページ", tree: tree, limit: 3).count, 3)
    }

    func testAnUntitledPageGoesByTheTitleItShows() {
        let untitled = page("u", title: "")
        let tree = WikiTree(pages: [untitled, page("x", title: "メモ")], cursor: 1)
        XCTAssertEqual(JumpMatch.pages(untitled.displayTitle, tree: tree), ["u"])
    }

    func testThePathIsTheAncestorsInTheTree() {
        let tree = WikiTree(pages: [
            page("lab", title: "研究室"),
            page("howto", parent: "lab", title: "手順"),
            page("gpu", parent: "howto", title: "GPU"),
            page("blank", parent: "lab", title: ""),
            page("under", parent: "blank", title: "下"),
            page("db", kind: "database", title: "装置"),
            page("orphan", parent: "unknown", title: "共有された"),
        ], cursor: 1)
        XCTAssertEqual(JumpMatch.pagePath(tree.page("gpu")!, tree: tree), "研究室 / 手順")
        XCTAssertEqual(JumpMatch.pagePath(tree.page("howto")!, tree: tree), "研究室")
        XCTAssertNil(JumpMatch.pagePath(tree.page("lab")!, tree: tree))
        // An untitled ancestor as it shows (「無題」).
        XCTAssertEqual(JumpMatch.pagePath(tree.page("under")!, tree: tree), "研究室 / \(tree.page("blank")!.displayTitle)")
        // A parent I cannot read (not in the tree): nothing above it is known.
        XCTAssertNil(JumpMatch.pagePath(tree.page("orphan")!, tree: tree))
        // A database row (never in the tree, as 「最近」 lists it): its database.
        XCTAssertEqual(JumpMatch.pagePath(page("r1", parent: "db", kind: "row", title: "顕微鏡"), tree: tree), "装置")
        XCTAssertNil(JumpMatch.pagePath(page("x", parent: "lab"), tree: nil))
    }
}

@MainActor
final class WikiRecentTests: XCTestCase {
    private func hub(_ api: FakeWikiApi) -> WikiHub {
        WikiHub(api: api, store: Store(), options: CanvasSaverOptions(debounce: 2, refreshDebounce: 0, retryDelays: [1]), feedDelay: 0)
    }

    /// The page as wiki.page.updated carries it (snake_case keys).
    private func meta(_ item: WikiPageItem) throws -> JSONValue {
        try JSON.plainDecoder.decode(JSONValue.self, from: JSON.snakeEncoder.encode(item))
    }

    private func waitFor(_ condition: () -> Bool) async throws {
        for _ in 0..<100 where !condition() { try await Task.sleep(nanoseconds: 10_000_000) }
    }

    func testTheRecentListDecodesWithItsVisitTime() throws {
        let json = ##"{"pages":[{"id":"p1","parent_id":"db","position":"a0","kind":"row","title":"顕微鏡","icon":"🔬","version":3,"head_rev_id":"r3","meta_seq":4,"inherit_access":true,"task_total":0,"task_done":0,"created_by":"u1","updated_by":"u2","created_at":"2026-12-01T00:00:00Z","updated_at":"2026-12-02T00:00:00Z","deleted_at":null,"is_template":false,"my_level":"view","private":false,"visited_at":"2026-12-04T09:30:00.123456+00:00"},{"id":"t1","parent_id":null,"position":"a1","kind":"page","title":"議事録","icon":null,"version":1,"head_rev_id":"r1","meta_seq":1,"inherit_access":true,"task_total":0,"task_done":0,"created_by":"u1","updated_by":"u1","created_at":"","updated_at":"","is_template":true,"my_level":"full","private":true,"locked":true,"visited_at":"2026-12-03T09:30:00Z"}]}"##
        let answer = try JSON.snakeDecoder.decode(RecentPagesOut.self, from: Data(json.utf8))
        XCTAssertEqual(answer.pages.map(\.id), ["p1", "t1"])
        let row = answer.pages[0]
        XCTAssertEqual(row.page.kind, "row")
        XCTAssertEqual(row.page.parentId, "db")
        XCTAssertEqual(row.page.icon, "🔬")
        XCTAssertEqual(row.page.myLevel, .view)
        XCTAssertEqual(row.visitedAt, "2026-12-04T09:30:00.123456+00:00")
        XCTAssertNotNil(parseIsoDate(row.visitedAt))
        XCTAssertTrue(answer.pages[1].page.isTemplate)
        XCTAssertTrue(answer.pages[1].page.isPrivate)
        XCTAssertTrue(answer.pages[1].page.locked)
        // Kept as it came (the plain coder) and read back the same.
        XCTAssertEqual(try JSON.plainDecoder.decode(RecentPagesOut.self, from: JSON.plainEncoder.encode(answer)), answer)
        // An empty answer.
        XCTAssertEqual(try JSON.snakeDecoder.decode(RecentPagesOut.self, from: Data(#"{"pages":[]}"#.utf8)).pages, [])
    }

    func testTheClientAsksForTheRecentPagesWithALimit() async throws {
        var seen: [String] = []
        StubProtocol.handler = { request in
            seen.append(request.httpMethod! + " " + request.url!.path + "?" + (request.url!.query ?? ""))
            return (200, Data(#"{"pages":[]}"#.utf8))
        }
        defer { StubProtocol.handler = nil }
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubProtocol.self]
        let client = ApiClient(baseUrl: URL(string: "http://server")!, session: URLSession(configuration: configuration))
        client.accessToken = "a"
        _ = try await client.wikiRecent(limit: 20)
        _ = try await client.wikiRecent(limit: 500)
        _ = try await client.wikiRecent(limit: 0)
        XCTAssertEqual(seen, ["GET /api/v1/wiki/recent?limit=20", "GET /api/v1/wiki/recent?limit=100", "GET /api/v1/wiki/recent?limit=1"])
    }

    func testRecentIsReadWhenShownAndAPageOpenedHereGoesFirst() async throws {
        let api = FakeWikiApi()
        let a = page("a", title: "A"), b = page("b", title: "B"), c = page("c", title: "C")
        api.tree = [a, b, c]
        for item in [a, b, c] { api.pages[item.id] = out(item) }
        api.recent = [recent(b, "2026-12-04T10:00:00Z"), recent(a, "2026-12-04T09:00:00Z")]
        let hub = hub(api)
        await hub.bootstrap(WikiBootstrap(changeSeq: 1))
        XCTAssertNil(hub.recent) // read when a list shows it
        XCTAssertEqual(api.recentLimits, [])
        await hub.loadRecent()
        XCTAssertEqual(api.recentLimits, [WikiHub.recentLimit])
        XCTAssertEqual(hub.recentPages.map(\.id), ["b", "a"])
        // Opened here: on top at once, with this device's time.
        hub.noteVisit("a", now: parseIsoDate("2026-12-04T11:00:00Z")!)
        XCTAssertEqual(hub.recentPages.map(\.id), ["a", "b"])
        XCTAssertEqual(parseIsoDate(hub.recentPages[0].visitedAt), parseIsoDate("2026-12-04T11:00:00Z"))
        // A page of the tree the server has not listed yet joins on top.
        hub.noteVisit("c", now: parseIsoDate("2026-12-04T11:05:00Z")!)
        XCTAssertEqual(hub.recentPages.map(\.id), ["c", "a", "b"])
        // The one on top opened again: it stays, with the new time.
        hub.noteVisit("c", now: parseIsoDate("2026-12-04T11:06:00Z")!)
        XCTAssertEqual(hub.recentPages.map(\.id), ["c", "a", "b"])
        XCTAssertEqual(parseIsoDate(hub.recentPages[0].visitedAt), parseIsoDate("2026-12-04T11:06:00Z"))
        // Read again: the server has not noted those visits (within its 10 minutes); this device's order stays.
        await hub.loadRecent()
        XCTAssertEqual(hub.recentPages.map(\.id), ["c", "a", "b"])
        // A visit the server noted later than mine counts as the server says.
        api.recent = [recent(b, "2026-12-04T12:00:00Z"), recent(a, "2026-12-04T09:00:00Z")]
        await hub.loadRecent()
        XCTAssertEqual(hub.recentPages.map(\.id), ["b", "c", "a"])
    }

    func testRecentFollowsRenamesTheFeedAndReconnects() async throws {
        let api = FakeWikiApi()
        let a = page("a", title: "A"), b = page("b", title: "B")
        api.tree = [a, b]
        api.cursor = 1
        api.recent = [recent(a, "2026-12-04T10:00:00Z"), recent(b, "2026-12-04T09:00:00Z")]
        let hub = hub(api)
        await hub.bootstrap(WikiBootstrap(changeSeq: 1))
        // Before the first read, events read nothing.
        hub.applyEvent("wiki.changed", .object(["seq": .number(1)]))
        hub.online()
        await hub.settled()
        XCTAssertEqual(api.recentLimits, [])
        await hub.loadRecent()
        // A rename arrives as an event: the list shows the new title.
        var renamed = page("b", title: "新しい題", version: 2)
        renamed.metaSeq = 5
        hub.applyEvent("wiki.page.updated", .object(["page": try meta(renamed), "change": .string("meta")]))
        XCTAssertEqual(hub.recentPages.map(\.page.title), ["A", "新しい題"])
        // The feed removes a page I can no longer read: it leaves the list at once.
        api.changes = [WikiChangesOut(removed: ["a"], cursor: 3)]
        await hub.fetchChanges()
        XCTAssertEqual(hub.recentPages.map(\.id), ["b"])
        // wiki.changed reads the list again (a recent page trashed or shared away elsewhere)…
        api.recent = [recent(b, "2026-12-04T09:00:00Z")]
        let reads = api.recentLimits.count
        hub.applyEvent("wiki.changed", .object(["seq": .number(4)]))
        try await waitFor { api.recentLimits.count > reads }
        XCTAssertEqual(api.recentLimits.count, reads + 1)
        // …and so does a reconnect.
        hub.online()
        try await waitFor { api.recentLimits.count > reads + 1 }
        XCTAssertEqual(api.recentLimits.count, reads + 2)
        // Offline: what was read stays.
        api.failNetwork = true
        await hub.loadRecent()
        XCTAssertEqual(hub.recentPages.map(\.id), ["b"])
    }

    func testAServerWithoutTheListLeavesItUnread() async {
        let api = FakeWikiApi()
        api.failNetwork = true
        let hub = hub(api)
        await hub.loadRecent()
        XCTAssertNil(hub.recent)
        XCTAssertEqual(hub.recentPages, [])
        // Nothing read: a visit is noted but the list stays unread.
        hub.noteVisit("a")
        XCTAssertNil(hub.recent)
    }

    func testRowsAndTemplatesStayAndAPageOutsideTheTreeJoinsOnceRead() async throws {
        let api = FakeWikiApi()
        let db = page("db", kind: "database", title: "装置")
        let row = page("r1", parent: "db", kind: "row", title: "顕微鏡")
        let template = page("t1", title: "議事録", template: true)
        let linked = page("l1", parent: "elsewhere", kind: "row", title: "別の行")
        api.tree = [db, row, template] // the tree keeps neither the row nor the template
        api.pages["l1"] = out(linked)
        // Long ago: the pages opened below (now) are later.
        api.recent = [recent(row, "2020-01-01T10:00:00Z"), recent(template, "2020-01-01T09:00:00Z")]
        let hub = hub(api)
        await hub.bootstrap(WikiBootstrap(changeSeq: 1))
        XCTAssertEqual(hub.tree?.pages.keys.sorted(), ["db"])
        await hub.loadRecent()
        // A database row and a template open as pages on the phone: they stay in 「最近」.
        XCTAssertEqual(hub.recentPages.map(\.id), ["r1", "t1"])
        // A page opened from a link, never read here: on top once its read has answered.
        _ = hub.hold("l1")
        try await waitFor { hub.recentPages.first?.id == "l1" }
        XCTAssertEqual(hub.recentPages.map(\.id), ["l1", "r1", "t1"])
        hub.release("l1")
        // A page that answers 404 leaves the list.
        api.recent.insert(recent(page("gone", title: "消えた"), "2020-01-01T11:00:00Z"), at: 0)
        await hub.loadRecent()
        // The page opened here stays on top (the server has not listed it yet).
        XCTAssertEqual(hub.recentPages.map(\.id), ["l1", "gone", "r1", "t1"])
        _ = hub.hold("gone")
        try await waitFor { hub.recentPages.first?.id != "gone" }
        XCTAssertFalse(hub.recentPages.contains { $0.id == "gone" })
        hub.release("gone")
    }
}
