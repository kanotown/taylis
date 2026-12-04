import XCTest
@testable import ChikuwaChat

/// M228 (docs/WIKI.md §34.3-9): following a page on the phone — ⋯ 「フォロー」 / 「フォローをやめる」 and the state behind
/// it (the page's reads, the answers, wiki.follow.updated, the If-None-Match's `-f`), and the activity's `page_update`
/// rows (who edited, the lines; never a notice).
@MainActor
final class WikiFollowTests: XCTestCase {
    private func page(_ id: String, version: Int = 1) -> WikiPageItem {
        WikiPageItem(id: id, title: id, version: version, headRevId: "r-\(id)-\(version)", myLevel: .edit)
    }

    private func out(_ item: WikiPageItem, following: Bool = false) -> WikiPageOut {
        WikiPageOut(content: WikiPageContent(item: item, body: "本文"), following: following)
    }

    private func hub(_ api: FakeWikiApi, store: Store, clock: CanvasClock) -> WikiHub {
        WikiHub(api: api, store: store, clock: clock, options: CanvasSaverOptions(debounce: 2, refreshDebounce: 0, retryDelays: [1]), feedDelay: 0)
    }

    // MARK: the shapes

    func testThePageSaysWhetherIFollowItAndTheFollowAnswerDecodes() throws {
        let base = ##"{"id":"p1","parent_id":null,"position":"a0","kind":"page","title":"手順","icon":null,"version":3,"head_rev_id":"r3","meta_seq":4,"inherit_access":true,"task_total":0,"task_done":0,"created_by":"u1","updated_by":"u2","created_at":"","updated_at":"","deleted_at":null,"my_level":"edit","private":false,"body":"# 手順","breadcrumbs":[],"children":[]"##
        XCTAssertTrue(try JSON.snakeDecoder.decode(WikiPageOut.self, from: Data((base + #","following":true}"#).utf8)).following)
        // A server before M228 sends nothing: not followed.
        XCTAssertFalse(try JSON.snakeDecoder.decode(WikiPageOut.self, from: Data((base + "}").utf8)).following)
        // The copy kept to read offline keeps it.
        let kept = out(page("p1"), following: true)
        XCTAssertTrue(try JSON.plainDecoder.decode(WikiPageOut.self, from: JSON.plainEncoder.encode(kept)).following)
        // A save's answer (no `following`) keeps the read's.
        XCTAssertTrue(kept.with(content: WikiPageContent(item: page("p1", version: 2), body: "新")).following)

        let followed = try JSON.snakeDecoder.decode(WikiFollowOut.self, from: Data(#"{"page_id":"p1","following":true,"reason":"manual"}"#.utf8))
        XCTAssertEqual(followed, WikiFollowOut(pageId: "p1", following: true, reason: "manual"))
        let unfollowed = try JSON.snakeDecoder.decode(WikiFollowOut.self, from: Data(#"{"page_id":"p1","following":false,"reason":null}"#.utf8))
        XCTAssertEqual(unfollowed, WikiFollowOut(pageId: "p1", following: false))
    }

    func testTheETagCarriesTheFollow() {
        XCTAssertEqual(WikiSaverApi.etag(version: 12, level: .edit, following: true), "\"v12-edit-f\"")
        XCTAssertEqual(WikiSaverApi.etag(version: 12, level: .edit), "\"v12-edit\"")
        XCTAssertNil(WikiSaverApi.etag(version: nil, level: .edit, following: true))
    }

    func testTheFollowCallsAreAPutAndADelete() async throws {
        var seen: [String] = []
        StubProtocol.handler = { request in
            seen.append("\(request.httpMethod ?? "") \(request.url!.path)")
            if request.url!.path.contains("/gone/") { return (404, Data(#"{"error":{"code":"page_not_found","message":"m","details":{}}}"#.utf8)) }
            return request.httpMethod == "PUT"
                ? (201, Data(#"{"page_id":"p1","following":true,"reason":"manual"}"#.utf8))
                : (200, Data(#"{"page_id":"p1","following":false,"reason":null}"#.utf8))
        }
        defer { StubProtocol.handler = nil }
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubProtocol.self]
        let client = ApiClient(baseUrl: URL(string: "http://server")!, session: URLSession(configuration: configuration))
        client.accessToken = "a"
        let on = try await client.setPageFollow(id: "p1", following: true)
        XCTAssertTrue(on.following)
        XCTAssertEqual(on.reason, "manual")
        let off = try await client.setPageFollow(id: "p1", following: false)
        XCTAssertFalse(off.following)
        XCTAssertNil(off.reason)
        do {
            _ = try await client.setPageFollow(id: "gone", following: true)
            XCTFail("expected 404")
        } catch ApiError.api(let status, let code, _) {
            XCTAssertEqual(status, 404)
            XCTAssertEqual(code, "page_not_found")
        }
        XCTAssertEqual(seen, ["PUT /api/v1/wiki/pages/p1/follow", "DELETE /api/v1/wiki/pages/p1/follow", "PUT /api/v1/wiki/pages/gone/follow"])
    }

    // MARK: the hub

    func testFollowingFromThePageTheToggleAndTheEventWithItsETag() async throws {
        let clock = ManualCanvasClock()
        let store = Store()
        let api = FakeWikiApi()
        let item = page("p")
        api.tree = [item]
        api.pages["p"] = out(item, following: true) // I made it (U8: followed by itself)
        let hub = hub(api, store: store, clock: clock)
        await hub.bootstrap(WikiBootstrap(changeSeq: 1))
        XCTAssertFalse(hub.isFollowing("p")) // not read yet
        let saver = try XCTUnwrap(hub.hold("p"))
        await saver.settled()
        XCTAssertEqual(api.pageEtags, [nil])
        XCTAssertTrue(hub.isFollowing("p"))
        // Read again: the ETag says I follow it, and the 304 keeps it.
        await saver.refresh()
        XCTAssertEqual(api.pageEtags.last, .some("\"v1-edit-f\""))
        XCTAssertEqual(api.calls.filter { $0 == "page:p" }.count, 2)
        XCTAssertTrue(hub.isFollowing("p"))

        // 「フォローをやめる」: DELETE, and the answer is the state.
        let now = try await hub.setFollowing("p", false)
        XCTAssertFalse(now)
        XCTAssertEqual(api.followCalls, ["delete:p"])
        XCTAssertFalse(hub.isFollowing("p"))
        XCTAssertEqual(hub.pages["p"]?.following, false)
        await saver.refresh()
        XCTAssertEqual(api.pageEtags.last, .some("\"v1-edit\""))
        XCTAssertFalse(hub.isFollowing("p"))
        // 「フォロー」: PUT.
        try await hub.setFollowing("p", true)
        XCTAssertEqual(api.followCalls, ["delete:p", "put:p"])
        XCTAssertTrue(hub.isFollowing("p"))

        // Another device stopped following it: wiki.follow.updated.
        api.pages["p"]?.following = false
        hub.applyEvent("wiki.follow.updated", .object(["page_id": .string("p"), "following": .bool(false)]))
        XCTAssertFalse(hub.isFollowing("p"))
        // A missed event: the ETag no longer matches, the read (200) says it.
        api.pages["p"]?.following = true
        await saver.refresh()
        XCTAssertEqual(api.pageEtags.last, .some("\"v1-edit\""))
        XCTAssertTrue(hub.isFollowing("p"))

        // A refusal (a page I can no longer read) leaves the state as it was.
        api.readable = []
        do {
            try await hub.setFollowing("p", false)
            XCTFail("expected 404")
        } catch ApiError.api(let status, _, _) {
            XCTAssertEqual(status, 404)
        }
        XCTAssertTrue(hub.isFollowing("p"))
        api.readable = nil
        hub.release("p")
        clock.drain()
        hub.stop()

        // A new start (the same store): the kept copy remembers it, so the first read's ETag carries it.
        let again = self.hub(api, store: store, clock: clock)
        XCTAssertTrue(again.isFollowing("p"))
        await again.bootstrap(WikiBootstrap(changeSeq: 1))
        let reopened = try XCTUnwrap(again.hold("p"))
        await reopened.settled()
        XCTAssertEqual(api.pageEtags.last, .some("\"v1-edit-f\""))
        XCTAssertTrue(again.isFollowing("p"))
        again.release("p")
        clock.drain()
        again.applyEvent("wiki.follow.updated", .object(["page_id": .string("p"), "following": .bool(false)]))
        again.stop()
        XCTAssertFalse(self.hub(api, store: store, clock: clock).isFollowing("p"))
    }

    // MARK: the activity

    func testPageUpdateItemsSayWhoEditedAndTheLines() throws {
        let json = #"""
        {"items":[
          {"kind":"page_update","at":"2026-12-04T03:00:00Z","id":"i9","read":false,
           "page":{"item_id":"i9","page_id":"p1","title":"実験ノート","icon":"🧪","excerpt":"","rev_id":"r5","level":null,"thread_id":null,
                   "comment_id":null,"from_rev_id":"r2","lines_added":12,"lines_removed":3},
           "actor_ids":["u2","u3","u4"]},
          {"kind":"page_update","at":"2026-12-04T02:00:00Z","id":"i8","read":true,
           "page":{"item_id":"i8","page_id":"p2","title":" ","icon":null,"excerpt":"","rev_id":"r1","level":null,"from_rev_id":null,
                   "lines_added":0,"lines_removed":null},
           "actor_ids":["u2"]}
        ],"next_cursor":null,"read_at":"2026-12-03T00:00:00Z"}
        """#
        let list = try JSON.snakeDecoder.decode(ActivityListOut.self, from: Data(json.utf8))
        XCTAssertEqual(list.items.count, 2)
        let several = list.items[0]
        let one = list.items[1]
        XCTAssertEqual(several.id, "page_update:i9")
        XCTAssertEqual(several.itemId, "i9")
        XCTAssertEqual(several.page, ActivityPage(itemId: "i9", pageId: "p1", title: "実験ノート", icon: "🧪", revId: "r5", fromRevId: "r2",
                                                  linesAdded: 12, linesRemoved: 3))
        XCTAssertNil(several.page?.threadId) // the row opens the page itself
        XCTAssertNil(one.page?.fromRevId)
        let names = ["u2": "山田", "u3": "佐藤", "u4": "鈴木"]
        let nameOf: (String) -> String = { names[$0] ?? "メンバー" }
        XCTAssertTrue(ActivityRules.headline(several, nameOf: nameOf) == ("山田", " ほか 2 人が「🧪 実験ノート」を編集しました"))
        XCTAssertEqual(ActivityRules.headlineText(several, nameOf: nameOf), "山田 ほか 2 人が「🧪 実験ノート」を編集しました")
        XCTAssertEqual(ActivityRules.headlineText(one, nameOf: nameOf), "山田 が「無題」を編集しました")
        // The second line is the lines, not an excerpt; none when neither moved.
        XCTAssertEqual(ActivityRules.excerpt(several, users: [:]), "+12 −3 行")
        XCTAssertEqual(ActivityRules.excerpt(one, users: [:]), "")
        XCTAssertEqual(ActivityRules.changedLines(ActivityPage(itemId: "i", pageId: "p", linesAdded: nil, linesRemoved: 4)), "+0 −4 行")
        XCTAssertEqual(ActivityRules.whereText(several, conversation: ""), "ドキュメント")
        // The list keeps them, and every activity call asks for them.
        XCTAssertEqual(ActivityRules.append([], list.items).map(\.id), ["page_update:i9", "page_update:i8"])
        XCTAssertTrue(ActivityRules.kinds.contains("page_update"))
        XCTAssertTrue(ApiClient.activityInclude.contains("page_update"))
        // The server's verdict: the read one has no dot after the read position.
        let marked = ActivityRules.markingServerReads(list.items, readAt: list.readAt)
        XCTAssertTrue(ActivityRules.isUnread(marked[0], readAt: list.readAt))
        XCTAssertFalse(ActivityRules.isUnread(marked[1], readAt: list.readAt))
    }

    func testPageUpdateWordsInEnglishAndChinese() throws {
        let language = UILanguage.shared
        let before = language.choice
        defer { language.set(before) }
        let page = ActivityPage(itemId: "i", pageId: "p", title: "Notes", linesAdded: 12, linesRemoved: 3)
        let several = ActivityItem(kind: "page_update", at: "2026-12-04T03:00:00Z", message: nil, actorIds: ["u2", "u3", "u4"], page: page)
        let one = ActivityItem(kind: "page_update", at: "2026-12-04T03:00:00Z", message: nil, actorIds: ["u2"], page: page)
        let nameOf: (String) -> String = { _ in "Kano" }
        language.set(.en)
        XCTAssertEqual(ActivityRules.headlineText(one, nameOf: nameOf), "Kano edited “Notes”")
        XCTAssertEqual(ActivityRules.headlineText(several, nameOf: nameOf), "Kano and 2 others edited “Notes”")
        XCTAssertEqual(ActivityRules.excerpt(one, users: [:]), "+12 −3 lines")
        XCTAssertEqual(tr("フォローをやめる"), "Unfollow")
        XCTAssertEqual(tr("このページをフォローしました"), "Following this page")
        XCTAssertEqual(tr("フォローをやめました"), "Unfollowed")
        language.set(.zhHans)
        XCTAssertEqual(ActivityRules.headlineText(one, nameOf: nameOf), "Kano 编辑了“Notes”")
        XCTAssertEqual(ActivityRules.headlineText(several, nameOf: nameOf), "Kano 等 2 人编辑了“Notes”")
        XCTAssertEqual(ActivityRules.excerpt(one, users: [:]), "+12 −3 行")
        XCTAssertEqual(tr("フォローをやめる"), "取消关注")
        XCTAssertEqual(tr("このページをフォローしました"), "已关注此页面")
        XCTAssertEqual(tr("フォローをやめました"), "已取消关注")
    }

    // MARK: the engine

    func testWikiEditedRefreshesTheActivityWithoutANoticeAndFollowUpdatedReachesTheHub() async throws {
        let server = FakeServer()
        let bob = server.addUser("bob")
        server.activity[bob.id] = ActivitySummary(readAt: "2026-09-30T00:00:00Z", unreadCount: 0, mentionUnread: false)
        let store = Store()
        var options = EngineOptions()
        options.reconnectMin = 0
        options.sleep = { _ in }
        options.random = { 0.5 }
        let api = server.api(for: bob.id)
        let engine = SyncEngine(api: api, connect: server.connector(for: bob.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "token" }, options: options)
        engine.isActive = { false }
        var notices = 0
        engine.onWikiNotice = { _, _ in notices += 1 }
        engine.onWikiComment = { _ in notices += 1 }
        await engine.start()
        await settle(engine)
        let before = api.calls.filter { $0 == "activitySummary" }.count
        // Someone saved a page I follow: the badge is read again, and nothing is said (U8: updates never notify).
        server.emitUserEvent(bob.id, "wiki.edited", .object([
            "page_id": .string("p1"), "item_id": .string("i1"), "title": .string("規則"), "by_user_id": .string("u1"),
        ]))
        await settle(engine)
        XCTAssertGreaterThan(api.calls.filter { $0 == "activitySummary" }.count, before)
        XCTAssertEqual(notices, 0)
        // I followed it on another device.
        XCTAssertFalse(engine.wiki.isFollowing("p1"))
        server.emitUserEvent(bob.id, "wiki.follow.updated", .object(["page_id": .string("p1"), "following": .bool(true)]))
        await settle(engine)
        XCTAssertTrue(engine.wiki.isFollowing("p1"))
        // A comment on a page I follow (reason "follow") is an ordinary wiki.commented.
        server.emitUserEvent(bob.id, "wiki.commented", .object([
            "page_id": .string("p1"), "thread_id": .string("t1"), "comment_id": .string("c1"), "title": .string("規則"),
            "by_user_id": .string("u1"), "reason": .string("follow"),
        ]))
        await settle(engine)
        XCTAssertEqual(notices, 1)
        engine.stop()
    }

    private func settle(_ engine: SyncEngine) async {
        for _ in 0..<50 {
            await engine.idle()
            await Task.yield()
        }
        await engine.flushActivity()
    }
}
