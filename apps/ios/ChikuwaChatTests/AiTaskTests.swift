import SwiftUI
import XCTest
@testable import ChikuwaChat

/// A fake of the channel details' AI task calls: the list, what the actions sent, and the run's states one read at a
/// time.
@MainActor
final class FakeAiTaskApi: AiTaskApi {
    var tasks: [AiTaskOut]
    var listError: Error?
    var actionError: Error?
    var previewResult: Result<AiTaskRunOut, Error> = .success(AiTaskRunOut(id: "run1", taskId: "t1", status: "pending"))
    /// GET /ai-task-runs/{id}, one answer per read (the last one repeats).
    var runAnswers: [Result<AiTaskRunOut, Error>] = []
    private(set) var listReads: [String] = []
    private(set) var patches: [(id: String, enabled: Bool)] = []
    private(set) var deletes: [String] = []
    private(set) var previews: [String] = []
    private(set) var runReads = 0

    init(tasks: [AiTaskOut] = []) {
        self.tasks = tasks
    }

    func channelAiTasks(channelId: String) async throws -> [AiTaskOut] {
        listReads.append(channelId)
        if let listError { throw listError }
        return tasks.filter { $0.channelId == channelId }
    }

    func setAiTaskEnabled(id: String, enabled: Bool) async throws -> AiTaskOut {
        patches.append((id, enabled))
        if let actionError { throw actionError }
        guard let index = tasks.firstIndex(where: { $0.id == id }) else { throw ApiError.api(status: 404, code: "ai_task_not_found", message: "") }
        tasks[index].enabled = enabled
        return tasks[index]
    }

    func deleteAiTask(id: String) async throws {
        deletes.append(id)
        if let actionError { throw actionError }
        tasks.removeAll { $0.id == id }
    }

    func previewAiTask(id: String) async throws -> AiTaskRunOut {
        previews.append(id)
        let run = try previewResult.get()
        if let index = tasks.firstIndex(where: { $0.id == id }) { tasks[index].openRunId = run.id }
        return run
    }

    func aiTaskRun(id: String) async throws -> AiTaskRunOut {
        runReads += 1
        guard !runAnswers.isEmpty else { throw ApiError.api(status: 404, code: "ai_task_run_not_found", message: "") }
        return try (runAnswers.count > 1 ? runAnswers.removeFirst() : runAnswers[0]).get()
    }
}

/// M241 (docs/AI.md §15.14): the channel details' 「AI の定期の仕事」 — decoding (also from servers before M241), the
/// rows' words (schedule, next time, maker, last result), which actions a row offers, following 今すぐ試す to its end,
/// and the list's reads and actions. Times in Asia/Tokyo.
@MainActor
final class AiTaskTests: XCTestCase {
    private typealias R = AiTaskRules
    private let channelId = "0199a0b0-1111-7000-8000-000000000001"

    override func setUp() { CalendarDates.zoneOverride = TimeZone(identifier: "Asia/Tokyo") }
    override func tearDown() { CalendarDates.zoneOverride = nil }

    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try JSON.snakeDecoder.decode(T.self, from: Data(json.utf8))
    }

    private func task(_ id: String = "t1", enabled: Bool = true, openRunId: String? = nil, ownerId: String? = "u-ebi", canManage: Bool = true,
                      schedule: RecurringSchedule = .weekly([0, 3], time: "09:00"), lastStatus: String? = nil, lastError: String? = nil) -> AiTaskOut {
        AiTaskOut(id: id, agentId: "a1", name: "論文ピックアップ", channelId: channelId, schedule: schedule, tz: "Asia/Tokyo", enabled: enabled,
                  nextRunAt: "2026-12-14T00:00:00Z", lastRunAt: lastStatus == nil ? nil : "2026-12-07T00:00:00Z", lastStatus: lastStatus,
                  lastError: lastError, openRunId: openRunId, ownerId: ownerId, canManage: canManage)
    }

    // MARK: decoding

    func testDecodesAChannelTask() throws {
        let json = """
        {"id": "t1", "agent_id": "a1", "kind": "paper_digest", "name": "論文ピックアップ", "channel_id": "c1", "instructions": "画像処理",
         "keywords": ["diffusion"], "schedule": {"kind": "weekly", "weekdays": [0, 3], "time": "09:00"}, "tz": "Asia/Tokyo", "max_items": 5,
         "sources": {"arxiv": true}, "arxiv_categories": [], "venues": [], "feeds": [], "language": "ja", "post_when_empty": false,
         "enabled": false, "next_run_at": "2026-12-14T00:00:00Z", "last_run_at": "2026-12-07T00:00:00Z", "last_status": "failed",
         "last_error": "AI の事業者が混雑しています", "last_cost_usd": 0.08, "open_run_id": "r9", "created_by": "u-ebi",
         "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z", "owner_id": "u-ebi", "can_manage": true,
         "a_later_field": {"x": 1}}
        """
        let task = try decode(AiTaskOut.self, json)
        XCTAssertEqual(task, AiTaskOut(id: "t1", agentId: "a1", name: "論文ピックアップ", channelId: "c1", schedule: .weekly([0, 3], time: "09:00"),
                                       tz: "Asia/Tokyo", enabled: false, nextRunAt: "2026-12-14T00:00:00Z", lastRunAt: "2026-12-07T00:00:00Z",
                                       lastStatus: "failed", lastError: "AI の事業者が混雑しています", openRunId: "r9", ownerId: "u-ebi", canManage: true))
    }

    /// An administrator's task (owner null) and a server that leaves out owner_id and can_manage: no owner, not managed.
    func testDecodesAnAdministratorsTaskAndMissingFields() throws {
        let admin = try decode(AiTaskOut.self, """
        {"id": "t2", "name": "毎朝", "channel_id": "c1", "schedule": {"kind": "daily", "time": "08:30"}, "tz": "Asia/Tokyo", "enabled": true,
         "next_run_at": "2026-12-10T23:30:00Z", "last_run_at": null, "last_status": null, "last_error": null, "open_run_id": null,
         "owner_id": null, "can_manage": false}
        """)
        XCTAssertNil(admin.ownerId)
        XCTAssertFalse(admin.canManage)
        XCTAssertEqual(admin.schedule.kind, "daily")
        XCTAssertEqual(admin.schedule.time, "08:30")
        XCTAssertNil(admin.lastStatus)
        XCTAssertNil(admin.openRunId)

        let bare = try decode(AiTaskOut.self, #"{"id": "t3"}"#)
        XCTAssertFalse(bare.canManage)
        XCTAssertNil(bare.ownerId)
        XCTAssertTrue(bare.enabled)
        XCTAssertEqual(bare.nextRunAt, "")
        XCTAssertThrowsError(try decode(AiTaskOut.self, #"{"name": "no id"}"#))
        XCTAssertEqual(try decode([AiTaskOut].self, #"[{"id": "a"}, {"id": "b", "can_manage": true}]"#).map(\.canManage), [false, true])
    }

    func testDecodesARun() throws {
        let run = try decode(AiTaskRunOut.self, """
        {"id": "r1", "task_id": "t1", "trigger": "preview", "status": "preview", "requested_by": "me", "created_at": "", "started_at": null,
         "finished_at": null, "since": null, "until": null, "candidate_count": 42, "picked_count": 5,
         "source_counts": {"arxiv": {"found": 30, "error": null, "requests": 1}}, "message_id": null, "body": "**新着の論文**\\n1. …",
         "error": null, "cost_usd": 0.0031}
        """)
        XCTAssertEqual(run, AiTaskRunOut(id: "r1", taskId: "t1", trigger: "preview", status: "preview", body: "**新着の論文**\n1. …",
                                         candidateCount: 42, pickedCount: 5, costUsd: 0.0031))
        XCTAssertTrue(run.isFinished)
        let pending = try decode(AiTaskRunOut.self, #"{"id": "r2"}"#)
        XCTAssertEqual(pending.status, "pending")
        XCTAssertFalse(pending.isFinished)
        XCTAssertFalse(AiTaskRunOut(id: "r", status: "running").isFinished)
        for status in ["posted", "empty", "preview", "failed", "a_later_state"] { XCTAssertTrue(AiTaskRunOut(id: "r", status: status).isFinished, status) }
    }

    func testTheStatusSaysWhetherMembersMakeTasks() throws {
        XCTAssertTrue(try decode(AiStatusOut.self, #"{"available": true, "summary_available": true, "agents": [], "member_tasks": true}"#).memberTasks)
        XCTAssertFalse(try decode(AiStatusOut.self, #"{"available": true, "summary_available": true, "agents": []}"#).memberTasks)
        XCTAssertFalse(AiStatusOut.unavailable.memberTasks)
    }

    // MARK: the rows' words

    func testSchedulesReadAsTheRecurringPostsDo() {
        XCTAssertEqual(R.scheduleText(task(), localTz: "Asia/Tokyo"), "毎週 月・木 9:00")
        XCTAssertEqual(R.scheduleText(task(schedule: RecurringSchedule(kind: "daily", time: "08:30")), localTz: "Asia/Tokyo"), "毎日 8:30")
        XCTAssertEqual(R.scheduleText(task(schedule: .weekly([6], time: "18:00")), localTz: "Asia/Tokyo"), "毎週 日 18:00")
        // A task made in another zone names it.
        XCTAssertEqual(R.scheduleText(task(), localTz: "Europe/Berlin"), "毎週 月・木 9:00 (Asia/Tokyo)")
        XCTAssertEqual(R.nextText(task()), "次は 12/14 (月) 9:00")
        XCTAssertNil(R.nextText(task(enabled: false)), "paused: resuming starts from then")
        XCTAssertEqual(R.lines(task(), userName: { _ in nil }, localTz: "Asia/Tokyo").schedule, "毎週 月・木 9:00 · 次は 12/14 (月) 9:00")
        XCTAssertEqual(R.lines(task(enabled: false), userName: { _ in nil }, localTz: "Asia/Tokyo").schedule, "毎週 月・木 9:00")
    }

    func testWhoMadeItAndTheLastResult() {
        let names = ["u-ebi": "海老原"]
        XCTAssertEqual(R.makerText(task(), userName: { names[$0] }), "作った人：海老原")
        XCTAssertEqual(R.makerText(task(ownerId: "u-gone"), userName: { names[$0] }), "作った人：?")
        XCTAssertEqual(R.makerText(task(ownerId: nil), userName: { names[$0] }), "作った人：管理者")

        XCTAssertNil(R.lastText(task()), "never ran")
        XCTAssertEqual(R.lastText(task(lastStatus: "posted")), "前回：12/7 (月) 9:00 · 投稿しました")
        XCTAssertEqual(R.lastText(task(lastStatus: "empty")), "前回：12/7 (月) 9:00 · 新しい論文なし")
        XCTAssertEqual(R.lastText(task(lastStatus: "failed", lastError: "作った人がこのチャンネルにいません")),
                       "前回：12/7 (月) 9:00 · 失敗：作った人がこのチャンネルにいません")
        XCTAssertEqual(R.lastText(task(lastStatus: "failed", lastError: " ")), "前回：12/7 (月) 9:00 · 失敗")
        XCTAssertFalse(R.lines(task(lastStatus: "posted"), userName: { names[$0] }).lastFailed)
        XCTAssertTrue(R.lines(task(lastStatus: "failed"), userName: { names[$0] }).lastFailed)
    }

    func testThePreviewsCountsAndCost() {
        let run = AiTaskRunOut(id: "r", status: "preview", candidateCount: 42, pickedCount: 5, costUsd: 0.08)
        XCTAssertEqual(R.countsText(run), "候補 42 件から 5 件")
        XCTAssertEqual(R.costText(run), "この試しの費用：$0.08（今月の予算に数えます）")
        XCTAssertEqual(R.costText(AiTaskRunOut(id: "r", status: "preview", costUsd: 0.0031)), "この試しの費用：$0.0031（今月の予算に数えます）")
        XCTAssertEqual(R.costText(AiTaskRunOut(id: "r", status: "preview")), "AI は呼んでいません（費用なし）")
        XCTAssertEqual(R.usd(0), "$0.00")
        XCTAssertEqual(R.usd(1.234), "$1.23")
    }

    // MARK: M248, the task's database

    /// The database fields decode when sent, are nil from a server before M248, and a state a later server adds is kept
    /// as it is (the row then says only which database).
    func testDecodesTheDatabaseFields() throws {
        let task = try decode(AiTaskOut.self, """
        {"id": "t1", "name": "論文ピックアップ", "database_id": "0199a0b0-2222-7000-8000-000000000002", "database_title": "論文リスト",
         "last_database_state": "done", "last_database_added": 3, "last_database_merged": 1, "last_database_error": null}
        """)
        XCTAssertEqual(task.databaseId, "0199a0b0-2222-7000-8000-000000000002")
        XCTAssertEqual(task.databaseTitle, "論文リスト")
        XCTAssertEqual(task.lastDatabaseState, "done")
        XCTAssertEqual(task.lastDatabaseAdded, 3)
        XCTAssertEqual(task.lastDatabaseMerged, 1)
        XCTAssertNil(task.lastDatabaseError)

        let older = try decode(AiTaskOut.self, #"{"id": "t2", "name": "毎朝", "last_status": "posted"}"#)
        XCTAssertNil(older.databaseId)
        XCTAssertNil(older.databaseTitle)
        XCTAssertNil(older.lastDatabaseState)
        XCTAssertNil(older.lastDatabaseAdded)
        XCTAssertNil(older.lastDatabaseMerged)
        XCTAssertNil(older.lastDatabaseError)
        XCTAssertNil(R.databaseText(older))
        XCTAssertNil(R.lines(older, userName: { _ in nil }).database)

        let later = try decode(AiTaskOut.self, #"{"id": "t3", "database_id": "d1", "database_title": null, "last_database_state": "a_later_state"}"#)
        XCTAssertEqual(later.lastDatabaseState, "a_later_state")
        XCTAssertNil(later.databaseTitle)
        XCTAssertEqual(R.databaseText(later), "データベース：（読めないデータベース）")

        let run = try decode(AiTaskRunOut.self, """
        {"id": "r1", "status": "posted", "database_state": "failed", "database_added": 0, "database_merged": 0, "database_error": "データベースが見つかりません"}
        """)
        XCTAssertEqual(run.databaseState, "failed")
        XCTAssertEqual(run.databaseAdded, 0)
        XCTAssertEqual(run.databaseError, "データベースが見つかりません")
        XCTAssertNil(try decode(AiTaskRunOut.self, #"{"id": "r2"}"#).databaseState)
    }

    func testTheDatabaseLine() {
        func db(_ title: String? = "論文リスト", state: String? = nil, added: Int? = nil, merged: Int? = nil, error: String? = nil) -> AiTaskOut {
            var out = task(lastStatus: "posted")
            out.databaseId = "d1"
            out.databaseTitle = title
            out.lastDatabaseState = state
            out.lastDatabaseAdded = added
            out.lastDatabaseMerged = merged
            out.lastDatabaseError = error
            return out
        }
        XCTAssertNil(R.databaseText(task()), "no database")
        XCTAssertEqual(R.databaseText(db()), "データベース：論文リスト", "no run went there yet")
        XCTAssertEqual(R.databaseText(db(nil)), "データベース：（読めないデータベース）")
        XCTAssertEqual(R.databaseText(db("")), "データベース：無題")
        XCTAssertEqual(R.databaseText(db(state: "done", added: 3, merged: 0)), "データベース：論文リスト · 前回 3 件を追加")
        XCTAssertEqual(R.databaseText(db(state: "done", added: 2, merged: 1)), "データベース：論文リスト · 前回 2 件を追加（1 件は既にあり）")
        XCTAssertEqual(R.databaseText(db(state: "done", added: 2, merged: 0, error: "1 件は追加できませんでした")),
                       "データベース：論文リスト · 前回 2 件を追加 · 1 件は追加できませんでした")
        XCTAssertEqual(R.databaseText(db(state: "done", added: 2, error: " ")), "データベース：論文リスト · 前回 2 件を追加")
        XCTAssertEqual(R.databaseText(db(nil, state: "pending")), "データベース：（読めないデータベース） · データベースに追加中")
        XCTAssertEqual(R.databaseText(db(state: "failed", error: "データベースが見つかりません")),
                       "データベース：論文リスト · データベースに足せませんでした：データベースが見つかりません")
        XCTAssertEqual(R.databaseText(db(state: "failed")), "データベース：論文リスト · データベースに足せませんでした")

        let failed = R.lines(db(state: "failed", error: "x"), userName: { _ in nil })
        XCTAssertEqual(failed.database, "データベース：論文リスト · データベースに足せませんでした：x")
        XCTAssertTrue(failed.databaseFailed)
        XCTAssertFalse(failed.lastFailed, "the post itself went out")
        XCTAssertFalse(R.lines(db(state: "done", added: 1), userName: { _ in nil }).databaseFailed)
        XCTAssertFalse(R.lines(db(state: "pending"), userName: { _ in nil }).databaseFailed)
    }

    /// The catalog's English and Chinese, the two counts in their places.
    func testTheDatabaseLineInEnglishAndChinese() {
        let language = UILanguage.shared
        let before = language.choice
        defer { language.set(before) }
        var out = task()
        out.databaseId = "d1"
        out.databaseTitle = "Papers"
        out.lastDatabaseState = "done"
        out.lastDatabaseAdded = 2
        out.lastDatabaseMerged = 1
        var unreadable = out
        unreadable.databaseTitle = nil
        unreadable.lastDatabaseState = "failed"
        unreadable.lastDatabaseError = "gone"

        language.set(.en)
        XCTAssertEqual(R.databaseText(out), "Database: Papers · Last time 2 added (1 already there)")
        XCTAssertEqual(R.databaseText(unreadable), "Database: (a database you can't read) · Couldn't add to the database: gone")
        language.set(.zhHans)
        XCTAssertEqual(R.databaseText(out), "数据库：Papers · 上次添加了 2 篇（1 篇已存在）")
        XCTAssertEqual(R.databaseText(unreadable), "数据库：（无法读取的数据库） · 无法添加到数据库：gone")
    }

    // MARK: M250, only to the database

    /// `post_to_channel` decodes when sent and is true from a server before M250; a task that only adds to its database
    /// says so in both lines, in the three languages.
    func testATaskThatOnlyAddsToItsDatabase() throws {
        let only = try decode(AiTaskOut.self, """
        {"id": "t1", "name": "論文", "database_id": "d1", "database_title": "関連研究", "post_to_channel": false,
         "last_run_at": "2026-12-18T00:00:00Z", "last_status": "posted", "last_database_state": "done", "last_database_added": 4,
         "last_database_merged": 0}
        """)
        XCTAssertFalse(only.postToChannel)
        XCTAssertTrue(try decode(AiTaskOut.self, #"{"id": "t2"}"#).postToChannel, "a server before M250")
        XCTAssertEqual(R.databaseText(only), "データベースにだけ：関連研究 · 前回 4 件を追加")
        XCTAssertTrue(R.lastText(only)?.hasSuffix(" · データベースに足しました") == true)
        var posting = only
        posting.postToChannel = true
        XCTAssertTrue(R.lastText(posting)?.hasSuffix(" · 投稿しました") == true)

        let language = UILanguage.shared
        let before = language.choice
        defer { language.set(before) }
        language.set(.en)
        XCTAssertEqual(R.databaseText(only), "Only to the database: 関連研究 · Last time 4 added")
        XCTAssertTrue(R.lastText(only)?.hasSuffix(" · Added to the database") == true)
        language.set(.zhHans)
        XCTAssertEqual(R.databaseText(only), "只添加到数据库：関連研究 · 上次添加了 4 篇")
        XCTAssertTrue(R.lastText(only)?.hasSuffix(" · 已添加到数据库") == true)
    }

    // MARK: which actions a row offers

    func testActionsFollowCanManagePausedAndRunning() {
        XCTAssertEqual(R.actions(task(canManage: false)), [], "only reading it")
        XCTAssertEqual(R.actions(task(enabled: false, openRunId: "r1", canManage: false)), [])
        XCTAssertEqual(R.actions(task()), [.preview, .pause, .delete])
        XCTAssertEqual(R.actions(task(enabled: false)), [.preview, .resume, .delete])
        // A run under way: no second try (the server would answer ai_task_busy); pausing and deleting stay.
        XCTAssertEqual(R.actions(task(openRunId: "r1")), [.pause, .delete])
        XCTAssertEqual(R.actions(task(enabled: false, openRunId: "r1")), [.resume, .delete])
        // The administrator's switch off: a member may only pause and delete (§15.14).
        XCTAssertEqual(R.actions(task(), membersOff: true), [.pause, .delete])
        XCTAssertEqual(R.actions(task(enabled: false), membersOff: true), [.delete])
        XCTAssertTrue(R.membersOff(available: true, memberTasks: false, isAdmin: false))
        XCTAssertFalse(R.membersOff(available: true, memberTasks: false, isAdmin: true))
        XCTAssertFalse(R.membersOff(available: false, memberTasks: false, isAdmin: false))
        XCTAssertFalse(R.membersOff(available: true, memberTasks: true, isAdmin: false))
        // An administrator's task the reader manages (an administrator) offers the same.
        XCTAssertEqual(R.actions(task(ownerId: nil)), [.preview, .pause, .delete])
    }

    // MARK: following 今すぐ試す

    func testAPreviewIsFollowedUntilItsPost() async {
        let api = FakeAiTaskApi()
        api.runAnswers = [.success(AiTaskRunOut(id: "run1", status: "running")),
                          .success(AiTaskRunOut(id: "run1", status: "preview", body: "**新着**", candidateCount: 12, pickedCount: 3, costUsd: 0.05))]
        let preview = AiTaskPreview(task: task(), run: AiTaskRunOut(id: "run1", status: "pending"))
        XCTAssertEqual(preview.phase, .working(running: false))
        await preview.follow(api: api, every: .zero)
        XCTAssertEqual(api.runReads, 2)
        guard case .ready(let run) = preview.phase else { return XCTFail("\(preview.phase)") }
        XCTAssertEqual(run.body, "**新着**")
        XCTAssertEqual(run.pickedCount, 3)
    }

    func testAPreviewWithNothingNewIsReadyWithoutABody() async {
        let api = FakeAiTaskApi()
        api.runAnswers = [.success(AiTaskRunOut(id: "run1", status: "preview", body: nil, candidateCount: 8, pickedCount: 0))]
        let preview = AiTaskPreview(task: task(), run: AiTaskRunOut(id: "run1", status: "pending"))
        await preview.follow(api: api, every: .zero)
        XCTAssertEqual(preview.phase, .ready(AiTaskRunOut(id: "run1", status: "preview", body: nil, candidateCount: 8, pickedCount: 0)))
    }

    func testAFailedRunSaysWhy() async {
        let api = FakeAiTaskApi()
        api.runAnswers = [.success(AiTaskRunOut(id: "run1", status: "failed", error: "今月の AI の予算を超えます"))]
        let preview = AiTaskPreview(task: task(), run: AiTaskRunOut(id: "run1", status: "running"))
        XCTAssertEqual(preview.phase, .working(running: true))
        await preview.follow(api: api, every: .zero)
        XCTAssertEqual(preview.phase, .failed("失敗しました：今月の AI の予算を超えます"))
        XCTAssertEqual(AiTaskPreview(task: task(), run: AiTaskRunOut(id: "r", status: "failed")).phase, .failed("試せませんでした"))
    }

    /// A network failure or a server error is read again; a refusal (the run gone, no longer mine to see) ends it.
    func testFailedReadsRetryUnlessRefused() async {
        let api = FakeAiTaskApi()
        api.runAnswers = [.failure(ApiError.network(URLError(.notConnectedToInternet))),
                          .failure(ApiError.api(status: 503, code: "http_503", message: "")),
                          .success(AiTaskRunOut(id: "run1", status: "preview", body: "本文"))]
        let preview = AiTaskPreview(task: task(), run: AiTaskRunOut(id: "run1", status: "pending"))
        await preview.follow(api: api, every: .zero)
        XCTAssertEqual(api.runReads, 3)
        XCTAssertEqual(preview.run.status, "preview")

        let gone = FakeAiTaskApi()
        gone.runAnswers = [.failure(ApiError.api(status: 404, code: "ai_task_run_not_found", message: ""))]
        let lost = AiTaskPreview(task: task(), run: AiTaskRunOut(id: "run1", status: "pending"))
        await lost.follow(api: gone, every: .zero)
        XCTAssertEqual(gone.runReads, 1)
        XCTAssertEqual(lost.phase, .failed("定期の仕事の実行が見つかりません"))
    }

    /// Closing the sheet cancels the following: it stops at once, the run as last read.
    func testClosingStopsFollowing() async {
        let api = FakeAiTaskApi()
        api.runAnswers = [.success(AiTaskRunOut(id: "run1", status: "running"))]
        let preview = AiTaskPreview(task: task(), run: AiTaskRunOut(id: "run1", status: "pending"))
        let following = Task { await preview.follow(api: api, every: .seconds(60)) }
        following.cancel()
        await following.value
        XCTAssertEqual(api.runReads, 0)
        XCTAssertEqual(preview.phase, .working(running: false))
    }

    // MARK: the list and its actions

    func testTheListIsReadAndAnOlderServerShowsNothing() async {
        let api = FakeAiTaskApi(tasks: [task("t1"), task("t2", ownerId: nil, canManage: false)])
        let model = ChannelAiTasks()
        await model.open(channelId: channelId, api: api)
        XCTAssertEqual(model.tasks.map(\.id), ["t1", "t2"])
        XCTAssertEqual(api.listReads, [channelId])

        // A failed read keeps what was shown; a 404 (before M241) shows nothing.
        api.listError = ApiError.network(URLError(.timedOut))
        await model.load()
        XCTAssertEqual(model.tasks.count, 2)
        api.listError = ApiError.api(status: 404, code: "http_404", message: "")
        await model.load()
        XCTAssertEqual(model.tasks, [])

        // Another channel's details start empty.
        api.listError = nil
        await model.open(channelId: "other", api: api)
        XCTAssertEqual(model.tasks, [])
    }

    func testPauseResumeAndDelete() async {
        let api = FakeAiTaskApi(tasks: [task("t1"), task("t2")])
        let model = ChannelAiTasks()
        await model.open(channelId: channelId, api: api)

        await model.setEnabled(model.tasks[0], false)
        XCTAssertEqual(api.patches.map(\.id), ["t1"])
        XCTAssertEqual(api.patches.map(\.enabled), [false])
        XCTAssertEqual(model.tasks[0].enabled, false)
        XCTAssertEqual(model.result, ChannelAiTasks.Outcome(ok: true, text: "止めました"))
        XCTAssertNil(model.busy)

        await model.setEnabled(model.tasks[0], true)
        XCTAssertEqual(model.result, ChannelAiTasks.Outcome(ok: true, text: "再開しました"))

        await model.delete(model.tasks[1])
        XCTAssertEqual(api.deletes, ["t2"])
        XCTAssertEqual(model.tasks.map(\.id), ["t1"])
        XCTAssertEqual(model.result, ChannelAiTasks.Outcome(ok: true, text: "削除しました"))
    }

    /// A refusal is said under the list in the shared words; one that means the AI status changed reads it again.
    func testRefusalsAreSaidAndRefreshTheStatus() async {
        let api = FakeAiTaskApi(tasks: [task("t1", enabled: false)])
        var statusReads = 0
        let model = ChannelAiTasks()
        await model.open(channelId: channelId, api: api) { statusReads += 1 }

        api.actionError = ApiError.api(status: 403, code: "ai_member_tasks_disabled", message: "")
        await model.setEnabled(model.tasks[0], true)
        XCTAssertEqual(model.result, ChannelAiTasks.Outcome(ok: false, text: "このサーバでは、管理者がメンバーの AI の定期の仕事・AI の仕事を止めています"))
        XCTAssertEqual(statusReads, 1)
        XCTAssertFalse(model.tasks[0].enabled)

        api.actionError = ApiError.api(status: 403, code: "ai_task_manage_restricted", message: "")
        await model.delete(model.tasks[0])
        XCTAssertEqual(model.result, ChannelAiTasks.Outcome(ok: false, text: "この定期の仕事を変えられるのは、作った人、チャンネルのオーナー、管理者だけです"))
        XCTAssertEqual(statusReads, 1)
        XCTAssertEqual(model.tasks.count, 1)
    }

    func testStartingAPreview() async throws {
        let api = FakeAiTaskApi(tasks: [task("t1")])
        let model = ChannelAiTasks()
        await model.open(channelId: channelId, api: api)

        let started = await model.startPreview(model.tasks[0])
        let preview = try XCTUnwrap(started)
        XCTAssertEqual(api.previews, ["t1"])
        XCTAssertEqual(preview.id, "run1")
        XCTAssertEqual(preview.task.id, "t1")
        XCTAssertNil(model.result)
        // The list read again: the row now says 実行しています… and offers no second try.
        XCTAssertEqual(model.tasks[0].openRunId, "run1")
        XCTAssertTrue(model.isRunning)
        XCTAssertEqual(R.actions(model.tasks[0]), [.pause, .delete])

        for (code, status, text) in [("ai_task_busy", 409, "この定期の仕事は実行中です。終わってからお試しください"),
                                     ("ai_task_run_limit", 429, "今すぐ投稿・今すぐ試すは 1 日 10 回までです。しばらくしてからお試しください")] {
            api.previewResult = .failure(ApiError.api(status: status, code: code, message: ""))
            let refused = await model.startPreview(model.tasks[0])
            XCTAssertNil(refused)
            XCTAssertEqual(model.result, ChannelAiTasks.Outcome(ok: false, text: text))
        }
    }

    /// While a run is under way the list is read again; once nothing runs, the reads stop.
    func testRunsUnderWayAreReadAgain() async {
        let api = FakeAiTaskApi(tasks: [task("t1", openRunId: "r1")])
        let model = ChannelAiTasks()
        await model.open(channelId: channelId, api: api)
        XCTAssertEqual(model.reads, 1)
        api.tasks[0].openRunId = nil
        api.tasks[0].lastStatus = "posted"
        await model.followRuns(every: .zero)
        XCTAssertEqual(model.reads, 2)
        XCTAssertFalse(model.isRunning)
        await model.followRuns(every: .zero)
        XCTAssertEqual(model.reads, 2, "nothing runs: no read")
    }

    // MARK: the section, light and dark (TEST_RUNNER_SNAPSHOT_DIR=<dir> writes the images)

    private func world() -> AppController {
        let controller = AppController()
        let store = controller.store
        store.setMe(UserMe(id: "me", username: "kano", displayName: "加納", role: "member", deactivatedAt: nil, createdAt: "", updatedAt: "",
                           email: nil, mustChangePassword: false))
        for (id, name) in [("me", "加納"), ("u-ebi", "海老原")] {
            store.upsertUser(UserPublic(id: id, username: id, displayName: name, role: "member", deactivatedAt: nil, createdAt: "", updatedAt: ""))
        }
        return controller
    }

    private func render<V: View>(_ view: V, style: UIUserInterfaceStyle, name: String) throws {
        let size = CGSize(width: 393, height: 852)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(origin: .zero, size: size))
        window.frame = CGRect(origin: .zero, size: size)
        window.overrideUserInterfaceStyle = style
        let host = UIHostingController(rootView: view)
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.frame = window.bounds
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.8))
        let image = UIGraphicsImageRenderer(bounds: window.bounds).image { context in
            if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) { window.layer.render(in: context.cgContext) }
        }
        window.isHidden = true
        if let dir = ProcessInfo.processInfo.environment["SNAPSHOT_DIR"], let data = image.pngData() {
            let url = URL(fileURLWithPath: dir).appendingPathComponent(name)
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try data.write(to: url)
            print("snapshot written: \(url.path)")
        }
    }

    func testSectionAndPreviewSheet() async throws {
        let controller = world()
        let api = FakeAiTaskApi(tasks: [
            task("t1", lastStatus: "posted"),
            task("t2", enabled: false, ownerId: nil, canManage: false, schedule: RecurringSchedule(kind: "daily", time: "08:30"), lastStatus: "failed",
                 lastError: "AI の事業者が混雑しています"),
            task("t3", openRunId: "r1", ownerId: "me"),
        ])
        let model = ChannelAiTasks()
        await model.open(channelId: channelId, api: api)
        for style in [UIUserInterfaceStyle.light, .dark] {
            let suffix = style == .dark ? "dark" : "light"
            let view = NavigationStack {
                Form { AiTasksSection(controller: controller, model: model, memberTasks: true) }
                    .navigationTitle("#論文").navigationBarTitleDisplayMode(.inline)
            }
            try render(view, style: style, name: "ai-tasks-section-\(suffix).png")

            let ready = AiTaskPreview(task: task(), run: AiTaskRunOut(id: "r2", status: "preview",
                                                                      body: "**今週の論文**\n\n1. **Diffusion Models for Microscopy** — Nature Methods\n   要約：顕微鏡画像のノイズ除去。\n   研究室との関係：細胞画像の前処理に使える。",
                                                                      candidateCount: 42, pickedCount: 1, costUsd: 0.08))
            try render(AiTaskPreviewSheet(controller: controller, preview: ready, api: nil), style: style, name: "ai-tasks-preview-\(suffix).png")
        }
        // Nobody manages anything and members cannot make tasks: rows only, no note.
        let readOnly = FakeAiTaskApi(tasks: [task("t1", canManage: false)])
        let quiet = ChannelAiTasks()
        await quiet.open(channelId: channelId, api: readOnly)
        try render(NavigationStack { Form { AiTasksSection(controller: controller, model: quiet, memberTasks: false) } }, style: .light,
                   name: "ai-tasks-section-readonly-light.png")
    }
}
