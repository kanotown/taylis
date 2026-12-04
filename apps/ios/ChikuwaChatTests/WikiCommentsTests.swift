import XCTest
@testable import ChikuwaChat

/// M227 (docs/WIKI.md §34.11, §34.17): page comments on the phone — the shared anchor rules (apps/shared/comment-anchors.json),
/// a thread started on a block, the 💬 beside blocks, the API's shapes, the hub against a fake server, the events, the
/// activity rows and the push that open a thread.
@MainActor
final class WikiCommentsTests: XCTestCase {
    // MARK: the shared cases (apps/shared/comment-anchors.json)

    private struct Fixture: Decodable {
        struct Loose: Decodable {
            let `in`: String
            let out: String
        }
        struct Visible: Decodable {
            let `in`: String
            let out: String
            let names: [String: String]?
        }
        struct Locate: Decodable {
            let text: String
            let quote: String
            let prefix: String
            let suffix: String
            let found: String?
            let found_at: Int?
        }
        let emoji_name: String
        let loose: [Loose]
        let visible_line: [Visible]
        let locate: [Locate]
    }

    private func fixture() throws -> Fixture {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/comment-anchors.json")
        return try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: url))
    }

    func testTheSharedLooseCases() throws {
        let fixture = try fixture()
        XCTAssertEqual(fixture.emoji_name, CommentAnchors.emojiName.pattern)
        XCTAssertFalse(fixture.loose.isEmpty)
        for c in fixture.loose {
            XCTAssertEqual(CommentAnchors.loose(c.in), c.out, c.in)
        }
        XCTAssertEqual(CommentAnchors.squash("  a \n\t b  "), "a b")
    }

    func testTheSharedLocateCases() throws {
        let fixture = try fixture()
        XCTAssertFalse(fixture.locate.isEmpty)
        for c in fixture.locate {
            let range = CommentAnchors.locate(c.text, quote: c.quote, prefix: c.prefix, suffix: c.suffix)
            XCTAssertEqual(range.map { String(c.text[$0]) }, c.found, c.text)
            if let at = c.found_at, let range {
                XCTAssertEqual(c.text.utf16.distance(from: c.text.startIndex, to: range.lowerBound), at, c.text)
            }
        }
    }

    /// The words a block reads as (what a thread on it quotes) compare with the server's reading of its line
    /// (`visible_line`), so the server finds the quote where the phone took it. A line that only opens or closes a
    /// container or a fence is not a block on its own (its whole container is below).
    func testABlocksWordsReadAsTheServerReadsItsLine() throws {
        let fixture = try fixture()
        var checked = 0
        for c in fixture.visible_line {
            let trimmed = c.in.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix(":::") || trimmed.hasPrefix("```") || trimmed == "$$" { continue }
            let names = c.names ?? [:]
            let blocks = CommentBlocks.blocks(c.in, user: { names[$0] }, group: { names[$0] })
            let text = blocks.first?.text ?? ""
            XCTAssertEqual(CommentAnchors.loose(text), CommentAnchors.loose(c.out), c.in)
            checked += 1
        }
        XCTAssertGreaterThan(checked, 12)
        // The containers and fences whole: what is inside reads as the server reads its lines (the opener's icon, the
        // fences and the close read as nothing).
        let containers: [(String, String)] = [
            ("::: callout 💡 tone=blue\n本文 **太字**\n:::", "本文 太字"),
            ("::: toggle ## 開くと\n中身\n:::", "開くと 中身"),
            ("```python\nprint(1)\n```", "print(1)"),
            ("$$\nx^2\n$$", "x^2"),
        ]
        for (body, server) in containers {
            let text = CommentBlocks.blocks(body, user: { _ in nil }, group: { _ in nil }).first?.text ?? ""
            XCTAssertEqual(CommentAnchors.loose(text), CommentAnchors.loose(server), body)
        }
    }

    // MARK: blocks

    private let body = """
    # 見出し

    一行目
    二行目


    ::: callout 💡
    中の段落
    @@MENTION@@ さんへ

    - 項目 1
    - 項目 2
    :::
    ::: toggle 開くと
    隠れた行
    :::
    | a | b |
    | --- | --- |
    | 1 | 2 |

    ![図の説明](attachment:0190a0b0-0000-7000-8000-0000000000bb)

    ---

    [資料.pdf](attachment:0190a0b0-0000-7000-8000-0000000000cc)
    """.replacingOccurrences(of: "@@MENTION@@", with: "<@0190a0b0-0000-7000-8000-000000000001>")

    private func blocks(_ text: String? = nil) -> [CommentBlocks.Block] {
        CommentBlocks.blocks(text ?? body, user: { $0 == "0190a0b0-0000-7000-8000-000000000001" ? "Alice" : nil }, group: { _ in nil })
    }

    func testBlocksHaveTheirLinesTheirInsidesAndTheirWords() {
        let all = blocks()
        let summary = all.map { "\($0.start)-\($0.end)/\($0.depth)\($0.toggles.isEmpty ? "" : "t")" }
        XCTAssertEqual(summary, [
            "0-0/0", // the heading
            "2-3/0", // the paragraph (the blank lines after it are not its own)
            "6-12/0", "7-8/1", "10-11/1", // the callout to its close, its paragraph and its list
            "13-15/0", "14-14/1t", // the toggle, its line (inside a toggle)
            "16-18/0", // the table
            "20-20/0", // the picture
            "22-22/0", // the rule
            "24-24/0", // M223: a file block
        ])
        XCTAssertEqual(all[0].text, "見出し")
        XCTAssertEqual(all[1].text, "一行目 二行目")
        XCTAssertEqual(all[3].text, "中の段落 @Alice さんへ") // a mention by its name, as the server reads it
        XCTAssertEqual(all[2].text, "中の段落 @Alice さんへ 項目 1 項目 2") // a callout without its icon
        XCTAssertEqual(all[5].text, "開くと 隠れた行")
        XCTAssertEqual(all[7].text, "a b 1 2")
        XCTAssertEqual(all[8].text, "図の説明")
        XCTAssertEqual(all[9].text, "")
        XCTAssertEqual(all[10].text, "資料.pdf")
        // An unknown person reads as a bare @ (the server's `visible_line`).
        XCTAssertEqual(blocks("<@0190a0b0-0000-7000-8000-000000000009> さん").first?.text, "@ さん")
        // \r\n and \r count as one line break each, as everywhere.
        XCTAssertEqual(blocks("a\r\nb\r\rc").map { "\($0.start)-\($0.end)" }, ["0-1", "3-3"])
    }

    func testTheBlockAtALineIsTheInnermostThatHoldsIt() {
        let all = blocks()
        XCTAssertEqual(CommentBlocks.block(at: 0, in: all)?.start, 0)
        XCTAssertEqual(CommentBlocks.block(at: 3, in: all)?.start, 2)
        XCTAssertEqual(CommentBlocks.block(at: 6, in: all)?.start, 6) // the callout's opener: the callout
        XCTAssertEqual(CommentBlocks.block(at: 8, in: all)?.start, 7)
        XCTAssertEqual(CommentBlocks.block(at: 11, in: all)?.start, 10)
        XCTAssertEqual(CommentBlocks.block(at: 14, in: all)?.start, 14)
        XCTAssertNil(CommentBlocks.block(at: 4, in: all)) // a blank line between blocks
    }

    func testANewThreadOnABlockSendsItsLinesFirst60CharactersAndWhatFollows() throws {
        let long = String(repeating: "研究計画を来週までに提出する。", count: 8) // 120 characters
        let block = try XCTUnwrap(blocks("前\n\n\(long)\n続き").last)
        let anchor = CommentBlocks.anchor(for: block, revId: "rev-9")
        XCTAssertEqual(anchor.lineStart, 2)
        XCTAssertEqual(anchor.lineEnd, 3)
        XCTAssertEqual(anchor.quote.count, 60)
        XCTAssertEqual(anchor.quote, String(long.prefix(60)))
        XCTAssertEqual(anchor.prefix, "")
        XCTAssertEqual(anchor.suffix, String((String(long.dropFirst(60)) + " 続き").prefix(64)))
        XCTAssertEqual(anchor.revId, "rev-9")
        // A short block: all of it, nothing after it; a block without words sends its lines alone.
        let short = CommentBlocks.anchor(for: try XCTUnwrap(blocks("**短い** 段落").first), revId: nil)
        XCTAssertEqual(short.quote, "短い 段落")
        XCTAssertEqual(short.suffix, "")
        let rule = CommentBlocks.anchor(for: blocks()[9], revId: nil)
        XCTAssertEqual(rule.quote, "")
        XCTAssertEqual([rule.lineStart, rule.lineEnd], [22, 22])
        // The quote is found again in the block's own words by the shared rule.
        XCTAssertNotNil(CommentAnchors.locate(block.text, quote: anchor.quote, prefix: anchor.prefix, suffix: anchor.suffix))

        // On the wire (CommentCreate): snake_case, no rev_id for the head, no thread_id for a new thread.
        let create = CommentCreate(threadId: nil, body: "確認 <@u1>", anchor: short, clientId: "c-1")
        XCTAssertEqual(create.json, .object([
            "body": .string("確認 <@u1>"), "client_id": .string("c-1"),
            "anchor": .object(["line_start": .number(0), "line_end": .number(0), "quote": .string("短い 段落"), "prefix": .string(""),
                               "suffix": .string("")]),
        ]))
        let reply = CommentCreate(threadId: "t1", body: "はい", anchor: nil, clientId: "c-2")
        XCTAssertEqual(reply.json, .object(["body": .string("はい"), "client_id": .string("c-2"), "thread_id": .string("t1")]))
        XCTAssertEqual(anchor.json["rev_id"], .string("rev-9"))
    }

    func testMarksGoBesideTheBlockThatShowsThem() {
        let all = blocks()
        func thread(_ id: String, line: Int?, state: String = "ok", resolved: Bool = false) -> CommentThread {
            CommentThread(id: id, pageId: "p", anchor: line.map { CommentAnchor(lineStart: $0, lineEnd: $0, quote: "q", state: state) },
                          resolvedAt: resolved ? "2026-12-04T00:00:00Z" : nil)
        }
        let threads = [
            thread("heading", line: 0),
            thread("second-line", line: 3), // a paragraph's second line: the paragraph
            thread("inner", line: 8), // inside a callout: its paragraph
            thread("hidden", line: 14), // inside a toggle: the toggle (what it holds is not drawn while closed)
            thread("gap", line: 4), // between blocks: the block before
            thread("heading-2", line: 0),
            thread("orphaned", line: 2, state: "orphaned"),
            thread("resolved", line: 2, resolved: true),
            thread("page", line: nil),
        ]
        let marks = CommentBlocks.marks(threads, blocks: all)
        XCTAssertEqual(marks, [0: ["heading", "heading-2"], 2: ["second-line", "gap"], 7: ["inner"], 13: ["hidden"]])
        XCTAssertEqual(CommentBlocks.markBlock(line: 99, in: all), 24) // past the end: the last block
        XCTAssertTrue(thread("x", line: 1).marked)
        XCTAssertFalse(thread("x", line: 1, state: "orphaned").marked)
        XCTAssertFalse(thread("x", line: nil).marked)
    }

    // MARK: the API's shapes

    func testTheApiShapesDecode() throws {
        let json = #"""
        {"page_id":"p1","head_rev_id":"r3","open_count":2,"resolved_count":1,"read_at":"2026-12-04T01:00:00Z","unread_count":1,
         "threads":[
          {"id":"t1","page_id":"p1","anchor":{"line_start":4,"line_end":5,"quote":"来週までに","prefix":"","suffix":"提出","state":"ok","rev_id":"r3"},
           "resolved_at":null,"resolved_by":null,"created_at":"2026-12-04T00:00:00Z","last_at":"2026-12-04T02:00:00Z","unread_count":1,
           "comments":[
             {"id":"t1","thread_id":"t1","author_id":"u1","body":"確認 <@u2>","created_at":"2026-12-04T00:00:00Z","edited_at":"2026-12-04T00:10:00Z","deleted":false},
             {"id":"c2","thread_id":"t1","author_id":"u2","body":"","created_at":"2026-12-04T02:00:00Z","edited_at":null,"deleted":true}]},
          {"id":"t2","page_id":"p1","anchor":null,"resolved_at":null,"resolved_by":null,"created_at":"2026-12-04T00:30:00Z",
           "last_at":"2026-12-04T00:30:00Z","unread_count":0,"comments":[],"future_field":1},
          {"id":"t3","page_id":"p1","anchor":{"line_start":0,"line_end":0,"quote":"消えた文","prefix":"","suffix":"","state":"orphaned","rev_id":"r1"},
           "resolved_at":"2026-12-04T03:00:00Z","resolved_by":"u1","created_at":"2026-12-03T00:00:00Z","last_at":"2026-12-03T00:00:00Z",
           "unread_count":0,"comments":[]},
          {"page_id":"p1","broken":true}
        ]}
        """#
        let out = try JSON.snakeDecoder.decode(CommentsOut.self, from: Data(json.utf8))
        XCTAssertEqual(out.threads.map(\.id), ["t1", "t2", "t3"]) // the broken one is left out, not the list
        XCTAssertEqual(out.headRevId, "r3")
        XCTAssertEqual(out.open.map(\.id), ["t1", "t2"])
        XCTAssertEqual(out.resolved.map(\.id), ["t3"])
        XCTAssertEqual(out.newest, "2026-12-04T02:00:00Z")
        let first = out.threads[0]
        XCTAssertEqual(first.anchor, CommentAnchor(lineStart: 4, lineEnd: 5, quote: "来週までに", suffix: "提出", state: "ok", revId: "r3"))
        XCTAssertEqual(first.starterId, "u1")
        XCTAssertTrue(first.marked)
        XCTAssertEqual(first.comments[0].editedAt, "2026-12-04T00:10:00Z")
        XCTAssertTrue(first.comments[1].deleted)
        XCTAssertNil(out.threads[1].anchor)
        XCTAssertTrue(out.threads[2].anchor?.orphaned == true)
        XCTAssertTrue(out.threads[2].resolved)
        // One thread as a write answers it.
        let thread = try JSON.snakeDecoder.decode(CommentThread.self, from: Data(#"{"id":"t9","page_id":"p1","anchor":null,"resolved_at":null,"resolved_by":null,"created_at":"x","last_at":"x","unread_count":0,"comments":[{"id":"t9","thread_id":"t9","author_id":"me","body":"hi","created_at":"x","edited_at":null,"deleted":false}]}"#.utf8))
        XCTAssertEqual(thread.comments.map(\.body), ["hi"])
        // wiki.commented's data.
        let notice = try JSONValue.object(["page_id": .string("p1"), "thread_id": .string("t1"), "comment_id": .string("c2"), "title": .string("規則"),
                                           "by_user_id": .string("u1"), "reason": .string("thread")]).decode(WikiCommentNotice.self)
        XCTAssertEqual(notice, WikiCommentNotice(pageId: "p1", threadId: "t1", commentId: "c2", title: "規則", byUserId: "u1", reason: "thread"))
        XCTAssertEqual(notice.text { _ in "山田" }, "山田 が「規則」にコメントしました")
        XCTAssertEqual(WikiCommentNotice(pageId: "p", threadId: "t", title: " ", byUserId: "x").text { _ in nil }, "メンバー が「ページ」にコメントしました")
    }

    func testActivityCommentItemsDecodeAndNameTheirThread() throws {
        let json = #"""
        {"items":[
          {"kind":"page_comment","at":"2026-12-04T01:00:00Z","id":"i7","read":false,
           "page":{"item_id":"i7","page_id":"p1","title":"実験ノート","icon":"🧪","excerpt":"ここ確認して","rev_id":null,"level":null,"thread_id":"t1","comment_id":"c2"},
           "actor_ids":["u1"]}
        ],"next_cursor":null,"read_at":"2026-12-03T00:00:00Z"}
        """#
        let list = try JSON.snakeDecoder.decode(ActivityListOut.self, from: Data(json.utf8))
        let item = try XCTUnwrap(list.items.first)
        XCTAssertEqual(item.page?.threadId, "t1")
        XCTAssertEqual(item.page?.commentId, "c2")
        XCTAssertEqual(item.id, "page_comment:i7")
        XCTAssertEqual(ActivityRules.headlineText(item) { _ in "山田" }, "山田 が「🧪 実験ノート」にコメントしました")
        XCTAssertEqual(ActivityRules.excerpt(item, users: [:]), "ここ確認して")
        XCTAssertEqual(ActivityRules.whereText(item, conversation: ""), "ドキュメント")
        XCTAssertEqual(ActivityRules.append([], list.items).count, 1)
        XCTAssertTrue(ApiClient.activityInclude.contains("page_comment"))
        // A mention's page has no thread.
        XCTAssertNil(ActivityPage(itemId: "i", pageId: "p").threadId)
    }

    // MARK: opening a thread from outside the page

    func testACommentPushOpensThePageAtItsThread() {
        let payload = PushPayload(userInfo: ["kind": "page", "page_id": "p1", "comment_thread_id": "t1", "workspace_id": "w"])
        XCTAssertTrue(payload.opensPage)
        XCTAssertEqual(payload.commentThreadId, "t1")
        XCTAssertNil(PushPayload(userInfo: ["kind": "page", "page_id": "p1"]).commentThreadId) // a mention's: the page only

        let hub = WikiCommentsHub(api: nil)
        let now = Date()
        hub.requestThread(pageId: "P1", threadId: "T1", now: now)
        XCTAssertNil(hub.take(for: "p2", now: now)) // another page's stays
        XCTAssertEqual(hub.take(for: "p1", now: now), "t1")
        XCTAssertNil(hub.take(for: "p1", now: now)) // taken once
        hub.requestThread(pageId: "p1", threadId: "t2", now: now)
        XCTAssertNil(hub.take(for: "p1", now: now.addingTimeInterval(WikiCommentsHub.requestLifetime + 1))) // too old
        XCTAssertNil(hub.request)
    }

    // MARK: the hub against a fake server

    private func hub(_ server: FakeCommentsServer) -> WikiCommentsHub { WikiCommentsHub(api: server, delay: 0) }

    func testThreadsAreWrittenRepliedResolvedReopenedEditedAndDeleted() async throws {
        let server = FakeCommentsServer()
        let hub = hub(server)
        await hub.load("p1")
        XCTAssertEqual(hub.comments("p1")?.threads, [])
        XCTAssertTrue(hub.available)

        // A thread on a block and one on the whole page (the block's sorts first).
        let anchor = CommentAnchorIn(lineStart: 3, lineEnd: 4, quote: "来週までに", revId: "rev-1")
        let pageThread = try await hub.create(pageId: "p1", body: "全体について", anchor: nil, clientId: "k1")
        let blockThread = try await hub.create(pageId: "p1", body: "ここ <@u2>", anchor: anchor, clientId: "k2")
        XCTAssertEqual(server.creates.last?.anchor, anchor)
        XCTAssertEqual(hub.comments("p1")?.open.map(\.id), [blockThread.id, pageThread.id])
        XCTAssertEqual(hub.comments("p1")?.openCount, 2)
        // A retry with the same client id is the same comment (no second thread).
        let again = try await hub.create(pageId: "p1", body: "ここ <@u2>", anchor: anchor, clientId: "k2")
        XCTAssertEqual(again.id, blockThread.id)
        XCTAssertEqual(hub.comments("p1")?.threads.count, 2)

        // A reply, then resolve: replying to a resolved thread is refused until it is reopened.
        try await hub.reply(pageId: "p1", threadId: blockThread.id, body: "了解", clientId: "k3")
        XCTAssertEqual(hub.comments("p1")?.threads.first { $0.id == blockThread.id }?.comments.map(\.body), ["ここ <@u2>", "了解"])
        try await hub.setResolved(pageId: "p1", threadId: blockThread.id, true)
        XCTAssertEqual(hub.comments("p1")?.resolved.map(\.id), [blockThread.id])
        XCTAssertEqual(hub.comments("p1")?.openCount, 1)
        do {
            try await hub.reply(pageId: "p1", threadId: blockThread.id, body: "まだ", clientId: "k4")
            XCTFail("a reply to a resolved thread")
        } catch ApiError.api(let status, let code, _) {
            XCTAssertEqual(status, 409)
            XCTAssertEqual(code, "wiki_comment_resolved")
            XCTAssertNotNil(ErrorMessages.byCode[code]) // the shared table has its words
        }
        try await hub.setResolved(pageId: "p1", threadId: blockThread.id, false)
        XCTAssertEqual(hub.comments("p1")?.openCount, 2)

        // Edit mine; someone else's is refused (the server's rule; the sheet offers it only to the author).
        let mine = try XCTUnwrap(hub.comments("p1")?.threads.first { $0.id == pageThread.id }?.comments.first)
        try await hub.edit(pageId: "p1", commentId: mine.id, body: "全体について（直した）")
        let edited = try XCTUnwrap(hub.comments("p1")?.threads.first { $0.id == pageThread.id }?.comments.first)
        XCTAssertEqual(edited.body, "全体について（直した）")
        XCTAssertNotNil(edited.editedAt)

        // Delete: a thread with other comments keeps the deleted one; a thread with none left goes.
        try await hub.delete(pageId: "p1", commentId: blockThread.id)
        XCTAssertEqual(hub.comments("p1")?.threads.first { $0.id == blockThread.id }?.comments.map(\.deleted), [true, false])
        try await hub.delete(pageId: "p1", commentId: pageThread.id)
        XCTAssertNil(hub.comments("p1")?.threads.first { $0.id == pageThread.id })
        XCTAssertEqual(server.calls.filter { $0.hasPrefix("delete:") }.count, 2)
    }

    func testOpeningTheCommentsReadsUpToTheNewest() async throws {
        let server = FakeCommentsServer()
        let hub = hub(server)
        let thread = server.add(pageId: "p1", by: "u2", body: "見てください")
        server.addReply(to: thread, by: "u3", body: "私も")
        await hub.load("p1")
        XCTAssertEqual(hub.comments("p1")?.unreadCount, 2)
        XCTAssertNil(hub.comments("p1")?.readAt)
        await hub.markRead("p1")
        XCTAssertEqual(server.reads, [hub.comments("p1")?.newest].compactMap { $0 })
        XCTAssertEqual(hub.comments("p1")?.unreadCount, 0)
        // Nothing unread: nothing sent.
        await hub.markRead("p1")
        XCTAssertEqual(server.reads.count, 1)
        // A new comment by someone else: read up to it.
        server.addReply(to: thread, by: "u2", body: "追加")
        await hub.load("p1")
        XCTAssertEqual(hub.comments("p1")?.unreadCount, 1)
        await hub.markRead("p1")
        XCTAssertEqual(server.reads.count, 2)
        XCTAssertEqual(hub.comments("p1")?.unreadCount, 0)
    }

    func testEventsAndReconnectsReadThePagesOnScreenAgain() async throws {
        let server = FakeCommentsServer()
        let hub = hub(server)
        hub.watch("p1")
        await hub.settled()
        await waitFor { server.calls.filter { $0 == "list:p1" }.count == 1 }
        // wiki.comments.changed for the page on screen: read again; for another page: nothing.
        server.add(pageId: "p1", by: "u2", body: "新しい")
        hub.changed(pageId: "p1")
        hub.changed(pageId: "p2")
        await hub.settled()
        await waitFor { hub.comments("p1")?.threads.count == 1 }
        XCTAssertEqual(server.calls.filter { $0 == "list:p2" }.count, 0)
        // A reconnect reads it again too.
        let before = server.calls.count
        hub.online()
        await waitFor { server.calls.count > before }
        XCTAssertEqual(server.calls.last, "list:p1")
        // Once the page is not on screen, its events read nothing.
        hub.unwatch("p1")
        let after = server.calls.count
        hub.changed(pageId: "p1")
        await hub.settled()
        XCTAssertEqual(server.calls.count, after)
    }

    func testAServerWithoutCommentsOffersNoneAndOfflineSaysSo() async {
        let old = FakeCommentsServer()
        old.unsupported = true
        let hub = hub(old)
        await hub.load("p1")
        XCTAssertFalse(hub.available)
        XCTAssertNil(hub.comments("p1"))
        await hub.load("p1")
        XCTAssertEqual(old.calls.count, 1) // never asked again

        let offline = FakeCommentsServer()
        offline.failNetwork = true
        let other = self.hub(offline)
        await other.load("p1")
        XCTAssertTrue(other.available)
        XCTAssertEqual(other.failures["p1"], .offline)
        offline.failNetwork = false
        await other.load("p1")
        XCTAssertNil(other.failures["p1"])
        XCTAssertNotNil(other.comments("p1"))
        XCTAssertFalse(WikiCommentsHub(api: nil).available)
    }

    /// The hub inside WikiHub: wiki.comments.changed reaches it (the engine routes it there), a reconnect too.
    func testWikiHubRoutesTheCommentEvents() async throws {
        let api = FakeWikiApi()
        let server = FakeCommentsServer()
        api.comments = server
        let wiki = WikiHub(api: api, store: Store(), feedDelay: 0)
        XCTAssertTrue(wiki.comments.available)
        wiki.comments.watch("p1")
        await waitFor { server.calls == ["list:p1"] }
        server.add(pageId: "p1", by: "u2", body: "x")
        wiki.applyEvent("wiki.comments.changed", .object(["page_id": .string("p1"), "thread_id": .null, "open_count": .number(1)]))
        await wiki.comments.settled()
        await waitFor { wiki.comments.comments("p1")?.threads.count == 1 }
        wiki.online()
        await waitFor { server.calls.count == 3 }
        // A server before M226 (the path answers a plain 404): no comments offered after the first read.
        let plain = WikiHub(api: FakeWikiApi(), store: Store())
        XCTAssertTrue(plain.comments.available)
        await plain.comments.load("p1")
        XCTAssertFalse(plain.comments.available)
    }

    // MARK: the sheet's rules

    func testTheRulesOfTheCards() {
        let starter = WikiComment(id: "t1", threadId: "t1", authorId: "me", body: "a", createdAt: "2026-12-04T00:00:00Z")
        let theirs = WikiComment(id: "c2", threadId: "t1", authorId: "u2", body: "b", createdAt: "2026-12-04T02:00:00Z")
        let gone = WikiComment(id: "c3", threadId: "t1", authorId: "u2", body: "", createdAt: "2026-12-04T03:00:00Z", deleted: true)
        let thread = CommentThread(id: "t1", pageId: "p", comments: [starter, theirs, gone])
        let viewer = CommentRights.of(level: .view, me: "me")
        let editor = CommentRights.of(level: .edit, me: "other")
        let full = CommentRights.of(level: .full, me: "other")
        XCTAssertEqual(viewer, CommentRights(me: "me", edit: false, manage: false))
        XCTAssertEqual(full, CommentRights(me: "other", edit: true, manage: true))
        // 解決 / 再開: editors and whoever started it.
        XCTAssertTrue(CommentRules.canResolve(thread, rights: viewer))
        XCTAssertTrue(CommentRules.canResolve(thread, rights: editor))
        XCTAssertFalse(CommentRules.canResolve(thread, rights: CommentRights.of(level: .view, me: "u2")))
        // 編集: the author; 削除: the author or full access; never a deleted one.
        XCTAssertTrue(CommentRules.canEdit(starter, rights: viewer))
        XCTAssertFalse(CommentRules.canEdit(theirs, rights: full))
        XCTAssertTrue(CommentRules.canDelete(theirs, rights: full))
        XCTAssertFalse(CommentRules.canDelete(theirs, rights: editor))
        XCTAssertFalse(CommentRules.canDelete(gone, rights: full))
        // The card's dot: someone else's comment after the read position as it was when the sheet opened.
        XCTAssertTrue(CommentRules.unread(thread, me: "me", seenFrom: nil))
        XCTAssertTrue(CommentRules.unread(thread, me: "me", seenFrom: "2026-12-04T01:00:00Z"))
        XCTAssertFalse(CommentRules.unread(thread, me: "me", seenFrom: "2026-12-04T02:00:00Z"))
        XCTAssertFalse(CommentRules.unread(CommentThread(id: "t", pageId: "p", comments: [starter]), me: "me", seenFrom: nil))
        // 💬's words.
        XCTAssertEqual(CommentRules.buttonLabel(open: 3, unread: false), "コメント（未解決 3 件）")
        XCTAssertEqual(CommentRules.buttonLabel(open: 0, unread: true), "コメント（未解決 0 件） · 未読のコメントがあります")
    }

    // MARK: the engine

    func testWikiCommentedReachesTheAppAndTheActivity() async throws {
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
        var notices: [WikiCommentNotice] = []
        engine.onWikiComment = { notices.append($0) }
        await engine.start()
        await settle(engine)
        let before = api.calls.filter { $0 == "activitySummary" }.count
        server.emitUserEvent(bob.id, "wiki.commented", .object([
            "page_id": .string("p1"), "thread_id": .string("t1"), "comment_id": .string("c1"), "title": .string("規則"),
            "by_user_id": .string("u1"), "reason": .string("mention"),
        ]))
        // wiki.comments.changed goes to the wiki's hub (this fake has no comments: nothing breaks).
        server.emitUserEvent(bob.id, "wiki.comments.changed", .object(["page_id": .string("p1"), "thread_id": .null, "open_count": .number(1)]))
        await settle(engine)
        XCTAssertEqual(notices, [WikiCommentNotice(pageId: "p1", threadId: "t1", commentId: "c1", title: "規則", byUserId: "u1", reason: "mention")])
        XCTAssertGreaterThan(api.calls.filter { $0 == "activitySummary" }.count, before) // the badge is read again
        engine.stop()
    }

    private func settle(_ engine: SyncEngine) async {
        for _ in 0..<50 {
            await engine.idle()
            await Task.yield()
        }
        await engine.flushActivity()
    }

    private func waitFor(_ condition: @MainActor () -> Bool, file: StaticString = #filePath, line: UInt = #line) async {
        for _ in 0..<200 {
            if condition() { return }
            try? await Task.sleep(nanoseconds: 5_000_000)
        }
        XCTFail("timed out", file: file, line: line)
    }
}

// MARK: - the fake server

/// The comments of GET / POST / PATCH / DELETE /wiki/…/comments as the server answers them (WIKI.md §34.11): a thread's
/// id is its first comment's, open threads by line then the whole page's, resolved ones after; a client id answers its
/// first comment again; a reply to a resolved thread is 409; a thread whose comments are all deleted goes.
@MainActor
final class FakeCommentsServer: WikiCommentsApi {
    var me = "me"
    var head = "rev-1"
    var unsupported = false
    var failNetwork = false
    private(set) var threads: [CommentThread] = []
    private(set) var creates: [CommentCreate] = []
    private(set) var reads: [String] = []
    private(set) var calls: [String] = []
    private var clients: [String: String] = [:]
    private var readAt: [String: String] = [:]
    private var tick = 0
    private var serial = 0

    private func now() -> String {
        tick += 1
        return String(format: "2026-12-04T%02d:%02d:%02dZ", tick / 3600, tick / 60 % 60, tick % 60)
    }

    private func nextId(_ prefix: String) -> String {
        serial += 1
        return "\(prefix)\(serial)"
    }

    private func check() throws {
        if unsupported { throw ApiError.api(status: 404, code: "not_found", message: "") }
        if failNetwork { throw ApiError.network(URLError(.notConnectedToInternet)) }
    }

    /// Someone's new thread (the tests' other people).
    @discardableResult
    func add(pageId: String, by author: String, body: String, line: Int? = nil) -> String {
        let id = nextId("t")
        let at = now()
        let anchor = line.map { CommentAnchor(lineStart: $0, lineEnd: $0, quote: "q", revId: head) }
        threads.append(CommentThread(id: id, pageId: pageId, anchor: anchor, createdAt: at, lastAt: at,
                                     comments: [WikiComment(id: id, threadId: id, authorId: author, body: body, createdAt: at)]))
        return id
    }

    func addReply(to threadId: String, by author: String, body: String) {
        guard let index = threads.firstIndex(where: { $0.id == threadId }) else { return }
        let at = now()
        threads[index].comments.append(WikiComment(id: nextId("c"), threadId: threadId, authorId: author, body: body, createdAt: at))
        threads[index].lastAt = at
    }

    func pageComments(pageId: String) async throws -> CommentsOut {
        calls.append("list:\(pageId)")
        try check()
        let mine = threads.filter { $0.pageId == pageId }
        let open = mine.filter { !$0.resolved }.sorted { a, b in
            switch (a.anchor, b.anchor) {
            case (let x?, let y?): return x.lineStart < y.lineStart
            case (.some, nil): return true
            case (nil, .some): return false
            default: return a.createdAt < b.createdAt
            }
        }
        let resolved = mine.filter(\.resolved)
        let read = readAt[pageId]
        let unread = mine.flatMap(\.comments).filter { comment in
            !comment.deleted && comment.authorId != me && (read.map { comment.createdAt > $0 } ?? true)
        }.count
        return CommentsOut(pageId: pageId, headRevId: head, threads: open + resolved, openCount: open.count, resolvedCount: resolved.count,
                           readAt: read, unreadCount: unread)
    }

    func createComment(pageId: String, _ create: CommentCreate) async throws -> CommentThread {
        calls.append("create:\(pageId)")
        try check()
        creates.append(create)
        if let known = clients[create.clientId], let thread = threads.first(where: { $0.comments.contains { $0.id == known } }) { return thread }
        let at = now()
        if let threadId = create.threadId {
            guard let index = threads.firstIndex(where: { $0.id == threadId }) else {
                throw ApiError.api(status: 404, code: "wiki_comment_not_found", message: "")
            }
            if create.anchor != nil { throw ApiError.api(status: 400, code: "invalid_comment_anchor", message: "") }
            if threads[index].resolved { throw ApiError.api(status: 409, code: "wiki_comment_resolved", message: "") }
            let id = nextId("c")
            threads[index].comments.append(WikiComment(id: id, threadId: threadId, authorId: me, body: create.body, createdAt: at))
            threads[index].lastAt = at
            clients[create.clientId] = id
            return threads[index]
        }
        let id = nextId("t")
        let anchor = create.anchor.map {
            CommentAnchor(lineStart: $0.lineStart, lineEnd: $0.lineEnd, quote: $0.quote, prefix: $0.prefix, suffix: $0.suffix, revId: head)
        }
        let thread = CommentThread(id: id, pageId: pageId, anchor: anchor, createdAt: at, lastAt: at,
                                   comments: [WikiComment(id: id, threadId: id, authorId: me, body: create.body, createdAt: at)])
        threads.append(thread)
        clients[create.clientId] = id
        return thread
    }

    func editComment(id: String, body: String) async throws -> CommentThread {
        calls.append("edit:\(id)")
        try check()
        for t in threads.indices {
            if let c = threads[t].comments.firstIndex(where: { $0.id == id && !$0.deleted }) {
                guard threads[t].comments[c].authorId == me else { throw ApiError.api(status: 403, code: "wiki_comment_edit_restricted", message: "") }
                threads[t].comments[c].body = body
                threads[t].comments[c].editedAt = now()
                return threads[t]
            }
        }
        throw ApiError.api(status: 404, code: "wiki_comment_not_found", message: "")
    }

    func deleteComment(id: String) async throws {
        calls.append("delete:\(id)")
        try check()
        for t in threads.indices {
            if let c = threads[t].comments.firstIndex(where: { $0.id == id }) {
                threads[t].comments[c].deleted = true
                threads[t].comments[c].body = ""
                if threads[t].comments.allSatisfy(\.deleted) { threads.remove(at: t) }
                return
            }
        }
    }

    func resolveCommentThread(id: String, resolved: Bool) async throws -> CommentThread {
        calls.append("\(resolved ? "resolve" : "reopen"):\(id)")
        try check()
        guard let index = threads.firstIndex(where: { $0.id == id }) else { throw ApiError.api(status: 404, code: "wiki_comment_not_found", message: "") }
        threads[index].resolvedAt = resolved ? now() : nil
        threads[index].resolvedBy = resolved ? me : nil
        return threads[index]
    }

    func readComments(pageId: String, readAt at: String) async throws -> String {
        calls.append("read:\(pageId)")
        try check()
        reads.append(at)
        if let known = readAt[pageId], known >= at { return known }
        readAt[pageId] = at
        return at
    }
}

extension FakeWikiApi: WikiCommentsApi {
    private func commentsServer() throws -> FakeCommentsServer {
        guard let comments else { throw ApiError.api(status: 404, code: "not_found", message: "") }
        return comments
    }

    func pageComments(pageId: String) async throws -> CommentsOut { try await commentsServer().pageComments(pageId: pageId) }
    func createComment(pageId: String, _ create: CommentCreate) async throws -> CommentThread {
        try await commentsServer().createComment(pageId: pageId, create)
    }
    func editComment(id: String, body: String) async throws -> CommentThread { try await commentsServer().editComment(id: id, body: body) }
    func deleteComment(id: String) async throws { try await commentsServer().deleteComment(id: id) }
    func resolveCommentThread(id: String, resolved: Bool) async throws -> CommentThread {
        try await commentsServer().resolveCommentThread(id: id, resolved: resolved)
    }
    func readComments(pageId: String, readAt: String) async throws -> String { try await commentsServer().readComments(pageId: pageId, readAt: readAt) }
}
