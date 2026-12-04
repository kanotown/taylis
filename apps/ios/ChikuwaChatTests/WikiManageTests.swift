import XCTest
@testable import ChikuwaChat

/// M225 (docs/WIKI.md §34.3-7, §34.6 U7): what the phone does with a page besides reading and editing it — the rights
/// (lock included), 「移動先…」's choices and places, the move's confirmation, the hub's trash / restore / move / version
/// restore against a fake server, who has access, 「ページ内を検索」's matches, 「ページの情報」's counts and record, and the
/// API's shapes.

private func page(_ id: String, parent: String? = nil, kind: String = "page", position: String = "a0", title: String? = nil,
                  level: WikiLevel = .full, isPrivate: Bool = false, template: Bool = false, locked: Bool = false, version: Int = 1) -> WikiPageItem {
    WikiPageItem(id: id, parentId: parent, position: position, kind: kind, title: title ?? id, version: version, headRevId: "r-\(id)-\(version)",
                 myLevel: level, isPrivate: isPrivate, isTemplate: template, locked: locked)
}

private func out(_ item: WikiPageItem, body: String = "") -> WikiPageOut {
    WikiPageOut(content: WikiPageContent(item: item, body: body))
}

@MainActor
final class WikiManageRulesTests: XCTestCase {
    func testTrashAndMoveFollowTheLevelsAndTheLock() {
        // A page or a database: full access; a row: edit (adding and changing rows); never a locked page on its own.
        XCTAssertTrue(WikiManage.canTrash(page("p"), level: .full))
        XCTAssertFalse(WikiManage.canTrash(page("p"), level: .edit))
        XCTAssertTrue(WikiManage.canTrash(page("d", kind: "database"), level: .full))
        XCTAssertTrue(WikiManage.canTrash(page("r", kind: "row"), level: .edit))
        XCTAssertFalse(WikiManage.canTrash(page("r", kind: "row"), level: .view))
        XCTAssertFalse(WikiManage.canTrash(page("p", locked: true), level: .full))
        XCTAssertFalse(WikiManage.canTrash(page("r", kind: "row", locked: true), level: .full))
        XCTAssertFalse(WikiManage.canTrash(nil, level: .full))
        XCTAssertFalse(WikiManage.canTrash(page("p"), level: nil))
        // Moving: full, not locked, not a row (it stays in its database) nor a page template (the top level only).
        XCTAssertTrue(WikiManage.canMove(page("p"), level: .full))
        XCTAssertTrue(WikiManage.canMove(page("d", kind: "database"), level: .full))
        XCTAssertFalse(WikiManage.canMove(page("p"), level: .edit))
        XCTAssertFalse(WikiManage.canMove(page("p", locked: true), level: .full))
        XCTAssertFalse(WikiManage.canMove(page("r", kind: "row"), level: .full))
        XCTAssertFalse(WikiManage.canMove(page("t", template: true), level: .full))
    }

    func testTheHistoryRestoresWithEditUnlessLockedAndErasesWithFull() {
        XCTAssertTrue(WikiManage.canRestoreVersion(level: .edit, locked: false))
        XCTAssertTrue(WikiManage.canRestoreVersion(level: .full, locked: false))
        XCTAssertFalse(WikiManage.canRestoreVersion(level: .full, locked: true))
        XCTAssertFalse(WikiManage.canRestoreVersion(level: .view, locked: false))
        XCTAssertFalse(WikiManage.canRestoreVersion(level: nil, locked: false))
        XCTAssertEqual(WikiManage.historyRights(level: .view), CanvasRights())
        XCTAssertEqual(WikiManage.historyRights(level: .edit), CanvasRights(edit: true))
        XCTAssertEqual(WikiManage.historyRights(level: .full), CanvasRights(edit: true, erase: true))
        XCTAssertTrue(WikiManage.canPurge(isAdmin: true))
        XCTAssertFalse(WikiManage.canPurge(isAdmin: false))
    }

    private var tree: WikiTree {
        WikiTree(pages: [
            page("lab", position: "a0", title: "研究室マニュアル"),
            page("gpu", parent: "lab", position: "a0", title: "計算機"),
            page("gpu2", parent: "gpu", position: "a0", title: "GPU の予約"),
            page("seminar", parent: "lab", position: "a1", title: "ゼミ"),
            page("notes", position: "a1", title: "メモ", level: .view),
            page("db", kind: "database", position: "a2", title: "論文"),
            page("mine", position: "a0", title: "下書き", isPrivate: true),
            page("calc", parent: "seminar", position: "a0", title: "計算の手順", level: .edit),
        ], cursor: 1)
    }

    func testTheMoveOffersPagesIEditOutsideItsOwnSubtreeWithTheirPlace() {
        // 「計算機」 (under 「研究室マニュアル」): not itself or below it, not its parent, not a database, not view only.
        let choices = WikiManage.moveChoices(tree, pageId: "gpu", query: "")
        XCTAssertEqual(Set(choices.map(\.page.id)), ["seminar", "mine", "calc"])
        // The shallow ones first; each with the titles above it.
        XCTAssertEqual(choices.first { $0.page.id == "calc" }?.path, ["研究室マニュアル", "ゼミ"])
        XCTAssertEqual(choices.last?.page.id, "calc")
        // Words: every one in the title or the titles above it (NFKC, any case); the title's own first.
        XCTAssertEqual(WikiManage.moveChoices(tree, pageId: "mine", query: "計算").map(\.page.id), ["gpu", "calc", "gpu2"])
        XCTAssertEqual(WikiManage.moveChoices(tree, pageId: "mine", query: "ｾﾞﾐ").map(\.page.id), ["seminar", "calc"])
        XCTAssertEqual(WikiManage.moveChoices(tree, pageId: "mine", query: "研究室 手順").map(\.page.id), ["calc"])
        XCTAssertEqual(WikiManage.moveChoices(tree, pageId: "mine", query: "存在しない"), [])
    }

    func testTheTopLevelIsOfferedToMembersForAPageBelowAnother() {
        XCTAssertTrue(WikiManage.offersTopLevel(tree, pageId: "gpu", isGuest: false, query: ""))
        XCTAssertFalse(WikiManage.offersTopLevel(tree, pageId: "gpu", isGuest: true, query: ""))
        XCTAssertFalse(WikiManage.offersTopLevel(tree, pageId: "gpu", isGuest: false, query: "ゼミ"))
        XCTAssertFalse(WikiManage.offersTopLevel(tree, pageId: "lab", isGuest: false, query: ""))
        // A parent I cannot read: top level for me already.
        let orphan = WikiTree(pages: [page("x", parent: "hidden")], cursor: 1)
        XCTAssertFalse(WikiManage.offersTopLevel(orphan, pageId: "x", isGuest: false, query: ""))
    }

    func testAMovedPageGoesAfterTheLastChildOrFirstAmongItsHeadingsRoots() {
        XCTAssertEqual(WikiManage.endOf(tree, pageId: "calc", parentId: "lab"), WikiMoveTarget(parentId: "lab", afterId: "seminar"))
        XCTAssertEqual(WikiManage.endOf(tree, pageId: "seminar", parentId: "lab"), WikiMoveTarget(parentId: "lab", afterId: "gpu"))
        XCTAssertEqual(WikiManage.endOf(tree, pageId: "gpu", parentId: "mine"), WikiMoveTarget(parentId: "mine"))
        // The top level: first among the roots of its own heading (共有 / プライベート is who reads it, not a place).
        XCTAssertEqual(WikiManage.endOf(tree, pageId: "gpu", parentId: nil), WikiMoveTarget(parentId: nil, beforeId: "lab"))
        XCTAssertEqual(WikiTree(pages: [page("a", parent: "b")], cursor: 1).descendants(of: "b"), ["a"])
        XCTAssertEqual(tree.descendants(of: "lab"), ["gpu", "seminar", "gpu2", "calc"])
    }

    func testAMoveIsConfirmedWhenItChangesWhoSeesThePage() {
        let none = WikiMoveOut(dryRun: true, page: nil)
        XCTAssertFalse(WikiManage.needsConfirmation(none))
        let changes = [
            WikiAccessChange(principalType: "workspace", principalId: nil, before: "edit", after: nil),
            WikiAccessChange(principalType: "group", principalId: "g1", before: nil, after: "view"),
            WikiAccessChange(principalType: "user", principalId: "u1", before: "full", after: "edit"),
            WikiAccessChange(principalType: "user", principalId: "u2", before: "view", after: "full"),
        ]
        XCTAssertTrue(WikiManage.needsConfirmation(WikiMoveOut(dryRun: true, page: nil, changes: changes)))
        XCTAssertTrue(WikiManage.needsConfirmation(WikiMoveOut(dryRun: true, page: nil, changes: [], managerLost: true)))
        let effects = WikiManage.effects(changes)
        XCTAssertEqual(effects.gains.map(\.id), ["group:g1", "user:u2"])
        XCTAssertEqual(effects.losses.map(\.id), ["workspace:", "user:u1"])
        XCTAssertEqual(WikiManage.levelName("full"), "フルアクセス")
        XCTAssertEqual(WikiManage.levelName(nil), "なし")
    }

    func testTheMoveAsksWithTheServersShape() {
        let move = WikiMove(target: WikiMoveTarget(parentId: "p", afterId: "s"), keepAccess: true, dryRun: false)
        XCTAssertEqual(move.json, .object(["parent_id": .string("p"), "before_id": .null, "after_id": .string("s"), "keep_access": .bool(true),
                                           "dry_run": .bool(false)]))
        XCTAssertEqual(WikiMove(target: WikiMoveTarget(parentId: nil, beforeId: "f"), dryRun: true).json,
                       .object(["parent_id": .null, "before_id": .string("f"), "after_id": .null, "keep_access": .bool(false), "dry_run": .bool(true)]))
    }

    func testWhoHasAccessIsSortedAndSaysWhereItComesFrom() throws {
        let json = ##"{"page_id":"p","inherit_access":true,"own":[{"principal_type":"user","principal_id":"u2","level":"full"}],"effective":[{"principal_type":"user","principal_id":"u2","level":"full","source_page_id":"p","inherited":false,"source_title":null},{"principal_type":"user","principal_id":"u1","level":"edit","source_page_id":"root","inherited":true,"source_title":"研究室"},{"principal_type":"group","principal_id":"g1","level":"view","source_page_id":null,"inherited":true,"source_title":null},{"principal_type":"workspace","principal_id":null,"level":"edit","source_page_id":"root","inherited":true,"source_title":"研究室"}],"my_level":"full"}"##
        let access = try JSON.snakeDecoder.decode(WikiAccessOut.self, from: Data(json.utf8))
        let names = ["user:u1": "佐藤", "user:u2": "伊藤", "group:g1": "M2"]
        let sorted = WikiManage.sortedEntries(access.effective) { names[$0.key] ?? "全員" }
        // Everyone, groups, people; the stronger level first; then by name.
        XCTAssertEqual(sorted.map(\.id), ["workspace:", "group:g1", "user:u2", "user:u1"])
        XCTAssertEqual(WikiManage.sourceLine(sorted[0]), "「研究室」から")
        XCTAssertEqual(WikiManage.sourceLine(sorted[1]), "上位のページから")
        XCTAssertEqual(WikiManage.sourceLine(sorted[2]), "このページで共有")
        // A row has no sharing of its own: not offered there.
        XCTAssertTrue(WikiManage.offersSharing(page("p")))
        XCTAssertTrue(WikiManage.offersSharing(page("d", kind: "database")))
        XCTAssertFalse(WikiManage.offersSharing(page("r", kind: "row")))
        XCTAssertFalse(WikiManage.offersSharing(nil))
        XCTAssertEqual(WikiManage.inheritLine(access), "親ページの共有を受け継いでいます")
        var stopped = access
        stopped.inheritAccess = false
        XCTAssertEqual(WikiManage.inheritLine(stopped), "親ページから受け継いでいません")
        stopped = WikiAccessOut(pageId: "p", inheritAccess: true, own: [], effective: [access.effective[0]], myLevel: "full")
        XCTAssertNil(WikiManage.inheritLine(stopped))
        // A principal's name: everyone, a group, a person (and 「メンバー」 for someone unknown).
        let store = Store()
        XCTAssertEqual(WikiPrincipalLabel.name(WikiPrincipal(type: "workspace", id: nil), store: store), "ワークスペースの全員")
        XCTAssertEqual(WikiPrincipalLabel.name(WikiPrincipal(type: "group", id: "zz"), store: store), "グループ")
        XCTAssertEqual(WikiPrincipalLabel.name(WikiPrincipal(type: "user", id: "zz"), store: store), "メンバー")
    }
}

// MARK: - the hub against the fake server

@MainActor
final class WikiManageHubTests: XCTestCase {
    private func hub(_ api: FakeWikiApi) -> WikiHub {
        WikiHub(api: api, store: Store(), options: CanvasSaverOptions(debounce: 2, refreshDebounce: 0, retryDelays: [1]), feedDelay: 0)
    }

    private func setUp(_ api: FakeWikiApi, _ items: [WikiPageItem]) async -> WikiHub {
        api.tree = items
        api.cursor = 3
        for item in items { api.pages[item.id] = out(item, body: "本文 \(item.id)") }
        let hub = hub(api)
        await hub.bootstrap(WikiBootstrap(changeSeq: 3))
        return hub
    }

    func testTrashTakesThePageAndItsSubtreeOutOfTheTreeAndMyLists() async throws {
        let api = FakeWikiApi()
        let hub = await setUp(api, [page("a"), page("b", parent: "a"), page("c", parent: "b"), page("z")])
        api.favorites = ["b", "z"]
        api.recent = [RecentPage(page: page("c", parent: "b"), visitedAt: "2026-12-04T00:00:00Z")]
        await hub.loadFavorites()
        await hub.loadRecent()
        try await hub.trash("a")
        XCTAssertEqual(api.calls.filter { $0.hasPrefix("trash") }, ["trash:a"])
        XCTAssertEqual(hub.tree?.pages.keys.sorted(), ["z"])
        XCTAssertEqual(hub.favorites?.map(\.id), ["z"])
        XCTAssertEqual(hub.recent?.map(\.id), [])
        // The feed is read after it (the server's removed ids follow).
        XCTAssertEqual(api.calls.last, "changes:3")
        // The trash lists it; 「戻す」 brings it back into the tree.
        let listed = try await hub.trashed()
        XCTAssertEqual(listed.map(\.id), ["a"])
        let back = try await hub.restore("a")
        XCTAssertEqual(back.id, "a")
        XCTAssertNotNil(hub.tree?.page("a"))
        XCTAssertNil(hub.tree?.page("a")?.deletedAt)
        let after = try await hub.trashed()
        XCTAssertEqual(after, [])
    }

    func testALockedPageAndALevelTooLowAreRefusedAndNothingLeaves() async {
        let api = FakeWikiApi()
        let hub = await setUp(api, [page("l", locked: true), page("e", level: .edit)])
        do {
            try await hub.trash("l")
            XCTFail("a locked page went to the trash")
        } catch ApiError.api(let status, let code, _) {
            XCTAssertEqual(status, 409)
            XCTAssertEqual(code, "wiki_page_locked")
        } catch {
            XCTFail("\(error)")
        }
        do {
            try await hub.trash("e")
            XCTFail("edit trashed a page")
        } catch ApiError.api(let status, _, _) {
            XCTAssertEqual(status, 403)
        } catch {
            XCTFail("\(error)")
        }
        XCTAssertEqual(hub.tree?.pages.keys.sorted(), ["e", "l"])
    }

    func testARowGoesToTheTrashWithEditAndItsDatabaseReadsAgain() async throws {
        let api = FakeWikiApi()
        let hub = await setUp(api, [page("db", kind: "database")])
        let row = page("r1", parent: "db", kind: "row", level: .edit)
        api.pages["r1"] = out(row)
        let saver = try XCTUnwrap(hub.hold("r1"))
        await saver.settled()
        let before = hub.rowsSignal["db"] ?? 0
        try await hub.trash("r1")
        XCTAssertEqual(hub.rowsSignal["db"], before + 1)
        XCTAssertEqual(saver.status, .gone)
        let back = try await hub.restore("r1")
        XCTAssertEqual(back.item.kind, "row")
        XCTAssertEqual(hub.rowsSignal["db"], before + 2)
        hub.release("r1")
    }

    func testAPurgeIsTheAdministratorsAndGoesForGood() async throws {
        let api = FakeWikiApi()
        let hub = await setUp(api, [page("a")])
        try await hub.trash("a")
        try await hub.purge("a")
        XCTAssertEqual(api.calls.filter { $0.hasPrefix("purge") }, ["purge:a"])
        let left = try await hub.trashed()
        XCTAssertEqual(left, [])
    }

    func testTheMoveAsksFirstThenTakesItsNewPlace() async throws {
        let api = FakeWikiApi()
        let hub = await setUp(api, [page("a"), page("b"), page("c", parent: "a")])
        api.dryRuns["b"] = WikiMoveOut(dryRun: true, page: nil,
                                       changes: [WikiAccessChange(principalType: "workspace", principalId: nil, before: "edit", after: nil)])
        let dry = try await hub.moveDryRun("c", to: WikiMoveTarget(parentId: "b"))
        XCTAssertTrue(WikiManage.needsConfirmation(dry))
        XCTAssertEqual(api.moves.last?.move.dryRun, true)
        XCTAssertEqual(hub.tree?.page("c")?.parentId, "a") // nothing moved
        let moved = try await hub.move("c", to: WikiMoveTarget(parentId: "b"), keepAccess: true)
        XCTAssertEqual(moved.page?.parentId, "b")
        XCTAssertEqual(api.moves.last?.move.keepAccess, true)
        XCTAssertEqual(api.moves.last?.move.dryRun, false)
        XCTAssertEqual(hub.tree?.children(of: "b").map(\.id), ["c"])
        XCTAssertTrue(hub.expanded.contains("b"))
        XCTAssertEqual(api.calls.last, "changes:3")
        // A move that would leave nobody to manage it: refused unless it keeps who sees it.
        api.dryRuns[""] = WikiMoveOut(dryRun: true, page: nil, changes: [], managerLost: true)
        do {
            _ = try await hub.move("c", to: WikiMoveTarget(parentId: nil), keepAccess: false)
            XCTFail("moved without a manager")
        } catch ApiError.api(_, let code, _) {
            XCTAssertEqual(code, "page_last_manager")
        }
        XCTAssertEqual(hub.tree?.page("c")?.parentId, "b")
    }

    func testAVersionRestoreKeepsOneKeyAcrossRetriesAndIsRefusedOnALockedPage() async throws {
        let api = FakeWikiApi()
        let hub = await setUp(api, [page("p", level: .edit), page("l", level: .full, locked: true)])
        let saver = try XCTUnwrap(hub.hold("p"))
        await saver.settled()
        api.restoreFailures = [ApiError.network(URLError(.timedOut)), ApiError.api(status: 503, code: "unavailable", message: "")]
        let restored = try await hub.restoreRevision("p", revisionId: "r1", retryDelay: 0)
        XCTAssertEqual(restored.body, "restored r1")
        XCTAssertEqual(api.restoreKeys.count, 3)
        XCTAssertEqual(Set(api.restoreKeys).count, 1)
        XCTAssertEqual(hub.pages["p"]?.body, "restored r1")
        // The open page reads the restored body (as after anyone's save).
        for _ in 0..<100 where saver.text != "restored r1" { try await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertEqual(saver.text, "restored r1")
        hub.release("p")
        // A locked page: 409 wiki_page_locked, not retried.
        api.restoreKeys = []
        do {
            _ = try await hub.restoreRevision("l", revisionId: "r1", retryDelay: 0)
            XCTFail("restored a locked page")
        } catch ApiError.api(let status, let code, _) {
            XCTAssertEqual(status, 409)
            XCTAssertEqual(code, "wiki_page_locked")
        }
        XCTAssertEqual(api.restoreKeys.count, 1)
        // Names and erasures go to the page's versions.
        _ = try await hub.labelRevision("p", revisionId: "r1", label: "  提出版  ")
        _ = try await hub.eraseRevision("p", revisionId: "r0")
        XCTAssertEqual(api.calls.suffix(2), ["label-rev:p:r1:提出版", "erase-rev:p:r0"])
    }

    func testAccessInfoAndTheRecordComeFromTheServer() async throws {
        let api = FakeWikiApi()
        let hub = await setUp(api, [page("p")])
        api.access = WikiAccessOut(pageId: "p", inheritAccess: true, own: [], effective: [], myLevel: "view")
        api.info = WikiPageInfo(pageId: "p", createdAt: "", createdBy: "u1", updatedAt: "", updatedBy: "u1", versions: 3)
        api.activityPages[""] = WikiActivityPage(items: [WikiActivityItem(kind: "edited", at: "t")], nextCursor: "c1")
        api.activityPages["c1"] = WikiActivityPage(items: [WikiActivityItem(kind: "created", at: "t0")], nextCursor: nil)
        let access = try await hub.access("p")
        XCTAssertEqual(access.myLevel, "view")
        let info = try await hub.info("p")
        XCTAssertEqual(info.versions, 3)
        let first = try await hub.activity("p")
        XCTAssertEqual(first.nextCursor, "c1")
        let older = try await hub.activity("p", cursor: first.nextCursor)
        XCTAssertEqual(older.items.map(\.kind), ["created"])
    }
}

// MARK: - find in the page, the counts, the record

@MainActor
final class WikiPageTextTests: XCTestCase {
    private let body = """
    # 実験の手順
    まず **GPU** を予約する。gpu は 2 台。
    <@11111111-1111-1111-1111-111111111111> に連絡

    ::: toggle 詳しい手順
    GPU の電源を入れる
    ::: callout 💡
    GPU の温度に注意
    :::
    :::

    - [ ] GPU を返す
    ```
    nvidia-smi gpu
    ```
    """

    private func pieces() -> [WikiPageText.Piece] {
        WikiPageText.pieces(body, user: { $0 == "11111111-1111-1111-1111-111111111111" ? "佐藤" : nil }, group: { _ in nil })
    }

    func testTheTextIsWhatTheReaderShowsBlockByBlock() {
        let all = pieces()
        XCTAssertEqual(all.first?.text, "実験の手順")
        XCTAssertTrue(all.contains { $0.text == "まず GPU を予約する。gpu は 2 台。" })
        // A mention by its name, the task without its box, the code as written.
        XCTAssertTrue(all.contains { $0.text == "@佐藤 に連絡" })
        XCTAssertTrue(all.contains { $0.text == "GPU を返す" })
        XCTAssertTrue(all.contains { $0.text == "nvidia-smi gpu" })
        // Inside the toggle: its top-level block, and the toggle to open.
        let inside = all.first { $0.text == "GPU の温度に注意" }
        XCTAssertEqual(inside?.top, 4)
        XCTAssertEqual(inside?.toggles, [4])
        XCTAssertEqual(all.first { $0.text == "詳しい手順" }?.toggles, [])
    }

    func testMatchesAreFoundInAnyCaseInOrderAndStepRoundTheEnd() {
        let matches = WikiPageText.matches(pieces(), query: "gpu")
        // Line 1 twice, the toggle's two, the task, the code.
        XCTAssertEqual(matches.count, 6)
        XCTAssertEqual(matches.map(\.top), [1, 1, 4, 4, 11, 12])
        XCTAssertEqual(matches[2].toggles, [4])
        XCTAssertEqual(WikiPageText.matches(pieces(), query: "手順").count, 2)
        XCTAssertEqual(WikiPageText.matches(pieces(), query: "  "), [])
        XCTAssertEqual(WikiPageText.matches(pieces(), query: "存在しない"), [])
        // Spaces count as typed: 「GPU を」 is not 「GPUを」.
        XCTAssertEqual(WikiPageText.matches(pieces(), query: "GPU を").count, 2)
        XCTAssertEqual(WikiPageText.step(5, by: 1, count: 6), 0)
        XCTAssertEqual(WikiPageText.step(0, by: -1, count: 6), 5)
        XCTAssertEqual(WikiPageText.step(0, by: 1, count: 0), 0)
        XCTAssertEqual(WikiPageText.counter(index: 2, count: 6), "3 / 6")
        XCTAssertEqual(WikiPageText.counter(index: 0, count: 0), "0 件")
    }

    func testTheCountsAreOfTheTextWithoutSpacesAndSigns() {
        let counts = WikiPageText.counts(WikiPageText.pieces("# Hello world\n\n- [x] 日本語の文", user: { _ in nil }, group: { _ in nil }))
        // "Helloworld" (10) + "日本語の文" (5): no spaces, no #, no box.
        XCTAssertEqual(counts.chars, 15)
        XCTAssertGreaterThanOrEqual(counts.words, 4) // Hello, world, and the Japanese split by the dictionary
        XCTAssertEqual(WikiPageText.counts([]).chars, 0)
        XCTAssertEqual(WikiPageText.counts([]).words, 0)
        // Emoji and combined characters count once each.
        XCTAssertEqual(WikiPageText.counts(WikiPageText.pieces("👨‍👩‍👧 が", user: { _ in nil }, group: { _ in nil })).chars, 2)
    }

    func testTheRecordReadsAsSentences() {
        let name: (String?) -> String = { $0 == "u1" ? "佐藤" : "メンバー" }
        XCTAssertEqual(WikiPageText.activity(WikiActivityItem(kind: "edited", at: "t", actorId: "u1", count: 3), name: name), "佐藤 が編集（3 版）")
        XCTAssertEqual(WikiPageText.activity(WikiActivityItem(kind: "edited", at: "t", actorId: "u1"), name: name), "佐藤 が編集")
        XCTAssertEqual(WikiPageText.activity(WikiActivityItem(kind: "renamed", at: "t", actorId: "u1", titleBefore: "", titleAfter: "新"), name: name),
                       "佐藤 が題名を「無題」から「新」に変更")
        let moved = WikiActivityItem(kind: "moved", at: "t", actorId: nil, fromParent: WikiCrumb(id: nil, title: nil, icon: nil, readable: false),
                                     toParent: nil)
        XCTAssertEqual(WikiPageText.activity(moved, name: name), "メンバー が「…」から「最上位」へ移動")
        XCTAssertEqual(WikiPageText.activity(WikiActivityItem(kind: "trashed", at: "t", actorId: "u1", count: 4), name: name),
                       "佐藤 がゴミ箱に移動（下のページを含めて 4 ページ）")
        XCTAssertEqual(WikiPageText.activity(WikiActivityItem(kind: "someday", at: "t", actorId: "u1"), name: name), "佐藤")
        XCTAssertEqual(WikiPageText.placeName(WikiCrumb(id: "p", title: "ゼミ", icon: nil, readable: true)), "ゼミ")
    }
}

// MARK: - the API's shapes

@MainActor
final class WikiManageApiTests: XCTestCase {
    func testTheAnswersDecode() throws {
        let move = try JSON.snakeDecoder.decode(WikiMoveOut.self, from: Data(##"{"dry_run":true,"page":null,"changes":[{"principal_type":"group","principal_id":"g1","before":null,"after":"view"}],"manager_lost":false}"##.utf8))
        XCTAssertEqual(move.changes.first?.principal, WikiPrincipal(type: "group", id: "g1"))
        XCTAssertNil(move.changes.first?.before)
        let info = try JSON.snakeDecoder.decode(WikiPageInfo.self, from: Data(##"{"page_id":"p","created_at":"2026-12-01T00:00:00Z","created_by":"u1","updated_at":"2026-12-04T00:00:00Z","updated_by":"u2","versions":12,"backlinks":2,"children":3,"editors":[{"user_id":"u1","versions":10,"last_edited_at":"2026-12-04T00:00:00Z"}],"views":{"days":30,"viewers":4,"views":9}}"##.utf8))
        XCTAssertEqual(info.views, WikiPageViews(days: 30, viewers: 4, views: 9))
        XCTAssertEqual(info.editors.first?.versions, 10)
        let activity = try JSON.snakeDecoder.decode(WikiActivityPage.self, from: Data(##"{"items":[{"kind":"moved","at":"2026-12-04T00:00:00Z","actor_id":"u1","count":1,"since":null,"title_before":null,"title_after":null,"icon_before":null,"icon_after":null,"from_parent":{"id":null,"title":null,"icon":null,"readable":false},"to_parent":null},{"kind":"icon_changed","at":"2026-12-03T00:00:00Z","actor_id":null,"icon_before":"📘","icon_after":":lab:"}],"next_cursor":"abc"}"##.utf8))
        XCTAssertEqual(activity.items.first?.fromParent?.readable, false)
        XCTAssertNil(activity.items.first?.toParent)
        XCTAssertEqual(activity.items.last?.iconAfter, ":lab:")
        XCTAssertNil(activity.items.last?.actorId)
        XCTAssertEqual(activity.nextCursor, "abc")
    }

    func testTheClientCallsTheWikiEndpoints() async throws {
        var seen: [String] = []
        StubProtocol.handler = { request in
            let body = request.httpBodyStream.map { stream -> String in
                stream.open()
                defer { stream.close() }
                var data = Data()
                var buffer = [UInt8](repeating: 0, count: 4096)
                while stream.hasBytesAvailable {
                    let n = stream.read(&buffer, maxLength: buffer.count)
                    if n <= 0 { break }
                    data.append(buffer, count: n)
                }
                return String(decoding: data, as: UTF8.self)
            } ?? ""
            seen.append(request.httpMethod! + " " + request.url!.path + (request.url!.query.map { "?" + $0 } ?? "") + (body.isEmpty ? "" : " " + body))
            let path = request.url!.path
            if path.hasSuffix("/move") { return (200, Data(#"{"dry_run":true,"page":null,"changes":[],"manager_lost":false}"#.utf8)) }
            if path.hasSuffix("/access") { return (200, Data(#"{"page_id":"p","inherit_access":true,"own":[],"effective":[],"my_level":"view"}"#.utf8)) }
            if path.hasSuffix("/activity") { return (200, Data(#"{"items":[],"next_cursor":null}"#.utf8)) }
            if path.hasSuffix("/trash") { return (200, Data("[]".utf8)) }
            return (204, Data())
        }
        defer { StubProtocol.handler = nil }
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubProtocol.self]
        let client = ApiClient(baseUrl: URL(string: "http://server")!, session: URLSession(configuration: configuration))
        client.accessToken = "a"
        _ = try await client.movePage(id: "p", WikiMove(target: WikiMoveTarget(parentId: "q"), dryRun: true))
        _ = try await client.pageAccess(id: "p")
        _ = try await client.pageActivity(id: "p", cursor: "c1")
        _ = try await client.wikiTrash()
        try await client.trashPage(id: "p")
        try await client.purgeWikiPage(id: "p")
        XCTAssertEqual(seen.count, 6)
        XCTAssertTrue(seen[0].hasPrefix("POST /api/v1/wiki/pages/p/move {"))
        XCTAssertTrue(seen[0].contains(#""dry_run":true"#))
        XCTAssertEqual(Array(seen[1...]), ["GET /api/v1/wiki/pages/p/access", "GET /api/v1/wiki/pages/p/activity?cursor=c1", "GET /api/v1/wiki/trash",
                                           "DELETE /api/v1/wiki/pages/p", "DELETE /api/v1/admin/wiki/pages/p"])
    }
}
