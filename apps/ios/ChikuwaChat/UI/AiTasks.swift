import Foundation
import Observation

/// M241 (docs/AI.md §15.14): the words and small rules of the channel details' 「AI の定期のしごと」 (tested on their own).
/// Worded as the desktop's aiTaskRules.ts; dates and times are read in `CalendarDates.zone` (tests pin Asia/Tokyo).
enum AiTaskRules {
    /// What a row offers to someone who manages the task.
    enum Action: Hashable {
        case preview, pause, resume, delete
    }

    /// The lines of one row.
    struct Lines: Equatable {
        /// 「毎週 月・木 9:00 · 次は 12/14 (月) 9:00」
        let schedule: String
        /// 「作った人：加納」
        let maker: String
        /// The last run's result; nil before the first.
        let last: String?
        let lastFailed: Bool
        /// M248: 「データベース：論文リスト · 前回 3 件を追加」; nil when the task adds to no database.
        var database: String? = nil
        /// The last run's papers could not go into the database (the line in the error colour).
        var databaseFailed = false
    }

    /// Nothing for those who only read it; else 今すぐ試す while no run is under way (the server would answer
    /// ai_task_busy), 止める or 再開, and 削除. The server decides `can_manage` (its maker, the channel's owners,
    /// administrators) and checks again on each call. With the administrator's switch off (`membersOff`) a member
    /// may only pause and delete (§15.14), as on the desktop and Android.
    static func actions(_ task: AiTaskOut, membersOff: Bool = false) -> [Action] {
        guard task.canManage else { return [] }
        var out: [Action] = []
        if !membersOff && task.openRunId == nil { out.append(.preview) }
        if task.enabled { out.append(.pause) } else if !membersOff { out.append(.resume) }
        out.append(.delete)
        return out
    }

    /// The administrator's switch is off while AI works, and I am not an administrator (`member_tasks` false alone can
    /// also mean AI is off; then the server's answer says why).
    static func membersOff(available: Bool, memberTasks: Bool, isAdmin: Bool) -> Bool {
        !isAdmin && available && !memberTasks
    }

    /// 「毎週 月・木 9:00」 / 「毎日 9:00」: the recurring posts' wording, a daily task read as every weekday (as the desktop
    /// does); the task's zone named when it is not this device's.
    static func scheduleText(_ task: AiTaskOut, localTz: String = CalendarDates.zoneId) -> String {
        var schedule = task.schedule
        if schedule.kind == "daily" { schedule = .weekly(Array(0...6), time: schedule.time) }
        return RecurringRules.scheduleSummary(schedule, tz: task.tz, localTz: localTz)
    }

    /// 「次は 12/14 (月) 9:00」 while it runs on its schedule; nil when paused (resuming starts from then) or not known.
    static func nextText(_ task: AiTaskOut) -> String? {
        guard task.enabled, !task.nextRunAt.isEmpty else { return nil }
        return tr("次は \(RecurringRules.shortDateTime(task.nextRunAt))")
    }

    /// 「作った人：加納」; an administrator's task (no owner, made in the admin screen) says 管理者.
    static func makerText(_ task: AiTaskOut, userName: (String) -> String?) -> String {
        guard let owner = task.ownerId, !owner.isEmpty else { return tr("作った人：管理者") }
        return tr("作った人：\(userName(owner) ?? "?")")
    }

    /// The last run in one line: 「前回：12/7 (月) 9:00 · 投稿しました」 (M250: 「… · データベースに足しました」 for a task that
    /// only adds to its database), 「… · 新しい論文なし」, 「… · 失敗：<why>」. nil before the first run.
    static func lastText(_ task: AiTaskOut) -> String? {
        guard let at = task.lastRunAt, !at.isEmpty, let status = task.lastStatus else { return nil }
        let when = RecurringRules.shortDateTime(at)
        switch status {
        case "posted":
            return task.postToChannel ? tr("前回：\(when) · 投稿しました") : tr("前回：\(when) · データベースに足しました")
        case "empty": return tr("前回：\(when) · 新しい論文なし")
        case "failed":
            guard let error = task.lastError?.trimmingCharacters(in: .whitespacesAndNewlines), !error.isEmpty else { return tr("前回：\(when) · 失敗") }
            return tr("前回：\(when) · 失敗：\(error)")
        default: return tr("前回：\(when)")
        }
    }

    /// M248: the database the task's posted papers also go to, and how the last run's went there, in one line:
    /// 「データベース：論文リスト · 前回 3 件を追加（1 件は既にあり）」, 「… · データベースに追加中」,
    /// 「… · データベースに足せませんでした：<why>」. A database the reader may not read is named as such (the server
    /// sends no title then). nil when the task adds to none (or the server is before M248). M250: 「データベースにだけ：…」
    /// for a task that posts nothing. Choosing the database stays on the desktop and the web.
    static func databaseText(_ task: AiTaskOut) -> String? {
        guard let id = task.databaseId, !id.isEmpty else { return nil }
        let title: String
        if let named = task.databaseTitle {
            title = named.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? tr("無題") : named
        } else {
            title = tr("（読めないデータベース）")
        }
        let text = task.postToChannel ? tr("データベース：\(title)") : tr("データベースにだけ：\(title)")
        guard let result = databaseResultText(task) else { return text }
        return text + " · " + result
    }

    /// The last run's papers in the database: nil when nothing was to go there (or a later server's state).
    static func databaseResultText(_ task: AiTaskOut) -> String? {
        let error = task.lastDatabaseError?.trimmingCharacters(in: .whitespacesAndNewlines)
        let reason = error?.isEmpty == false ? error : nil
        switch task.lastDatabaseState {
        case "done":
            let added = task.lastDatabaseAdded ?? 0
            let merged = task.lastDatabaseMerged ?? 0
            let text = merged > 0 ? tr("前回 \(added) 件を追加（\(merged) 件は既にあり）") : tr("前回 \(added) 件を追加")
            return reason.map { text + " · " + $0 } ?? text
        case "pending": return tr("データベースに追加中")
        case "failed": return reason.map { tr("データベースに足せませんでした：\($0)") } ?? tr("データベースに足せませんでした")
        default: return nil
        }
    }

    static func lines(_ task: AiTaskOut, userName: (String) -> String?, localTz: String = CalendarDates.zoneId) -> Lines {
        let schedule = scheduleText(task, localTz: localTz) + (nextText(task).map { " · " + $0 } ?? "")
        let database = databaseText(task)
        return Lines(schedule: schedule, maker: makerText(task, userName: userName), last: lastText(task),
                     lastFailed: task.lastStatus == "failed", database: database,
                     databaseFailed: database != nil && task.lastDatabaseState == "failed")
    }

    /// 「候補 12 件から 5 件」
    static func countsText(_ run: AiTaskRunOut) -> String { tr("候補 \(run.candidateCount) 件から \(run.pickedCount) 件") }

    /// A try costs a model call, counted in the month's budget (docs/AI.md §15.7); none when the AI was not called.
    static func costText(_ run: AiTaskRunOut) -> String {
        guard let cost = run.costUsd else { return tr("AI は呼んでいません（費用なし）") }
        return tr("この試しの費用：\(usd(cost))（今月の予算に数えます）")
    }

    /// "$0.08"; a cost under a cent keeps four places ("$0.0031"), as the desktop's formatUsd.
    static func usd(_ value: Double) -> String {
        value > 0 && value < 0.01 ? String(format: "$%.4f", value) : String(format: "$%.2f", value)
    }

    /// A run that failed on the server: its reason when it gave one.
    static func failureText(_ reason: String?) -> String {
        guard let reason = reason?.trimmingCharacters(in: .whitespacesAndNewlines), !reason.isEmpty else { return tr("試せませんでした") }
        return tr("失敗しました：\(reason)")
    }

    /// A refusal that means the AI status changed (no AI any more, or the administrator turned members' tasks off):
    /// read it again so the note under the list follows.
    static func refreshesStatus(_ error: Error) -> Bool {
        guard case ApiError.api(_, let code, _) = error else { return false }
        return code == "ai_member_tasks_disabled" || code == "ai_unavailable"
    }
}

/// 今すぐ試す (docs/AI.md §15.14): the run POST /ai-tasks/{id}/preview started, read every 2 s (runs send no events) until
/// it ends — `preview` with the would-be post, or `failed` — or its sheet closes (the following task is cancelled; the run
/// itself goes on and the row shows it).
@MainActor
@Observable
final class AiTaskPreview: Identifiable {
    enum Phase: Equatable {
        case working(running: Bool)
        /// Ended with the would-be post (`body`, nil: nothing new to share) and its counts.
        case ready(AiTaskRunOut)
        /// In words, ready to show.
        case failed(String)
    }

    /// The run's.
    let id: String
    let task: AiTaskOut
    private(set) var run: AiTaskRunOut
    /// A read refused for good (the run, or the right to see it, gone), in words.
    private(set) var failure: String?

    init(task: AiTaskOut, run: AiTaskRunOut) {
        id = run.id
        self.task = task
        self.run = run
    }

    var phase: Phase {
        if let failure { return .failed(failure) }
        guard run.isFinished else { return .working(running: run.status == "running") }
        if run.status == "failed" { return .failed(AiTaskRules.failureText(run.error)) }
        return .ready(run)
    }

    /// Reads the run every `interval` until it has ended. A network failure or a server error is tried again on the next
    /// turn (the server closes a run whose worker died, docs/AI.md §15.3, so this ends); a refusal (4xx) ends it with
    /// its words.
    func follow(api: AiTaskApi, every interval: Duration = .seconds(2)) async {
        while !run.isFinished && failure == nil {
            do { try await Task.sleep(for: interval) } catch { return } // the sheet closed
            do {
                let next = try await api.aiTaskRun(id: run.id)
                if next.id == run.id { run = next }
            } catch let error as ApiError where error.isRefused {
                failure = ErrorMessages.text(for: error)
            } catch {
                if Task.isCancelled { return }
                print("could not read the task run: \(error)")
            }
        }
    }
}

/// M241: the AI tasks posting to the channel whose details are open. Read when the details open, after each change, and
/// again a few seconds later while a run is under way (task changes and runs send no events, docs/AI.md §15.3). The
/// section shows only while the list has a task: none here, a server before M241 (404) or a list never read hide it.
@MainActor
@Observable
final class ChannelAiTasks {
    struct Outcome: Equatable {
        let ok: Bool
        let text: String
    }

    private(set) var tasks: [AiTaskOut] = []
    /// The task an action is under way for (its row shows a spinner; one at a time).
    private(set) var busy: String?
    /// The last action's outcome, under the list.
    private(set) var result: Outcome?
    /// Bumped by every read, so the details can read again while a run is under way (`followRuns`).
    private(set) var reads = 0
    @ObservationIgnored private(set) var api: AiTaskApi?
    @ObservationIgnored private var channelId: String?
    /// Reads the AI status again after a refusal that means it changed (AiTaskRules.refreshesStatus).
    @ObservationIgnored private var refreshStatus: (() async -> Void)?

    var isRunning: Bool { tasks.contains { $0.openRunId != nil } }

    /// The details opened on `channelId`: its list, read now.
    func open(channelId: String, api: AiTaskApi?, refreshStatus: (() async -> Void)? = nil) async {
        if self.channelId != channelId {
            tasks = []
            result = nil
        }
        self.channelId = channelId
        self.api = api
        self.refreshStatus = refreshStatus
        await load()
    }

    func load() async {
        guard let api, let channelId else { return }
        do {
            let list = try await api.channelAiTasks(channelId: channelId)
            guard self.channelId == channelId else { return } // another channel's details meanwhile
            tasks = list
        } catch ApiError.api(404, _, _) {
            guard self.channelId == channelId else { return }
            tasks = [] // a server before M241, or a channel I can no longer read
        } catch {
            print("could not read the AI tasks: \(error)") // kept as it was; the next read tries again
        }
        reads += 1
    }

    /// While a run is under way: the list again in a little while (its row then says how it ended). The caller's task
    /// restarts on every read, so this repeats until nothing runs.
    func followRuns(every interval: Duration = .seconds(5)) async {
        guard isRunning else { return }
        do { try await Task.sleep(for: interval) } catch { return }
        await load()
    }

    /// 止める / 再開.
    func setEnabled(_ task: AiTaskOut, _ enabled: Bool) async {
        await act(task, done: enabled ? tr("再開しました") : tr("止めました")) { api in
            let updated = try await api.setAiTaskEnabled(id: task.id, enabled: enabled)
            self.tasks = self.tasks.map { $0.id == updated.id ? updated : $0 }
        }
    }

    /// 削除 (asked first by the section). What it posted stays.
    func delete(_ task: AiTaskOut) async {
        await act(task, done: tr("削除しました")) { api in
            try await api.deleteAiTask(id: task.id)
            self.tasks.removeAll { $0.id == task.id }
        }
    }

    /// 今すぐ試す: the run to follow in the sheet, or nil (the refusal is said under the list: ai_task_busy,
    /// ai_task_run_limit, ai_member_tasks_disabled …).
    func startPreview(_ task: AiTaskOut) async -> AiTaskPreview? {
        var started: AiTaskPreview?
        await act(task, done: nil) { api in
            started = AiTaskPreview(task: task, run: try await api.previewAiTask(id: task.id))
        }
        return started
    }

    private func act(_ task: AiTaskOut, done: String?, _ call: (AiTaskApi) async throws -> Void) async {
        guard let api, busy == nil else { return }
        busy = task.id
        result = nil
        do {
            try await call(api)
            result = done.map { Outcome(ok: true, text: $0) }
        } catch {
            result = Outcome(ok: false, text: ErrorMessages.text(for: error))
            if AiTaskRules.refreshesStatus(error) { await refreshStatus?() }
        }
        busy = nil
        await load() // the server's view: the run now open, a task another device changed
    }
}
