import Foundation

// M241 (docs/AI.md §15.14): the AI bots' scheduled tasks (定期のしごと, for now the paper digest) as a channel's details
// list them on the phones — read, 止める / 再開, 削除 and 今すぐ試す; adding and editing are the desktop's and the web's.
// Decoded leniently like the other AI types: only the id is required, so a field a later server adds or an older one
// leaves out does not drop the row.

/// One task posting to the channel (`AiTaskOut`), the fields the phone shows.
struct AiTaskOut: Identifiable, Equatable, Hashable {
    let id: String
    var agentId: String
    var name: String
    var channelId: String
    /// {"kind": "daily", "time"} or {"kind": "weekly", "weekdays", "time"}: the recurring posts' flat shape reads both.
    var schedule: RecurringSchedule
    var tz: String
    var enabled: Bool
    /// When it runs next ("" when not known).
    var nextRunAt: String
    var lastRunAt: String?
    /// "posted" | "empty" | "failed"; nil before its first run.
    var lastStatus: String?
    var lastError: String?
    /// A run under way (scheduled, 今すぐ投稿 or 今すぐ試す).
    var openRunId: String?
    /// Who made it in a channel's settings; nil: an administrator's task (made in the admin screen).
    var ownerId: String?
    /// The reader may pause, resume, delete and try it (its maker, the channel's owners, administrators). False when the
    /// server leaves it out: only the admin API, which says true anyway, could.
    var canManage: Bool
    /// M248: the Docs database its posted papers also go to (nil: none, or a server before M248).
    var databaseId: String?
    /// That database's title when the reader may read it; nil when they may not.
    var databaseTitle: String?
    /// How the last run's papers went into the database: "pending" | "done" | "failed" (a later server's word is kept
    /// as it is); nil when nothing was to go there.
    var lastDatabaseState: String?
    var lastDatabaseAdded: Int?
    /// Papers already in the database (merged into their rows rather than added).
    var lastDatabaseMerged: Int?
    var lastDatabaseError: String?
    /// M250: false for a task that only adds its papers to its database, posting nothing in the channel (true from a
    /// server before M250: every task posted).
    var postToChannel: Bool

    init(id: String, agentId: String = "", name: String, channelId: String = "", schedule: RecurringSchedule, tz: String = "",
         enabled: Bool = true, nextRunAt: String = "", lastRunAt: String? = nil, lastStatus: String? = nil, lastError: String? = nil,
         openRunId: String? = nil, ownerId: String? = nil, canManage: Bool = false, databaseId: String? = nil,
         databaseTitle: String? = nil, lastDatabaseState: String? = nil, lastDatabaseAdded: Int? = nil,
         lastDatabaseMerged: Int? = nil, lastDatabaseError: String? = nil, postToChannel: Bool = true) {
        self.id = id
        self.agentId = agentId
        self.name = name
        self.channelId = channelId
        self.schedule = schedule
        self.tz = tz
        self.enabled = enabled
        self.nextRunAt = nextRunAt
        self.lastRunAt = lastRunAt
        self.lastStatus = lastStatus
        self.lastError = lastError
        self.openRunId = openRunId
        self.ownerId = ownerId
        self.canManage = canManage
        self.databaseId = databaseId
        self.databaseTitle = databaseTitle
        self.lastDatabaseState = lastDatabaseState
        self.lastDatabaseAdded = lastDatabaseAdded
        self.lastDatabaseMerged = lastDatabaseMerged
        self.lastDatabaseError = lastDatabaseError
        self.postToChannel = postToChannel
    }
}

extension AiTaskOut: Decodable {
    private enum CodingKeys: String, CodingKey {
        case id, agentId, name, channelId, schedule, tz, enabled, nextRunAt, lastRunAt, lastStatus, lastError, openRunId, ownerId, canManage
        case databaseId, databaseTitle, lastDatabaseState, lastDatabaseAdded, lastDatabaseMerged, lastDatabaseError
        case postToChannel
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        agentId = (try? c.decodeIfPresent(String.self, forKey: .agentId)) ?? ""
        name = (try? c.decodeIfPresent(String.self, forKey: .name)) ?? ""
        channelId = (try? c.decodeIfPresent(String.self, forKey: .channelId)) ?? ""
        schedule = (try? c.decodeIfPresent(RecurringSchedule.self, forKey: .schedule)) ?? RecurringSchedule(kind: "daily", time: "")
        tz = (try? c.decodeIfPresent(String.self, forKey: .tz)) ?? ""
        enabled = (try? c.decodeIfPresent(Bool.self, forKey: .enabled)) ?? true
        nextRunAt = (try? c.decodeIfPresent(String.self, forKey: .nextRunAt)) ?? ""
        lastRunAt = try? c.decodeIfPresent(String.self, forKey: .lastRunAt)
        lastStatus = try? c.decodeIfPresent(String.self, forKey: .lastStatus)
        lastError = try? c.decodeIfPresent(String.self, forKey: .lastError)
        openRunId = try? c.decodeIfPresent(String.self, forKey: .openRunId)
        ownerId = try? c.decodeIfPresent(String.self, forKey: .ownerId)
        canManage = (try? c.decodeIfPresent(Bool.self, forKey: .canManage)) ?? false
        databaseId = try? c.decodeIfPresent(String.self, forKey: .databaseId)
        databaseTitle = try? c.decodeIfPresent(String.self, forKey: .databaseTitle)
        lastDatabaseState = try? c.decodeIfPresent(String.self, forKey: .lastDatabaseState)
        lastDatabaseAdded = try? c.decodeIfPresent(Int.self, forKey: .lastDatabaseAdded)
        lastDatabaseMerged = try? c.decodeIfPresent(Int.self, forKey: .lastDatabaseMerged)
        lastDatabaseError = try? c.decodeIfPresent(String.self, forKey: .lastDatabaseError)
        postToChannel = (try? c.decodeIfPresent(Bool.self, forKey: .postToChannel)) ?? true
    }
}

/// One run of a task (`AiTaskRunOut`): here the 今すぐ試す the phone follows (GET /ai-task-runs/{id}; runs send no events).
struct AiTaskRunOut: Identifiable, Equatable {
    let id: String
    var taskId: String
    /// "schedule" | "manual" | "preview".
    var trigger: String
    /// "pending" | "running" | "posted" | "empty" | "preview" | "failed".
    var status: String
    /// A preview's would-be post (Markdown, as a message body); nil when it found nothing to share, and a day later.
    var body: String?
    var error: String?
    var candidateCount: Int
    var pickedCount: Int
    /// What its model call cost; nil when the AI was not called.
    var costUsd: Double?
    /// M248: its papers going into the task's database ("pending" | "done" | "failed"; nil: nothing to add there).
    var databaseState: String?
    var databaseAdded: Int?
    var databaseMerged: Int?
    var databaseError: String?

    init(id: String, taskId: String = "", trigger: String = "preview", status: String, body: String? = nil, error: String? = nil,
         candidateCount: Int = 0, pickedCount: Int = 0, costUsd: Double? = nil, databaseState: String? = nil,
         databaseAdded: Int? = nil, databaseMerged: Int? = nil, databaseError: String? = nil) {
        self.id = id
        self.taskId = taskId
        self.trigger = trigger
        self.status = status
        self.body = body
        self.error = error
        self.candidateCount = candidateCount
        self.pickedCount = pickedCount
        self.costUsd = costUsd
        self.databaseState = databaseState
        self.databaseAdded = databaseAdded
        self.databaseMerged = databaseMerged
        self.databaseError = databaseError
    }

    /// Ended (any state past pending / running, a later server's too: following it would never stop otherwise).
    var isFinished: Bool { status != "pending" && status != "running" }
}

extension AiTaskRunOut: Decodable {
    private enum CodingKeys: String, CodingKey {
        case id, taskId, trigger, status, body, error, candidateCount, pickedCount, costUsd
        case databaseState, databaseAdded, databaseMerged, databaseError
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        taskId = (try? c.decodeIfPresent(String.self, forKey: .taskId)) ?? ""
        trigger = (try? c.decodeIfPresent(String.self, forKey: .trigger)) ?? ""
        status = (try? c.decodeIfPresent(String.self, forKey: .status)) ?? "pending"
        body = try? c.decodeIfPresent(String.self, forKey: .body)
        error = try? c.decodeIfPresent(String.self, forKey: .error)
        candidateCount = (try? c.decodeIfPresent(Int.self, forKey: .candidateCount)) ?? 0
        pickedCount = (try? c.decodeIfPresent(Int.self, forKey: .pickedCount)) ?? 0
        costUsd = try? c.decodeIfPresent(Double.self, forKey: .costUsd)
        databaseState = try? c.decodeIfPresent(String.self, forKey: .databaseState)
        databaseAdded = try? c.decodeIfPresent(Int.self, forKey: .databaseAdded)
        databaseMerged = try? c.decodeIfPresent(Int.self, forKey: .databaseMerged)
        databaseError = try? c.decodeIfPresent(String.self, forKey: .databaseError)
    }
}

/// The calls the channel details' 「AI の定期のしごと」 make (ApiClient and the test fakes).
@MainActor
protocol AiTaskApi: AnyObject {
    /// GET /channels/{id}/ai-tasks: every task posting there, oldest first (404 on a server before M241).
    func channelAiTasks(channelId: String) async throws -> [AiTaskOut]
    /// PATCH /ai-tasks/{id} {"enabled"}: 止める / 再開.
    func setAiTaskEnabled(id: String, enabled: Bool) async throws -> AiTaskOut
    /// DELETE /ai-tasks/{id} (204).
    func deleteAiTask(id: String) async throws
    /// POST /ai-tasks/{id}/preview: 202 with the run pending.
    func previewAiTask(id: String) async throws -> AiTaskRunOut
    /// GET /ai-task-runs/{id}.
    func aiTaskRun(id: String) async throws -> AiTaskRunOut
}
