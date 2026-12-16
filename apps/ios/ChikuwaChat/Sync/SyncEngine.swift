import Foundation
import Observation

/// The server API the engine needs (implemented by ApiClient and by the test fake).
@MainActor
protocol SyncApi: AnyObject {
    func bootstrap() async throws -> BootstrapOut
    func history(channelId: String, beforeSeq: Int?, limit: Int) async throws -> HistoryOut
    func delta(channelId: String, sinceSeq: Int, limit: Int) async throws -> DeltaOut
    func postMessage(channelId: String, clientMsgId: String, body: String, parentId: String?, attachmentIds: [String], options: SendOptions) async throws -> (MessageOut, Bool)
    func publicChannels() async throws -> [ChannelOut]
    func markRead(channelId: String, lastReadSeq: Int) async throws -> ReadStateOut
    /// M12a: every channel read to its end; returns the new states.
    func readAll() async throws -> [ChannelReadStateOut]
    /// M12d: my pending scheduled messages.
    func listScheduled() async throws -> [ScheduledOut]
    /// M12e: my open reminders.
    func listReminders() async throws -> [ReminderOut]
    func setReadPosition(channelId: String, lastReadSeq: Int) async throws -> ReadStateOut
    func replies(messageId: String) async throws -> [MessageOut]
    /// THREADS.md §3.
    func threads(filter: String, cursor: String?, limit: Int) async throws -> ThreadListOut
    func threadState(messageId: String) async throws -> ThreadState
    func markThreadRead(messageId: String, lastReadSeq: Int) async throws -> ThreadState
    func setThreadFollow(messageId: String, following: Bool) async throws -> ThreadState
    /// THREADS.md §3.2: 「スレッド」's 「すべて既読にする」.
    func readAllThreads() async throws -> ThreadsReadAllOut
    /// M49: one of my conversations as its member sees it (GET /channels/{id}, with `last_message`).
    func channel(id: String) async throws -> ChannelOut
    /// M111: my private settings again (GET /users/me) after another of my devices changed them.
    func me() async throws -> UserMe
}

extension SyncApi {
    /// Fakes without it: nothing to read (the settings then come with the next bootstrap).
    func me() async throws -> UserMe { throw CancellationError() }
}

private func isNewer(_ a: String, than b: String) -> Bool {
    guard let dateA = parseIsoDate(a), let dateB = parseIsoDate(b) else { return a > b }
    return dateA > dateB
}

enum EngineStatus: String { case idle, connecting, online, offline, signedOut }

/// Extras for a send (they travel with the outbox so retries keep them).
struct SendOptions: Equatable {
    /// M15c: a thread reply also shown in the channel.
    var alsoInChannel = false
    /// M15e: top-level posts only.
    var priority: String? = nil
    var ackRequested = false
}

struct EngineOptions {
    var pageSize = 50
    var gapLimit = 5000
    var deltaLimit = 200
    var helloTimeout: TimeInterval = 10
    var reconnectMin: TimeInterval = 1
    var reconnectMax: TimeInterval = 30
    /// §5.3: ping interval; nil = what the server's hello says. The connection counts as dead once nothing has
    /// arrived for two intervals.
    var heartbeatInterval: TimeInterval? = nil
    /// §9: a send that failed for a temporary reason is retried after 2 s, 4 s … 30 s while connected.
    var outboxRetryMin: TimeInterval = 2
    var outboxRetryMax: TimeInterval = 30
    /// §10: read marks are debounced so scrolling does not spam the server.
    var readDebounce: TimeInterval = 1
    var threadPageSize = 50
    /// thread.updated bursts (one per reply) collapse into one list / badge refresh.
    var threadRefresh: TimeInterval = 0.3
    /// M39: the events that may move the activity badge collapse into one GET /activity/summary this long after.
    var activityRefresh: TimeInterval = 1
    /// §5.2: typing frames go out at most this often per conversation; indicators expire after typingTtl.
    var typingInterval: TimeInterval = 3
    var typingTtl: TimeInterval = 5
    /// M15d: a draft is saved on the server this long after typing pauses.
    var draftSave: TimeInterval = 1
    /// M45: the canvas save loop's pauses (CANVAS.md §4.4) and its clock (nil: the real one).
    var canvasSave = CanvasSaverOptions()
    var canvasClock: CanvasClock? = nil
    /// M122: wiki.changed events within this pause fold into one GET /wiki/changes (docs/WIKI.md §10).
    var wikiFeed: TimeInterval = 0.3
    var sleep: (TimeInterval) async -> Void = { seconds in try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000)) }
    var random: () -> Double = { Double.random(in: 0..<1) }
    var newId: () -> String = { UUID().uuidString.lowercased() }
    var now: () -> String = { ISO8601DateFormatter().string(from: Date()) }
}

/// The client side of SYNC_PROTOCOL.md (§5 heartbeat / reconnect, §7 start / catch_up / live,
/// §8 merge, §9 optimistic send). Same algorithm as the desktop engine; the reference client in
/// server/tests/contract_client.py is the spec.
@MainActor
@Observable
final class SyncEngine {
    private(set) var status: EngineStatus = .idle
    /// The conversation on screen. The one left (another opened, back to the list, a search result's conversation
    /// closed) is trimmed to the cap (§7.7), in the queue, unless it is shown again by then.
    var currentChannelId: String? {
        didSet { if let oldValue, oldValue != currentChannelId { trimLater(oldValue) } }
    }
    private(set) var catchUps = 0
    private(set) var reloads = 0
    private(set) var reconnects = 0
    let store: Store
    var onSignedOut: (() -> Void)?
    var onNotify: ((MessageOut, ChannelState) -> Void)?
    /// A channel became fully read (here or on another device): dismiss its notifications.
    var onRead: ((String) -> Void)?
    /// A top-level post of this device went into the channel (its placeholder, or a poll's answer): a conversation showing
    /// a message's surroundings leaves them for its newest rows, where the post is (SYNC_PROTOCOL.md §10.1 4.).
    var onPostedHere: ((_ channelId: String) -> Void)?
    /// The app badge (unread DMs + mentions) changed.
    var onBadge: ((Int) -> Void)?
    /// A bootstrap, or a calendar or task event: what the 今日の予定・締切 widget shows may have changed.
    var onWidgetData: (() -> Void)?
    /// M193: the connection is up (each connect, the first one too, after its bootstrap): pictures that could not be had
    /// while it was down ask again (docs/EMOJI.md §10).
    var onOnline: (() -> Void)?
    /// L8 (TIMES_FEED.md §5): every live message.created / .updated / .deleted of a channel the store knows, as it
    /// arrives (the Times feed keeps its rows with them).
    /// The reply's parent_thread rides along (review #11: the feed's parent counters move with it).
    var onTimelineMessage: ((_ event: String, _ message: MessageOut, _ parentThread: ParentThread?) -> Void)?
    private var pendingReads: [String: Task<Void, Never>] = [:]
    /// Channels marked unread by hand: visible-range marking pauses until the reader opens another one (§10).
    private(set) var unreadHold: [String: Int] = [:]
    /// The newest top-level post this device made through an endpoint of its own rather than the outbox (a poll, M14b):
    /// the conversation goes to it as to a pending post of mine (§10.1 11.).
    private(set) var postedHere: String?
    /// Thread read positions sent (or about to be) while the thread's state is not loaded yet.
    private var threadReadFloor: [String: Int] = [:]
    /// §10.2: parent id → channel id of the threads whose replies were all fetched since the channel's rows were last
    /// cleared. Only those take visible-range read marks: a partial thread (live replies only) would skip older unread ones.
    private(set) var completeThreads: [String: String] = [:]
    /// §7.7: views of a channel's rows (a thread, a conversation still on screen under the search sheet), counted per
    /// channel; the channel is not trimmed while any is shown.
    @ObservationIgnored private var views: [String: Int] = [:]
    private var threadRefreshTask: Task<Void, Never>?
    private var activityRefreshTask: Task<Void, Never>?
    /// "channel[:parent]" → when the last typing frame went out.
    private var typingSent: [String: Date] = [:]
    /// M73: what this device last said of the canvases it edits (`canvas_presence`, CANVAS.md §18.2).
    @ObservationIgnored private var canvasPresence = CanvasPresenceSender()
    /// M157: what this device last said of the Docs pages it is on (`wiki_presence`, WIKI.md §33.3).
    @ObservationIgnored private var wikiPresence = WikiPresenceSender()
    var isActive: () -> Bool = { true }
    /// Runs before every connection (§7.2). `refresh` is true when the server refused the access token (close 4001),
    /// so it has to be renewed even if it looks valid; an auth error thrown here signs out.
    var prepareConnection: ((_ refresh: Bool) async throws -> Void)?

    private let api: SyncApi
    private let connect: WsConnector
    private let wsUrl: URL
    private let getAccessToken: () -> String?
    private let options: EngineOptions
    private var ws: WsTransport?
    private var chain: Task<Void, Never>?
    private var helloContinuation: CheckedContinuation<Bool, Never>?
    private var helloReceived = false
    /// Numbers the hello waits, so a stale timeout never cancels a later connection's wait.
    private var helloWait = 0
    private var heartbeatTask: Task<Void, Never>?
    private var watchdogTask: Task<Void, Never>?
    /// When the current connection last delivered any frame (§5.3).
    private var lastHeard = Date()
    /// The server refused the access token: renew it before the next connection (§5.3).
    private var refreshBeforeConnect = false
    private var reconnectPending = false
    private var stopped = false
    private var flushing = false
    private var flushAgain = false
    private var outboxRetryTask: Task<Void, Never>?
    private var outboxRetryAttempt = 0
    private var reconnectAttempt = 0
    /// M15d: my drafts across devices.
    @ObservationIgnored private(set) var drafts: DraftSync!
    /// M45: the conversations' canvases and the save loops of the open ones (CANVAS.md §4.4 / §4.6).
    @ObservationIgnored private(set) var canvases: CanvasHub!
    /// M122: the wiki's tree, its change feed and the save loops of the open pages (docs/WIKI.md §10).
    @ObservationIgnored private(set) var wiki: WikiHub!
    /// M52: the ranges of the calendar on screen and the channels' 「予定」 counts (CALENDAR.md §5).
    @ObservationIgnored private(set) var calendar: CalendarHub!
    /// M56: the boards, 「自分のタスク」 and the calendar ranges of tasks on screen (TASKS.md §4).
    @ObservationIgnored private(set) var tasks: TaskHub!
    /// M66: whether the server has AI, its bots, and the summary sheet's run (docs/AI.md §5).
    @ObservationIgnored private(set) var ai: AiHub!
    /// M166 (docs/DRIVE.md §14, §26): whether the server has the drive, the drives and the open folders' signals.
    @ObservationIgnored private(set) var drive: DriveHub!
    /// M171 (docs/LENDING.md §9, §12.3): 「備品」 — the summary, the settings, the ledger and the loans once read.
    @ObservationIgnored private(set) var lending: LendingHub!

    /// error frame codes that mean the auth frame was refused (a close 4001 follows).
    private static let authRefusals: Set<String> = ["auth_required", "token_expired", "invalid_token", "session_revoked", "session_expired",
                                                    "password_change_required"]
    /// Key prefix of a thread's unsent read position in `Store.unsentReads` (and of its debounce task).
    private static let threadReadPrefix = "thread:"
    /// §7.7: a channel nobody looks at is trimmed back to the cap once live rows take it this far past it.
    private static let trimMargin = 100

    init(api: SyncApi, connect: @escaping WsConnector, wsUrl: URL, store: Store,
         getAccessToken: @escaping () -> String?, options: EngineOptions = EngineOptions()) {
        self.api = api
        self.connect = connect
        self.wsUrl = wsUrl
        self.store = store
        self.getAccessToken = getAccessToken
        self.options = options
        drafts = DraftSync(api: api as? DraftApi, store: store, isOnline: { [weak self] in self?.status == .online }, delay: options.draftSave)
        store.onDraftEdited = { [weak self] channelId, parentId in self?.drafts.edited(channelId, parentId: parentId) }
        canvases = CanvasHub(api: api as? CanvasApi, store: store, clock: options.canvasClock, options: options.canvasSave)
        wiki = WikiHub(api: api as? WikiApi, store: store, clock: options.canvasClock, options: options.canvasSave, feedDelay: options.wikiFeed)
        calendar = CalendarHub(api: api as? CalendarApi, me: { [weak store] in store?.me?.id })
        calendar.onAlarm = { [weak self] event, channelId in self?.onCalendarAlarm?(event, channelId) }
        tasks = TaskHub(api: api as? TaskApi, me: { [weak store] in store?.me?.id })
        tasks.onNotice = { [weak self] notice in self?.onTaskNotice?(notice) }
        ai = AiHub(api: api as? AiApi)
        drive = DriveHub(api: api as? DriveApi)
        lending = LendingHub(api: api as? LendingApi)
        lending.isPerson = { [weak store] in ["admin", "manager", "member"].contains(store?.me?.role ?? "") }
        lending.isDeactivated = { [weak store] id in store?.users[id]?.deactivatedAt != nil }
        lending.onNotice = { [weak self] notice in self?.onLendingNotice?(notice) }
        store.onChannelRemoved = { [weak self] channelId in self?.channelRemoved(channelId) }
        store.onStalePreview = { [weak self] channelId in Task { await self?.refreshLastMessage(channelId) } }
    }

    /// M49 (SYNC_PROTOCOL.md §7.8): the preview's message was deleted and the rows held do not say which one is last
    /// now: the server's answer (GET /channels/{id}). A failure leaves it empty until the next bootstrap.
    func refreshLastMessage(_ channelId: String) async {
        do {
            let channel = try await api.channel(id: channelId)
            store.setFetchedLastMessage(channelId, channel.lastMessage)
        } catch {
            print("could not refresh the conversation's last message: \(error)")
        }
    }

    /// M111: my own settings again (GET /users/me), kept only when still newer than what the store holds (as the
    /// desktop's). A failure waits for the next bootstrap.
    func refreshMe() async {
        guard let fresh = try? await api.me(), let held = store.me, held.id == fresh.id,
              !isNewer(held.updatedAt, than: fresh.updatedAt) else { return }
        store.setMe(fresh)
        // REVIEW-v0.1.84 #3: the times setting (changed on another device) decides whether others' times count as unread;
        // the workspace's saved unread dot follows it even when the number badge stays the same.
        if fresh.timesDefault != held.timesDefault { onBadge?(store.badgeCount) }
    }

    /// M15f: the conversation's link bar; loaded when it opens and after reconnecting (not in bootstrap).
    func loadLinks(_ channelId: String) async {
        guard let linksApi = api as? ChannelLinksApi else { return }
        if let links = try? await linksApi.channelLinks(channelId: channelId) { store.setChannelLinks(channelId, links) }
    }

    /// M112 (docs/RESERVATIONS.md §6): the workspace's reservation pools; read after every bootstrap (the home tile's
    /// count) and on reservation.updated (the event carries no pool: what one shows differs per person). A server before
    /// M112 answers 404 / 405: the pools stay nil (no page).
    func loadReservationPools() async {
        guard let poolsApi = api as? ReservationsApi else { return }
        // Review v0.1.37 #6: reads may overlap (bootstrap's and an event's, or two events' once the debounce let go);
        // an answer that started before one already kept is dropped.
        reservationReads += 1
        let read = reservationReads
        guard let pools = try? await poolsApi.reservationPools(), read > reservationKept else { return }
        reservationKept = read
        store.setReservationPools(pools)
    }

    /// Review v0.1.37 #6: GET /reservation-pools started, and the latest one whose answer the store took.
    private var reservationReads = 0
    private var reservationKept = 0

    /// reservation.updated comes once per change (and a press brings several): one read for a burst.
    private var reservationReload: Task<Void, Never>?
    private func scheduleReservationReload() {
        guard reservationReload == nil else { return }
        reservationReload = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(300))
            guard let self else { return }
            self.reservationReload = nil
            await self.loadReservationPools()
        }
    }

    /// M140 (docs/PRESENCE.md §4): GET /attendance; `enabled: false` (turned off) clears the board. Not for guests (the
    /// server refuses them and sends them no events). A failure keeps what the store holds until the next bootstrap.
    func loadAttendance() async {
        guard let attendanceApi = api as? AttendanceApi, let role = store.me?.role, role == "admin" || role == "member" else { return }
        attendanceReads += 1
        let read = attendanceReads
        do {
            let board = try await attendanceApi.attendance()
            guard read > attendanceKept else { return }
            attendanceKept = read
            store.setAttendance(board)
        } catch {
            print("could not load the attendance board: \(error)")
        }
    }

    /// M143 (docs/ACTIONS.md §8): GET /actions; `enabled: false` (turned off) clears the buttons. Not for guests (they
    /// may press none). A failure keeps what the store holds until the next bootstrap.
    func loadActions() async {
        guard let actionsApi = api as? ActionsApi, let role = store.me?.role, role != "guest", role != "bot" else { return }
        actionReads += 1
        let read = actionReads
        do {
            let list = try await actionsApi.actions()
            guard read > actionsKept else { return }
            actionsKept = read
            store.setActions(list)
        } catch {
            print("could not load the action buttons: \(error)")
        }
    }

    /// M143 (docs/ACTIONS.md §12.3): GET /actions/status into the store (`refresh`: ask the relays now). Throws for the
    /// page to say why (429, no answer from the server); nothing for guests or while the buttons are off.
    func loadActionStatuses(refresh: Bool = false) async throws {
        guard let actionsApi = api as? ActionsApi, store.actions != nil, let role = store.me?.role, role != "guest", role != "bot" else { return }
        store.setActionStatuses(try await actionsApi.actionStatuses(refresh: refresh))
    }

    /// GET /actions started, and the latest one whose answer the store took (an older answer never overwrites).
    private var actionReads = 0
    private var actionsKept = 0

    /// actions.updated comes in bursts (a reorder, several edits): one read for them, 300 ms after the first.
    private var actionsReload: Task<Void, Never>?
    private func scheduleActionsReload() {
        guard actionsReload == nil else { return }
        actionsReload = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(300))
            guard let self else { return }
            self.actionsReload = nil
            await self.loadActions()
        }
    }

    /// ai.status_updated comes in bursts (an administrator editing several bots): one read, 300 ms after the first.
    private var aiStatusReload: Task<Void, Never>?
    private func scheduleAiStatusReload() {
        guard aiStatusReload == nil else { return }
        aiStatusReload = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(300))
            guard let self else { return }
            self.aiStatusReload = nil
            await self.ai.statusUpdated()
        }
    }

    /// GET /attendance started, and the latest one whose answer the store took (an older answer never overwrites).
    private var attendanceReads = 0
    private var attendanceKept = 0

    /// attendance.config_updated comes in bursts (a reorder, several edits): one read for them, 300 ms after the first.
    private var attendanceReload: Task<Void, Never>?
    private func scheduleAttendanceReload() {
        guard attendanceReload == nil else { return }
        attendanceReload = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(300))
            guard let self else { return }
            self.attendanceReload = nil
            await self.loadAttendance()
        }
    }

    /// Save edited drafts now instead of after the typing pause (tests, sign-out).
    func flushDrafts() async { await drafts.flush() }

    // MARK: serial queue

    /// Runs `work` after everything already queued: frames and sync steps never interleave.
    @discardableResult
    private func enqueue(_ work: @escaping @MainActor () async throws -> Void) -> Task<Void, Error> {
        let previous = chain
        let task = Task<Void, Error> { @MainActor in
            await previous?.value
            try await work()
        }
        chain = Task { _ = try? await task.value }
        return task
    }

    /// Resolves once all queued frames / steps have been processed.
    func idle() async {
        await chain?.value
    }

    // MARK: §7.2 start, §7.5 reconnect

    func start() async {
        stopped = false
        await connectSocket()
    }

    func stop() {
        stopped = true
        canvases.stop()
        wiki.stop()
        calendar.stop()
        tasks.stop()
        clearTimers()
        ws?.close()
        ws = nil
        status = .idle
    }

    private func connectSocket() async {
        if stopped || status == .connecting || status == .online || status == .signedOut { return }
        status = .connecting
        let refresh = refreshBeforeConnect
        do { try await prepareConnection?(refresh) } catch {
            if let error = error as? ApiError, error.isAuth { signOut() } else { await scheduleReconnect() }
            return
        }
        if refresh { refreshBeforeConnect = false }
        if stopped { return }
        guard let token = getAccessToken() else {
            signOut()
            return
        }
        let socket: WsTransport
        do {
            socket = try await connect(wsUrl, token)
        } catch {
            await scheduleReconnect()
            return
        }
        if stopped {
            socket.close()
            return
        }
        ws = socket
        helloReceived = false
        socket.onMessage = { [weak self, weak socket] text in
            guard let self, let socket, self.ws === socket else { return } // a discarded connection says nothing
            self.onRaw(text)
        }
        socket.onClose = { [weak self, weak socket] code in
            guard let self, let socket else { return }
            self.handleClose(socket, code: code)
        }
        try? await socket.send(ClientFrame.auth(token: token))

        // §5.3: every await below may find this connection closed or replaced; it then gives up without
        // touching the status, and the close handler has already booked the one reconnect.
        let step = enqueue { [self] in
            guard ws === socket, await waitForHello(), ws === socket else { throw ApiError.network(URLError(.networkConnectionLost)) }
            // Frames that arrive from here on are queued behind this step (= buffered, §7.2).
            let bootstrap = try await api.bootstrap()
            guard ws === socket else { throw ApiError.network(URLError(.networkConnectionLost)) }
            applyBootstrap(bootstrap)
            await loadBrowsableChannels()
            if let current = currentChannelId, store.channel(current)?.isMember == true {
                do {
                    try await catchUp(current)
                } catch let error as ApiError where error.isRefused {
                    // Left or removed in the meantime (403 / 404): one conversation does not fail the connection.
                }
            }
            guard ws === socket else { throw ApiError.network(URLError(.networkConnectionLost)) }
            reconnectAttempt = 0
            status = .online
        }
        do {
            try await step.value
        } catch {
            if let apiError = error as? ApiError, apiError.isAuth {
                signOut()
                return
            }
            guard ws === socket else { return } // already closed: its close handler reconnects
            ws = nil
            clearTimers()
            socket.close()
            await scheduleReconnect()
            return
        }
        guard status == .online, ws === socket else { return }
        outboxRetryAttempt = 0
        Task { await flushOutbox() }
        Task { await resendReads() } // §10: marks that could not be sent before
        Task { await drafts.flush() } // edited while offline (M15d)
        canvases.online() // M45: canvas saves that failed, open canvases read again, edits kept from before a relaunch
        wiki.online() // M122: likewise for pages (the tree was read with the bootstrap)
        calendar.online() // M52: the ranges on screen and the channels' counts read again (CALENDAR.md §5)
        tasks.online() // M56: the boards, 「自分のタスク」 and the calendar's tasks read again (TASKS.md §4)
        ai.online() // M66: the AI status, and the open summary's run read again (docs/AI.md §5)
        onOnline?() // M193: custom emoji and thumbnails that failed while away
        // Open the conversation again: its links may have changed while away (M15f), and one opened while this
        // connection was starting (a tap during start-up) skipped its catch-up then; a synced one costs nothing.
        if let current = currentChannelId { Task { await openChannel(current) } }
    }

    private func waitForHello() async -> Bool {
        if helloReceived { return true } // the fake server answers auth synchronously
        helloWait += 1
        let wait = helloWait
        return await withCheckedContinuation { continuation in
            helloContinuation = continuation
            let timeout = options.helloTimeout
            Task { [weak self] in
                // A real clock on purpose: the injectable `sleep` (stubbed in tests) only paces reconnects.
                try? await Task.sleep(nanoseconds: UInt64(timeout * 1_000_000_000))
                guard let self, self.helloWait == wait else { return } // a later connection is waiting now
                self.resumeHello(false)
            }
        }
    }

    private func resumeHello(_ ok: Bool) {
        guard let continuation = helloContinuation else { return }
        helloContinuation = nil
        continuation.resume(returning: ok)
    }

    /// Exactly one reconnect at a time (§5.3): a failure while one is already booked only marks the status.
    private func scheduleReconnect() async {
        if stopped || status == .signedOut { return }
        status = .offline
        if reconnectPending { return }
        reconnectPending = true
        reconnectAttempt += 1
        reconnects += 1
        let base = min(options.reconnectMin * pow(2, Double(reconnectAttempt - 1)), options.reconnectMax)
        await options.sleep(base * (0.5 + options.random()))
        reconnectPending = false
        await connectSocket()
    }

    private func handleClose(_ socket: WsTransport, code: Int) {
        guard ws === socket else { return }
        ws = nil
        clearTimers()
        resumeHello(false) // a connection still waiting for hello gives up now
        if code == closeSessionRevoked {
            signOut()
            return
        }
        // §5.3: 4001 (auth frame too late, token refused) is no sign-out: renew the token, then reconnect.
        // Only a refresh the server rejects with 401 signs out (prepareConnection throws it).
        if code == closeAuthFailed { refreshBeforeConnect = true }
        if !stopped { Task { await scheduleReconnect() } }
    }

    private func signOut() {
        guard status != .signedOut else { return }
        stopped = true
        clearTimers()
        ws?.close()
        ws = nil
        status = .signedOut
        onSignedOut?()
    }

    /// Foreground / network change: skip the backoff.
    func reconnectNow() {
        if status == .offline, ws == nil { Task { await connectSocket() } }
        if status == .online, let current = currentChannelId, store.channel(current)?.isMember == true {
            enqueue { [self] in try await catchUp(current) }
        }
    }

    /// Pull to refresh (M37, MOBILE_UI.md §6.1): what a reconnect reads again — the bootstrap, the public channels and
    /// the open conversation's catch-up — in the queue, so live frames wait behind it as on a connect (§7.2).
    /// Correctness never depends on it; offline, it reconnects without waiting for the backoff.
    func resync() async {
        guard status == .online else {
            reconnectNow()
            return
        }
        let step = enqueue { [self] in
            let bootstrap = try await api.bootstrap()
            applyBootstrap(bootstrap)
            await loadBrowsableChannels()
            if let current = currentChannelId, store.channel(current)?.isMember == true {
                do {
                    try await catchUp(current)
                } catch let error as ApiError where error.isRefused {
                    // Left or removed in the meantime: the next bootstrap drops it.
                }
            }
        }
        do {
            try await step.value
        } catch let error as ApiError where error.isAuth {
            signOut()
        } catch {
            // A failed refresh changes nothing: the socket and the next reconnect keep things right.
        }
    }

    // MARK: frames

    private func onRaw(_ text: String) {
        lastHeard = Date() // §5.3: any frame shows the connection is alive
        guard let frame = ServerFrame.parse(text) else { return }
        switch frame {
        case .typing(let channelId, let parentId, let userId):
            // Volatile (SYNC_PROTOCOL.md §5.2): shown for a few seconds, never stored.
            if userId != store.me?.id { store.noteTyping(channelId, parentId: parentId, userId: userId, until: Date().addingTimeInterval(options.typingTtl)) }
        case .presence(let userId, let status):
            store.setPresence(userId, status: status)
        case .canvasPresence(let canvasId, _, let userId, let editing, let section, let caret):
            // M73: volatile 「編集中」 (CANVAS.md §18.2), dropped after 45 s without a refresh; §25: with their caret.
            if userId != store.me?.id { store.noteCanvasEditing(canvasId, userId: userId, editing: editing, section: section, caret: caret) }
        case .wikiPresence(let pageId, let userId, let state):
            // M157: volatile 「閲覧中 / 編集中」 on a Docs page (WIKI.md §33.3), dropped after 45 s without a refresh.
            if userId != store.me?.id { store.noteWikiPresence(pageId, userId: userId, state: state) }
        case .hello(_, let interval):
            helloReceived = true
            canvasPresence.reset() // a new connection knows nothing of what the last one said
            // M157: the Docs pages open here are said again at once (the server forgot them with the last connection).
            if let ws {
                for entry in wikiPresence.resend(now: Date()) {
                    Task { try? await ws.send(ClientFrame.wikiPresence(pageId: entry.pageId, state: entry.state)) }
                }
            }
            resumeHello(true)
            startHeartbeat(interval: options.heartbeatInterval ?? TimeInterval(max(interval, 1)))
            // The server counts a new connection as in use (PUSH_NOTIFICATIONS.md §4.1): one that is not (connected from
            // the background, for a push) says so at once, not a heartbeat later.
            if !isActive(), let ws { Task { try? await ws.send(ClientFrame.ping(active: false)) } }
        case .pong:
            break // counted above
        case .error(let code, _):
            // An auth failure is followed by close 4001; the reconnect renews the token first and only a refused
            // refresh signs out (§5.3). Nothing is decided on the frame alone.
            if Self.authRefusals.contains(code) { refreshBeforeConnect = true }
        case .event(let event):
            enqueue { [self] in try await applyEvent(event) }
        }
    }

    /// §5.3: a ping every interval, and the connection counts as dead once nothing (pong or any other frame) has
    /// arrived for two intervals. The deadline runs from the last frame received; pings never extend it, or a
    /// half-open socket would stay "online" for ever.
    private func startHeartbeat(interval: TimeInterval) {
        heartbeatTask?.cancel()
        watchdogTask?.cancel()
        lastHeard = Date()
        heartbeatTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: UInt64(interval * 1_000_000_000))
                guard let self, let ws = self.ws, !Task.isCancelled else { return }
                try? await ws.send(ClientFrame.ping(active: self.isActive()))
            }
        }
        let timeout = interval * 2
        watchdogTask = Task { [weak self] in
            var wait = timeout
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: UInt64(max(wait, 0.001) * 1_000_000_000))
                guard let self, !Task.isCancelled else { return }
                wait = self.lastHeard.addingTimeInterval(timeout).timeIntervalSinceNow
                if wait <= 0 {
                    self.ws?.close() // its close handler reconnects
                    return
                }
            }
        }
    }

    private func clearTimers() {
        heartbeatTask?.cancel()
        watchdogTask?.cancel()
        threadRefreshTask?.cancel()
        activityRefreshTask?.cancel()
        outboxRetryTask?.cancel()
        heartbeatTask = nil
        watchdogTask = nil
        threadRefreshTask = nil
        activityRefreshTask = nil
        outboxRetryTask = nil
    }

    private func applyBootstrap(_ bootstrap: BootstrapOut) {
        store.setMe(bootstrap.me)
        store.limits = bootstrap.limits
        store.channelFilesZone = bootstrap.channelFilesTimezone.flatMap { TimeZone(identifier: $0) }
        for user in bootstrap.users { store.upsertUser(user) }
        var seen = Set<String>()
        for channel in bootstrap.channels {
            seen.insert(channel.id)
            // M49: the preview too (null here does mean "no message yet", unlike other answers').
            store.upsertChannel(channel, isMember: true, replacesLastMessage: true)
        }
        for channel in Array(store.channels.values) where channel.isMember && !seen.contains(channel.id) {
            store.removeChannel(channel.id) // no longer a member
        }
        reapplyUnsentReads()
        if let summary = bootstrap.threads { store.setThreadSummary(summary) }
        if store.threadsLoaded { scheduleThreadRefresh() } // the list may have moved while we were away
        // M39: the server's count after every (re)connect (SYNC_PROTOCOL.md §7.5); none from a server before M39.
        activityRefreshTask?.cancel()
        store.setActivity(bootstrap.activity)
        store.replacePresence(bootstrap.presence ?? [])
        store.replaceBookmarks(bootstrap.bookmarks ?? [])
        store.replaceFavorites(bootstrap.favorites ?? [])
        store.replaceDmPins(bootstrap.dmPins)  // M118
        store.replaceClosedDms(bootstrap.closedDms)  // M141
        store.replaceBlocked(bootstrap.blockedUserIds ?? [])
        store.replaceCustomEmoji(bootstrap.customEmoji ?? [])
        store.replaceEmojiPacks(bootstrap.emojiPacks ?? [])
        store.replaceTemplates(bootstrap.templates ?? [])
        store.replaceGroups(bootstrap.groups ?? [])
        store.replaceRoster(bootstrap.roster ?? [])
        store.replaceSidebar(bootstrap.sidebarSections ?? [])
        store.replaceSidebarDefaults(bootstrap.sidebarDefaults ?? [])
        store.setWorkspaceSettings(bootstrap.workspaceSettings)
        drafts.applyBootstrap(bootstrap.drafts ?? [])
        Task { await self.loadScheduled() }
        Task { await self.loadReminders() }
        Task { await self.loadReservationPools() }  // M112
        // M140: a bootstrap answer is newer than any board read that started before it.
        attendanceKept = attendanceReads
        store.setAttendance(bootstrap.attendance)
        // M143: the same for the buttons (nil for guests, while off, before M143).
        actionsKept = actionReads
        store.setActions(bootstrap.actions)
        // §12.3: the states are a copy (events may have been missed): read again once a page has shown them.
        if store.actions != nil, !store.actionStatuses.isEmpty { Task { try? await self.loadActionStatuses() } }
        let wikiFeed = bootstrap.wiki
        Task { await self.wiki.bootstrap(wikiFeed) }  // M122: the tree, or its change feed
        Task { await self.drive.bootstrap() }  // M166: the drives again; open folders read again after a gap
        lending.bootstrap(bootstrap.lending)  // M171: the tile; after a gap what was read again
        onBadge?(store.badgeCount)
        onWidgetData?()
    }

    /// The store dropped a conversation (left, removed, made private): it is no longer the open one, so the next
    /// connection does not try to catch it up (§7.6).
    private func channelRemoved(_ channelId: String) {
        if currentChannelId == channelId { currentChannelId = nil }
        canvases.removeChannel(channelId)
        calendar.removeChannel(channelId)
        if drive.locations?.contains(where: { $0.channelId == channelId }) == true { Task { await self.drive.loadLocations() } }  // M166
        tasks.removeChannel(channelId)
        forgetThreads(of: channelId)
        unreadHold[channelId] = nil
        pendingReads[channelId]?.cancel()
        pendingReads[channelId] = nil
        store.setUnsentRead(channelId, nil)
    }

    /// The composer changed: tell the other members, at most once per typingInterval per conversation.
    /// Tells the server now whether the reader is using this device (the app went to the background or came back),
    /// not at the next heartbeat: a phone in the background gets its pushes at once (PUSH_NOTIFICATIONS.md §4.1).
    func reportActivity() {
        guard status == .online, let ws else { return }
        let active = isActive()
        Task { try? await ws.send(ClientFrame.ping(active: active)) }
    }

    /// M73 (CANVAS.md §18.2): I edit this canvas (the editor has the focus and is used; `section` is the caret's heading)
    /// or stopped. Repeats go out at most every 20 s, changes at once; a stop only after a start went out.
    /// CANVAS.md §25: `caret` (stored terms) goes with it; a caret that only moved goes out every 0.3 s at most.
    func setCanvasEditing(_ canvasId: String, editing: Bool, section: String? = nil, caret: CanvasCaret? = nil, now: Date = Date()) {
        guard status == .online, let ws else { return }
        guard let frame = canvasPresence.next(canvasId, editing: editing, section: section, caret: caret, now: now) else { return }
        Task { try? await ws.send(frame.json) }
    }

    /// M157 (WIKI.md §33.3): I am on this Docs page (`viewing`; `editing` while its editor is open) or left it. A change
    /// goes out at once, the same state again every 20 s (the screen asks every few seconds), `left` only after a state
    /// went out. Offline, the state is kept and said once the connection is back (`hello`).
    func setWikiPresence(_ pageId: String, _ state: WikiPresenceState, now: Date = Date()) {
        guard let frame = wikiPresence.next(pageId.lowercased(), state: state, now: now) else { return }
        guard status == .online, let ws else { return }
        Task { try? await ws.send(ClientFrame.wikiPresence(pageId: pageId.lowercased(), state: frame)) }
    }

    func sendTyping(_ channelId: String, parentId: String? = nil) {
        guard status == .online, let ws else { return }
        let key = parentId.map { "\(channelId):\($0)" } ?? channelId
        let now = Date()
        if let last = typingSent[key], now.timeIntervalSince(last) < options.typingInterval { return }
        typingSent[key] = now
        Task { try? await ws.send(ClientFrame.typing(channelId: channelId, parentId: parentId)) }
    }

    /// Public channels I am not a member of; bootstrap only lists my own channels.
    func loadBrowsableChannels() async {
        // M244: a guest is offered the channels open to guests only in 「チャンネルを探す」 (its own request): kept out of the
        // store, they never show among the jump's 「参加できるチャンネル」, whose preview a guest is refused.
        let listed: [ChannelOut]
        if store.me?.role == "guest" {
            listed = []
        } else {
            guard let all = try? await api.publicChannels() else { return }
            listed = all
        }
        let ids = Set(listed.map(\.id))
        for channel in listed where store.channel(channel.id) == nil {
            store.upsertChannel(channel, isMember: false)
        }
        for channel in Array(store.channels.values) where !channel.isMember && !ids.contains(channel.id) {
            // An archived public channel is never listed: one opened from a link (AppController.ensureChannel) stays while
            // it is on screen, or a reconnect closed its preview.
            if channel.id == currentChannelId && channel.channel.archived { continue }
            store.removeChannel(channel.id)
        }
    }

    private func applyEvent(_ frame: EventFrame) async throws {
        switch frame.event {
        case "message.created", "message.updated", "message.deleted":
            try await applyTimelineEvent(frame)
        case "channel.created", "channel.updated":
            struct Payload: Decodable { let channel: ChannelOut; let memberIds: [String] }
            let payload = try frame.data.decode(Payload.self)
            let isMember = store.me.map { payload.memberIds.contains($0.id) } ?? false
            if isMember || payload.channel.type == "public" {
                store.upsertChannel(payload.channel, isMember: isMember)
                // A channel I made on another device: the event carries no membership, but its maker owns it (else the
                // owner actions only came with the next bootstrap).
                if frame.event == "channel.created", isMember, !payload.channel.isDm, payload.channel.createdBy == store.me?.id,
                   store.channel(payload.channel.id)?.channel.membership == nil {
                    store.updateChannel(payload.channel.id) { state in
                        state.channel.membership = MembershipOut(role: "owner", joinedAt: payload.channel.createdAt)
                    }
                }
            } else if store.channel(payload.channel.id) != nil {
                store.removeChannel(payload.channel.id) // made private while I am not a member (M15b)
            }
        case "channel.archived":
            if let id = frame.data["channel_id"]?.stringValue {
                store.updateChannel(id) { state in state.channel.archived = true }
            }
        case "channel.member_added":
            // M11h: keep the intro's member count current; the member list itself is loaded on demand.
            if let id = frame.data["channel_id"]?.stringValue {
                store.updateChannel(id) { state in if let count = state.channel.memberCount { state.channel.memberCount = count + 1 } }
                store.memberListVersion[id, default: 0] += 1
            }
            // M166: I joined: that channel's drive may be in my list now.
            if let me = store.me, frame.data["user_id"]?.stringValue == me.id { Task { await self.drive.loadLocations() } }
        case "channel.member_removed":
            if let me = store.me, frame.data["user_id"]?.stringValue == me.id, let id = frame.data["channel_id"]?.stringValue {
                store.removeChannel(id)
            } else if let id = frame.data["channel_id"]?.stringValue {
                store.updateChannel(id) { state in if let count = state.channel.memberCount { state.channel.memberCount = max(0, count - 1) } }
                store.memberListVersion[id, default: 0] += 1
            }
        case "channel.member_updated":  // L4: an owner added or taken back
            if let me = store.me, frame.data["user_id"]?.stringValue == me.id, let id = frame.data["channel_id"]?.stringValue,
               let role = frame.data["role"]?.stringValue {
                store.setMembershipRole(id, role: role)
            }
            if let id = frame.data["channel_id"]?.stringValue { store.memberListVersion[id, default: 0] += 1 }
        case "user.created", "user.updated", "user.deactivated":
            struct Payload: Decodable { let user: UserPublic }
            let user = try frame.data.decode(Payload.self).user
            store.upsertUser(user)
            // M111: me, changed on another of my devices (home tiles, quick reactions …): my private settings are not in
            // the event (it is everyone's), so read them again.
            // M122: my role changed (a guest reads only what is shared with them by name): the tree again.
            if let me = store.me, user.id == me.id, user.role != me.role, wiki.tree != nil { Task { await self.wiki.loadTree() } }
            // M166: a guest has no 研究室ドライブ nor マイドライブ (DRIVE.md §3.3): the drives again.
            if let me = store.me, user.id == me.id, user.role != me.role { Task { await self.drive.loadLocations() } }
            if frame.event == "user.updated", let me = store.me, user.id == me.id, isNewer(user.updatedAt, than: me.updatedAt) {
                Task { await refreshMe() }
            }
        case "read.updated":
            let moveBack = frame.data["reason"]?.stringValue == "set"
            if let id = frame.data["channel_id"]?.stringValue {
                applyReadState(id, try frame.data.decode(ReadStateOut.self), allowDecrease: moveBack)
            }
            // MOBILE_UI.md §6.4 (2026-10-06): mentions read in the conversation leave the activity badge (the server
            // counts them); a position moved back makes them unread again, in the lists held too.
            if moveBack { store.activityReadPositionMovedBack() }
            scheduleActivityRefreshAfterRead(movedBack: moveBack)
        case "bookmark.updated":
            if let id = frame.data["message_id"]?.stringValue, case .bool(let on)? = frame.data["bookmarked"] {
                store.setBookmarked(id, on: on)
            }
        case "emoji_pack.updated":  // M100
            struct PackPayload: Decodable { let pack: EmojiPackOut; let deleted: Bool }
            let payload = try frame.data.decode(PackPayload.self)
            store.applyEmojiPack(payload.pack, deleted: payload.deleted)
        case "emoji.updated":
            struct Payload: Decodable { let emoji: CustomEmojiOut; let deleted: Bool }
            let payload = try frame.data.decode(Payload.self)
            store.applyCustomEmoji(payload.emoji, deleted: payload.deleted)
        case "template.updated":  // M30
            struct Payload: Decodable { let template: TemplateOut; let deleted: Bool }
            let payload = try frame.data.decode(Payload.self)
            store.applyTemplate(payload.template, deleted: payload.deleted)
        case "channel.links_updated":
            struct Payload: Decodable { let channelId: String; let links: [ChannelLinkOut] }
            let payload = try frame.data.decode(Payload.self)
            store.setChannelLinks(payload.channelId, payload.links)
        case "reservation.updated":  // M112: read the pools again (each shows differently per person)
            struct Payload: Decodable { let poolId: String; var deleted: Bool? }
            let payload = try frame.data.decode(Payload.self)
            if payload.deleted == true { store.dropReservationPool(payload.poolId) }
            scheduleReservationReload()
        case "attendance.updated":
            // M140 (docs/PRESENCE.md §4): one person's row; a state not on the board held here (someone's new own
            // state): read the board.
            if !store.applyAttendanceEntry(try frame.data.decode(AttendanceEntryOut.self)) { scheduleAttendanceReload() }
        case "actions.status_updated":
            // M143 (docs/ACTIONS.md §12.3): a group's state, read again after a press or found changed.
            store.applyActionStatus(try frame.data.decode(ActionStatusOut.self))
        case "actions.updated":
            // M143 (docs/ACTIONS.md §8): the switch or a button changed; what I may press differs per person, so the
            // event is empty.
            scheduleActionsReload()
        case "attendance.config_updated":
            // M140: the switch, the rule or the states changed; what I may do differs per person, so the event is empty.
            scheduleAttendanceReload()
        case "lending.updated":  // M171 (docs/LENDING.md §9): no contents (what one sees differs per person): read again
            lending.applyUpdated(frame.data)
        case "lending.notice":  // M171: an activity item for me (a due date, the teacher's to-do, a return I waited for)
            scheduleActivityRefresh()
            if let notice = try? frame.data.decode(LendingNotice.self) { lending.applyNotice(notice) }
        case "reservation.notice":  // M112: an activity item for me (an operator's to-do, or news of my own reservation)
            scheduleActivityRefresh()
            if let notice = try? frame.data.decode(ReservationNotice.self) { onReservationNotice?(notice) }
        case "draft.updated":
            drafts.applyEvent(try frame.data.decode(DraftUpdated.self))
        case "canvas.created", "canvas.updated", "canvas.deleted":  // M45 (CANVAS.md §4.6)
            canvases.applyEvent(frame.event, frame.data)
        case "wiki.changed", "wiki.page.updated", "wiki.rows.changed", "wiki.favorites.updated", "wiki.comments.changed",
             "wiki.follow.updated":  // M122 (WIKI.md §14.3), M124, M157, M227, M228
            wiki.applyEvent(frame.event, frame.data)
        case "wiki.edited":  // M228 (WIKI.md §34.3-9): someone saved a page I follow — the activity only, never a notice (U8)
            scheduleActivityRefresh()
        case "wiki.commented":  // M227 (WIKI.md §34.11): an activity item for me; the push's words while the app is open
            scheduleActivityRefresh()
            if let notice = try? frame.data.decode(WikiCommentNotice.self) { onWikiComment?(notice) }
        case "wiki.mentioned", "wiki.shared":  // M122: an activity item for me; the push's words while the app is open
            scheduleActivityRefresh()
            if let notice = try? frame.data.decode(WikiNotice.self) { onWikiNotice?(notice, frame.event == "wiki.shared") }
        case "canvas.mentioned":  // M73 (CANVAS.md §18.1): the push's words while the app is open
            if let mention = try? frame.data.decode(CanvasMentioned.self) { maybeNotifyCanvasMention(mention) }
            // M77 (CANVAS.md §20.5): it is an activity item too (whatever the conversation's level), counted by the server.
            scheduleActivityRefresh()
        case "calendar.event.updated", "calendar.event.deleted", "calendar.alarm.updated":  // M52 (CALENDAR.md §5)
            calendar.applyEvent(frame.event, frame.data)
            onWidgetData?()
        case "task.updated", "task.deleted", "task.assigned", "task.due", "task.review_done", "task.columns.updated":  // M56 (TASKS.md §4), L9, M81
            tasks.applyEvent(frame.event, frame.data)
            onWidgetData?()
        case "drive.changed", "drive.location.updated":  // M166 (docs/DRIVE.md §14): read the open folders again
            drive.applyEvent(frame.event, frame.data)
        case "ai.run_updated":  // M66 (docs/AI.md §5): my summary's state; M71: my question's
            ai.applyEvent(frame.data)
        case "ai.status_updated":  // docs/AI.md §5: a bot or a provider's key changed; no contents: read the status again
            scheduleAiStatusReload()
        case "sidebar.updated":
            struct Payload: Decodable { let sections: [SidebarSectionOut]; let defaults: [SidebarDefaultOut]? }
            let payload = try frame.data.decode(Payload.self)
            store.replaceSidebar(payload.sections)
            if let defaults = payload.defaults { store.replaceSidebarDefaults(defaults) }
        case "group.updated":
            struct Payload: Decodable { let group: GroupOut; let deleted: Bool }
            let payload = try frame.data.decode(Payload.self)
            store.applyGroup(payload.group, deleted: payload.deleted)
            // M122 (docs/WIKI.md §10): a group's members changed what I may read; the feed does not say so.
            if wiki.tree != nil { Task { await self.wiki.loadTree() } }
        case "roster.updated":
            // M23: one line added, changed or removed (`profile` null = off the roster). The managed groups it moves
            // arrive on their own as group.updated.
            struct Payload: Decodable { let userId: String; let profile: LabProfileOut? }
            let payload = try frame.data.decode(Payload.self)
            store.applyRoster(payload.userId, payload.profile)
        case "reminder.updated", "wiki.reminder.updated":  // M233: a page's date mention's (the same payload, no message)
            struct Payload: Decodable { let reminder: ReminderOut }
            let reminder = try frame.data.decode(Payload.self).reminder
            let before = store.reminders[reminder.id]?.status
            store.applyReminder(reminder)
            if reminder.status == "fired" && before != "fired" { onReminder?(reminder) }
            onBadge?(store.badgeCount)
        case "scheduled.updated":
            struct Payload: Decodable { let scheduled: ScheduledOut }
            store.applyScheduled(try frame.data.decode(Payload.self).scheduled)
        case "block.updated":
            if let id = frame.data["user_id"]?.stringValue, case .bool(let on)? = frame.data["blocked"] {
                store.setBlocked(id, on: on)
            }
        case "favorite.updated":
            if let id = frame.data["channel_id"]?.stringValue, case .bool(let on)? = frame.data["favorite"] {
                store.setFavorite(id, on: on)
            }
        case "dm_pin.updated":  // M118: a pin goes last, an unpin drops it (DATA_MODEL.md conversation_pins)
            if let id = frame.data["channel_id"]?.stringValue, case .bool(let on)? = frame.data["pinned"] {
                store.setDmPin(id, on: on)
            }
        case "dm_close.updated":  // M141 (§7.9): closed on one of my devices, or opened again explicitly
            if let id = frame.data["channel_id"]?.stringValue, case .bool(let closed)? = frame.data["closed"] {
                // Review v0.1.43 #6: a close older than a timeline message held here is not taken (that message reopened it).
                var closedSeq: Int?
                if case .number(let seq)? = frame.data["closed_seq"] { closedSeq = Int(seq) }
                let held = store.channel(id)?.channel.lastMessage?.seq
                if DmCloseRules.takesEvent(closed: closed, closedSeq: closedSeq, lastMessageSeq: held) {
                    store.setDmClosed(id, closed: closed)
                }
            }
        case "thread.updated":
            // THREADS.md §4: the row (if held) takes the new state now; the badge and the open list are
            // refreshed from the server shortly after, which also covers threads we do not hold.
            applyThreadState(try frame.data.decode(ThreadState.self))
            onBadge?(store.badgeCount)
            scheduleThreadRefresh()
            // MOBILE_UI.md §6.4 (2026-10-06): my position in the thread moved, its replies and mentions read there
            // leave the activity badge.
            if frame.data["reason"]?.stringValue == "read" { scheduleActivityRefreshAfterRead() }
        case "threads.read_all":
            // THREADS.md §3.2 / §4: my threads read to their end (on another device, or this one's own call): the rows
            // held move forward, the badge is the summary; the list and the activity badge are fetched again, as after
            // thread.updated ("read").
            applyThreadsReadAll(try frame.data.decode(ThreadsReadAllOut.self))
            scheduleThreadRefresh()
            scheduleActivityRefreshAfterRead()
        case "notification_preference.updated":
            // M35: follows_default and muted ride along (absent from older servers: decoded as before).
            let pref = try frame.data.decode(NotificationPreferenceOut.self)
            store.setNotification(pref.channelId, pref)
            onBadge?(store.badgeCount)
        case "activity.read":
            // M39: my read position moved on another device (or by this one's PUT): the dots follow, the badge is
            // fetched again.
            if let readAt = frame.data["read_at"]?.stringValue { store.advanceActivityRead(readAt) }
            scheduleActivityRefresh()
        case "activity.items_read":
            // 2026-10-07 (MOBILE_UI.md §6.4): I opened these items on one of my devices (this one too): their dots go,
            // the badge is fetched again.
            struct Payload: Decodable { let itemIds: [String]; let readAt: String }
            let payload = try frame.data.decode(Payload.self)
            store.noteActivityItemsRead(payload.itemIds, readAt: payload.readAt)
            scheduleActivityRefresh()
        case "activity.updated":
            // Review v0.1.22 #3 (CANVAS.md §20.8): items I may hold changed in place (an erased canvas version blanked
            // their excerpts). The list on screen drops those excerpts and reads again (ActivityFeedView); no badge change.
            // M112: a reservation to-do another operator handled is done (and leaves the badge).
            struct Payload: Decodable { let itemIds: [String] }
            store.activityItemsUpdated(try frame.data.decode(Payload.self).itemIds)
            scheduleActivityRefresh()
        case "reaction.added":
            // M39: someone reacted to my message (the banner is the server's push, for those who turned it on).
            scheduleActivityRefresh()
        case "workspace.settings_updated":  // M88 (MEMBERSHIP.md §3): an open preview follows (ChannelPreviewView)
            struct Payload: Decodable { let settings: WorkspaceSettings }
            store.setWorkspaceSettings(try frame.data.decode(Payload.self).settings)
        case "session.revoked":
            signOut()
        default:
            break
        }
    }

    // MARK: §7.4 live timeline events

    private func applyTimelineEvent(_ frame: EventFrame) async throws {
        guard let channelId = frame.channelId, let seq = frame.seq, let channel = store.channel(channelId) else { return }
        struct Payload: Decodable { let message: MessageOut; let parentThread: ParentThread? }
        let payload = try frame.data.decode(Payload.self)
        let message = payload.message
        let thread = payload.parentThread
        let isNew = frame.event == "message.created"
        // §10.6: a deletion takes itself off the counts, before its tombstone replaces the held row (whether it mentioned
        // me is known from that row only) and before the channel's last seq moves past it.
        if frame.event == "message.deleted" { uncountDeleted(channel, eventSeq: seq, message) }
        onTimelineMessage?(frame.event, message, thread)
        if isNew {
            // M141 (§7.9): a new timeline row opens a closed DM again (the server counts it so too, no call).
            if message.parentId == nil || message.alsoInChannel { store.setDmClosed(channelId, closed: false) }
            noteActivity(message)
            // M39: a mention of me or a reply in a thread I follow moves the activity badge (the server counts it).
            let followed = message.parentId.flatMap { store.threads[$0]?.state.following } ?? false
            if ActivityRules.refreshesBadge(on: message, me: store.me, thread: thread, followed: followed) { scheduleActivityRefresh() }
        }

        guard let synced = channel.syncedSeq else {
            // No timeline here: the list's numbers move, and rows already held (a thread opened from 「スレッド」,
            // its parent) take the change so that thread stays live (§7.4).
            if isHeld(message) { store.upsertMessage(message) } else { store.applyLastMessage(MessageState(message)) } // M49 (§7.8)
            // A thread's root held only by 「スレッド」's row (or not at all): the thread goes with it all the same (THREADS.md).
            if message.deleted && message.parentId == nil { store.threadRootDeleted(channelId, message.id) }
            if let thread { store.applyParentThread(channelId, thread) }
            store.updateChannel(channelId) { $0.lastSeq = max($0.lastSeq, seq) }
            if isNew { countUnread(message); maybeNotify(message, channel, thread) }
            return
        }
        if seq == synced + 1 {
            store.upsertMessage(message)
            if let thread { store.applyParentThread(channelId, thread) }
            store.updateChannel(channelId) { $0.syncedSeq = seq; $0.lastSeq = max($0.lastSeq, seq) }
            if isNew { countUnread(message); maybeNotify(message, channel, thread) }
            trimIfFull(channelId)
        } else if seq > synced + 1 {
            // A gap: the catch-up brings the rows lost with it, and counts every one past what was counted so far (this
            // one too; §7.4 — before, only this one was counted and the lost ones showed up at the next bootstrap).
            let countedTo = channel.lastSeq
            store.updateChannel(channelId) { $0.lastSeq = max($0.lastSeq, seq) }
            try await catchUp(channelId, countedTo: countedTo)
            trimIfFull(channelId)
            if isNew { maybeNotify(message, channel, thread) }
        }
        // seq <= synced: already applied.
    }

    /// The message itself is stored here, or it is a reply to a thread whose parent or replies are.
    private func isHeld(_ message: MessageOut) -> Bool {
        if store.message(message.channelId, id: message.id) != nil { return true }
        guard let parentId = message.parentId else { return false }
        return store.message(message.channelId, id: parentId) != nil || !store.replies(message.channelId, parentId: parentId).isEmpty
    }

    /// §7.4: a new message in the conversation (top-level, or a reply also sent there) moves it up the DM list.
    private func noteActivity(_ message: MessageOut) {
        guard message.parentId == nil || message.alsoInChannel,
              let current = store.channel(message.channelId), (current.channel.lastMessageAt ?? "") < message.createdAt else { return }
        store.updateChannel(message.channelId) { $0.channel.lastMessageAt = message.createdAt }
    }

    /// §7.4 / §10: someone else's message is unread until read.updated says otherwise. Counted as the server counts
    /// (§10.1 12.): rows from others, of type "user", in the timeline (top-level, or a reply also sent there, M15c), and
    /// (M246) someone else's line that added me.
    /// My own message moves nothing here (§10.1 11.): this device's send moves the position from its POST response
    /// (`readOwnPost`), a post from my other device is followed by the server's read.updated, and a scheduled send
    /// (M12d) reads nothing on the server either.
    private func countUnread(_ message: MessageOut) {
        store.clearTyping(message.channelId, parentId: message.parentId, userId: message.senderId) // their message arrived
        guard let me = store.me, MessageState(message).countsAsUnread(meId: me.id) else { return }
        store.updateChannel(message.channelId) { state in
            guard message.seq > state.lastReadSeq else { return }
            if state.unreadCount == 0 { state.firstUnreadAt = message.createdAt } // §10.1 8.
            state.unreadCount += 1
            if message.mentionsMe(me) { state.mentionCount += 1 }
        }
        onBadge?(store.badgeCount)
    }

    /// A post this device created through its own endpoint (a poll): stored, and read like a send from the outbox
    /// (§10.1 11.; the server reads the channel up to it the same way). Before, a poll left the position where it was
    /// and the conversation where the reader was, as if it came from another device (testers, 2026-09-29).
    func postedFromHere(_ message: MessageOut) {
        store.upsertMessage(message)
        if message.parentId == nil {
            postedHere = message.id
            onPostedHere?(message.channelId)
        }
        readOwnPost(message, created: true)
    }

    /// §10.1 11.: the server read the channel up to my top-level post inside the send transaction; this device mirrors it
    /// from the POST response, and the post ends a 「ここから未読にする」 hold. A reply (also sent to the channel or not)
    /// moves only its thread's position.
    /// - A retry that found the post already stored (`created` false) read nothing now: that commit's read.updated (or
    ///   the bootstrap) carried its position, and a mark-as-unread may have lowered it since. Only the hold ends.
    /// - Rows from others after my post (their events came before this response) stay unread: they are counted again
    ///   from the rows held when every one of them is, and otherwise left to the server's read.updated. Zeroing them
    ///   let the next visible mark skip unread rows never shown.
    private func readOwnPost(_ message: MessageOut, created: Bool) {
        guard message.parentId == nil else { return }
        unreadHold[message.channelId] = nil
        guard created else { return }
        store.updateChannel(message.channelId) { state in state.lastReadSeq = max(state.lastReadSeq, message.seq) }
        guard let state = store.channel(message.channelId) else { return }
        if state.lastReadSeq >= state.lastSeq {
            store.updateChannel(message.channelId) { $0.unreadCount = 0; $0.mentionCount = 0; $0.firstUnreadAt = nil }
        } else if ReadGate.covers(state.oldestLoadedSeq, state.lastReadSeq) && ReadGate.reachesNewest(state) {
            let held = heldUnread(message.channelId, after: state.lastReadSeq)
            store.updateChannel(message.channelId) { $0.unreadCount = held.count; $0.mentionCount = held.mentions; $0.firstUnreadAt = held.firstAt }
        }
        onBadge?(store.badgeCount)
    }

    /// The counts after `after` from the rows held, as the server counts them (§10.1 12.): someone else's user messages
    /// in the timeline. Right only while every timeline row after `after` is held.
    private func heldUnread(_ channelId: String, after: Int) -> (count: Int, mentions: Int, firstAt: String?) {
        let me = store.me
        let later = store.messages(channelId).filter { ($0.seq ?? 0) > after && $0.countsAsUnread(meId: me?.id) }
        let mentions = me.map { me in later.filter { Self.mentionsMe($0, me) }.count } ?? 0
        return (later.count, mentions, later.first?.createdAt)
    }

    /// A held row addressed to me, with the same rule as live events, notification keywords included (§7.4).
    private static func mentionsMe(_ row: MessageState, _ me: UserMe) -> Bool {
        row.mentionAll || row.mentionedUserIds.contains(me.id) || NotifyKeywords.matches(row.body, me.notifyKeywords)
    }

    /// §10.6 (2026-10-09: a DM or a mention deleted before it was read kept its red badge, and tapping it showed
    /// nothing): the counts drop at once, by the shared rule (ReadGate.countsAfterDelete); what this device cannot tell
    /// (a mention it does not hold, the first unread gone) it asks the server. The activity badge is the server's, read
    /// again.
    private func uncountDeleted(_ channel: ChannelState, eventSeq: Int, _ message: MessageOut) {
        guard let me = store.me, message.senderId != me.id else { return }
        let row = store.message(channel.id, id: message.id)
        let held = row.map { (deleted: $0.deleted, mentionsMe: Self.mentionsMe($0, me)) }
        let next = ReadGate.countsAfterDelete(lastReadSeq: channel.lastReadSeq, countedTo: channel.lastSeq, unread: channel.unreadCount,
                                              mentions: channel.mentionCount, firstUnreadAt: channel.firstUnreadAt, eventSeq: eventSeq,
                                              message: message, held: held, meId: me.id)
        if next.unread != channel.unreadCount || next.mentions != channel.mentionCount || next.firstUnreadAt != channel.firstUnreadAt {
            store.updateChannel(channel.id) { $0.unreadCount = next.unread; $0.mentionCount = next.mentions; $0.firstUnreadAt = next.firstUnreadAt }
            if next.unread == 0 { onRead?(channel.id) }
        }
        onBadge?(store.badgeCount) // the app icon and this workspace's last known badge (WORKSPACES.md §6) follow
        if next.refetch { refetchCounts(channel.id, upTo: eventSeq) }
        // MOBILE_UI.md §6.4: a mention of me or a reply in a thread I follow leaves the activity badge (the server's count).
        let following = message.parentId.flatMap { store.threads[$0]?.state.following } ?? false
        if eventSeq > channel.lastSeq && (row == nil || held?.mentionsMe == true || following) { scheduleActivityRefresh() }
    }

    /// §10.6: channels whose counts are being read again; true when another refetch was asked meanwhile.
    private var countRefetches: [String: Bool] = [:]

    /// §10.6: the conversation's counts from the server, taken like read.updated (PUT /read {last_read_seq: 0} moves
    /// nothing and answers the read state). One request per channel at a time; a change that came meanwhile (a row
    /// counted on top of what the answer may already hold) asks once more, at most twice. `upTo`: the seq the live event
    /// asking it moves the channel to (its last seq has not moved yet).
    private func refetchCounts(_ channelId: String, upTo: Int = 0, attempt: Int = 0) {
        if countRefetches[channelId] != nil {
            countRefetches[channelId] = true
            return
        }
        guard status == .online else { return } // the next bootstrap brings them
        countRefetches[channelId] = false
        let before = max(store.channel(channelId)?.lastSeq ?? 0, upTo)
        let key = "counts:\(channelId)"
        pendingReads[key] = Task { [weak self] in
            guard let self else { return }
            do {
                let state = try await self.api.markRead(channelId: channelId, lastReadSeq: 0)
                _ = try? await self.enqueue { [self] in
                    guard let now = self.store.channel(channelId) else { return }
                    if now.lastSeq != before { self.countRefetches[channelId] = true }
                    self.applyReadState(channelId, state)
                }.value
            } catch {
                print("could not read the unread counts again; the next bootstrap brings them: \(error)")
            }
            let again = self.countRefetches[channelId] == true
            self.countRefetches[channelId] = nil
            self.pendingReads[key] = nil
            if again && attempt < 2 { self.refetchCounts(channelId, attempt: attempt + 1) }
        }
    }

    /// §10.6: a conversation opened with a count no held row backs (its unread rows were deleted and the counts missed
    /// it: a store persisted by an older build, a lost event) would keep its badge with nothing to read, and no row on
    /// screen could move the position. While every row after the read position is held, fewer held unread rows than
    /// counted asks the server for the counts (the position stays where it is, §10).
    /// A read of this device waiting or in flight moved the position ahead before its counts came: not checked then.
    private func settleStaleUnread(_ channelId: String) {
        guard store.unsentReads[channelId] == nil, pendingReads[channelId] == nil else { return }
        guard let channel = store.channel(channelId), channel.unreadCount > 0, ReadGate.reachesNewest(channel),
              ReadGate.covers(channel.oldestLoadedSeq, channel.lastReadSeq) else { return }
        if heldUnread(channelId, after: channel.lastReadSeq).count < channel.unreadCount { refetchCounts(channelId) }
    }

    /// M12e: open reminders; refreshed after every bootstrap.
    func loadReminders() async {
        guard let rows = try? await api.listReminders() else { return }
        store.replaceReminders(rows)
        onBadge?(store.badgeCount)  // it lands after the bootstrap's badge: the icon follows the fired count here too
    }

    /// M12e: a reminder just fired while the app is open (the push covers the background case).
    var onReminder: ((ReminderOut) -> Void)?
    /// M52: one of my calendar alarms just fired while the app is open (likewise): nil when the occurrence it is for is
    /// not known here (Review v0.1.22 #9), with the calendar's channel id.
    var onCalendarAlarm: ((CalendarEventOut?, String?) -> Void)?
    /// M56: task.assigned / task.due while the app is open (likewise).
    var onTaskNotice: ((TaskNotice) -> Void)?
    /// M73: canvas.mentioned while the app is open (likewise), when the conversation's level would push it.
    var onCanvasMention: ((CanvasMentioned, ChannelState) -> Void)?
    /// M122: wiki.mentioned / wiki.shared while the app is open (`true`: shared).
    var onWikiNotice: ((WikiNotice, Bool) -> Void)?
    /// M227: wiki.commented while the app is open.
    var onWikiComment: ((WikiCommentNotice) -> Void)?
    /// M112: reservation.notice while the app is open (the server pushes to phones not on screen).
    var onReservationNotice: ((ReservationNotice) -> Void)?
    /// M171: lending.notice while the app is open (the server pushes to phones not on screen).
    var onLendingNotice: ((LendingNotice) -> Void)?

    /// M12d: the pending scheduled messages; refreshed after every bootstrap (a reconnect may have missed events).
    func loadScheduled() async {
        if let rows = try? await api.listScheduled() { store.replaceScheduled(rows) }
    }

    /// 「すべて既読にする」 (M12a): the server moves every channel; the states apply like read.updated.
    func markAllRead() async throws {
        applyReadAll(try await api.readAll())
    }

    /// The rows a read-all answered with (M12a; L8's scope "times" too), applied like read.updated.
    func applyReadAll(_ rows: [ChannelReadStateOut]) {
        for row in rows {
            applyReadState(row.channelId, ReadStateOut(lastReadSeq: row.lastReadSeq, unreadCount: row.unreadCount, mentionCount: row.mentionCount,
                                                       firstUnreadAt: row.firstUnreadAt))
        }
        onBadge?(store.badgeCount)
    }

    private func applyReadState(_ channelId: String, _ state: ReadStateOut, allowDecrease: Bool = false) {
        guard store.channel(channelId) != nil else { return }
        // Advances merge with max (an event for an older PUT may arrive after a newer local mark);
        // a mark-as-unread (reason "set") moves the position down as well, and wins over a mark not sent yet.
        if allowDecrease || (store.unsentReads[channelId] ?? .max) <= state.lastReadSeq { store.setUnsentRead(channelId, nil) }
        store.updateChannel(channelId) {
            $0.lastReadSeq = allowDecrease ? state.lastReadSeq : max($0.lastReadSeq, state.lastReadSeq)
            $0.unreadCount = state.unreadCount
            $0.mentionCount = state.mentionCount
            $0.firstUnreadAt = state.firstUnreadAt
        }
        if state.unreadCount == 0 { onRead?(channelId) }
        onBadge?(store.badgeCount)
    }

    /// DMs always notify; channels when I am mentioned or take part in the thread (PUSH_NOTIFICATIONS.md §4).
    private func maybeNotify(_ message: MessageOut, _ channel: ChannelState, _ thread: ParentThread? = nil) {
        guard let me = store.me, message.senderId != me.id else { return }
        if store.isBlocked(message.senderId) { return } // M104: nothing from someone I blocked
        // Same rule as the server's PushPlanner: the channel's level (its own, else from my overall setting, M35);
        // "none", a mute until unmuted or a timed mute silences everything.
        let level = channel.pushLevel(me: me)
        if level == "none" || channel.isMuted { return }
        // A reply only in its thread: its followers and those it addresses, never after unfollowing it by hand (review
        // v0.1.18 #6; NotificationRules.notifies, the same vectors as the server).
        let following = message.parentId.flatMap { store.threads[$0]?.state.following }
        let facts = NotificationRules.facts(of: message, me: me, thread: thread, storedFollowing: following)
        if !NotificationRules.notifies(level: level, facts) { return }
        if isActive() && currentChannelId == channel.id { return }
        onNotify?(message, channel)
    }

    /// M73 (CANVAS.md §18.1): a save newly mentions me. The push's rule: not by me, a conversation I am in whose level
    /// is not none and that is not muted (a mention notifies at level mentions too). DND is the controller's.
    private func maybeNotifyCanvasMention(_ mention: CanvasMentioned) {
        guard let me = store.me, mention.byUserId != me.id, !store.isBlocked(mention.byUserId),
              let channel = store.channel(mention.channelId), channel.isMember else { return }
        if channel.pushLevel(me: me) == "none" || channel.isMuted { return }
        onCanvasMention?(mention, channel)
    }

    /// Opening a thread: fetch its replies (live ones keep arriving as timeline events). True only when the fetch
    /// succeeded: the thread is then complete and takes visible-range read marks (§10.2).
    @discardableResult
    func loadReplies(_ channelId: String, parentId: String) async -> Bool {
        var loaded = false
        _ = try? await enqueue { [self] in
            guard status == .online else { return }
            let replies: [MessageOut]
            do { replies = try await api.replies(messageId: parentId) } catch let error as ApiError where error.code == "message_not_found" {
                store.threadRootDeleted(channelId, parentId) // the root was deleted (THREADS.md): the thread is gone
                return
            }
            for reply in replies { store.upsertMessage(reply) }
            completeThreads[parentId] = channelId
            loaded = true
        }.value
        return loaded
    }

    /// §10.2: every reply of the thread has been fetched (live ones keep arriving after that).
    func threadComplete(_ parentId: String) -> Bool { completeThreads[parentId] != nil }

    /// The channel's local rows are gone (§7.3 reload, removed from it): its threads have to be fetched again.
    private func forgetThreads(of channelId: String) {
        guard completeThreads.values.contains(channelId) else { return }
        completeThreads = completeThreads.filter { $0.value != channelId }
    }

    // MARK: §7.7 the cap on held messages

    /// §7.7: a view of the channel's rows other than the open conversation (a thread) keeps them whole until the returned
    /// function releases it; only the first call releases, and the channel is trimmed then unless it is still shown.
    func viewing(_ channelId: String) -> @MainActor () -> Void {
        views[channelId, default: 0] += 1
        var released = false
        return { [weak self] in
            guard !released, let self else { return }
            released = true
            let left = (views[channelId] ?? 1) - 1
            if left > 0 {
                views[channelId] = left
            } else {
                views[channelId] = nil
                trimLater(channelId)
            }
        }
    }

    private func shown(_ channelId: String) -> Bool { channelId == currentChannelId || views[channelId] != nil }

    /// §7.7, in the queue: after any page still loading for the channel (a page landing after the trim would leave a gap).
    private func trimLater(_ channelId: String) {
        enqueue { [self] in trim(channelId) }
    }

    /// Live rows piling up in a channel nobody looks at: trimmed once they pass the cap by a margin (not on every row).
    private func trimIfFull(_ channelId: String) {
        if store.heldCount(channelId) > cachedMessagesPerChannel + Self.trimMargin { trim(channelId) }
    }

    /// Never on screen (§10.1 9.): checked when the queue gets here, as the channel may have been opened again meanwhile.
    private func trim(_ channelId: String) {
        guard !shown(channelId) else { return }
        // A thread whose older replies went is no longer complete (§10.2): opening it fetches them again.
        if store.trimMessages(channelId) { forgetThreads(of: channelId) }
    }

    // MARK: §7.3 catch_up

    /// No conversation is on screen any more (back to the channel list, or the threads / mentions / saved views): a
    /// 「ここから未読にする」 hold lasts only until its conversation is left (§10), and notifications cover every channel.
    func closeConversation() {
        currentChannelId = nil
        unreadHold = [:]
    }

    func openChannel(_ channelId: String) async {
        currentChannelId = channelId
        for held in unreadHold.keys where held != channelId { unreadHold[held] = nil }
        // A public channel I only browse has no timeline to catch up (its content needs membership).
        guard status == .online, store.channel(channelId)?.isMember == true else { return }
        Task { await loadLinks(channelId) }
        Task { await canvases.loadList(channelId) } // M45 (CANVAS.md §4.6)
        if let type = store.channel(channelId)?.channel.type, type == "public" || type == "private" {
            Task { await calendar.loadUpcoming(channelId) } // M52: 「このチャンネルの予定」's count (DMs have no shared calendar)
        }
        _ = try? await enqueue { [self] in
            guard let channel = store.channel(channelId), channel.isMember else { return }
            if channel.syncedSeq == nil || channel.oldestLoadedSeq == nil || (channel.syncedSeq ?? 0) < channel.lastSeq { try await catchUp(channelId) }
            settleStaleUnread(channelId)
            // Only the visible timeline advances read state.
        }.value
    }

    /// §10: move the local position at once (monotonic), then PUT after a debounce; the server's answer wins.
    /// 「ここから未読にする」: seq - 1 becomes the position here and on the server (mode=set) at once. Returns the position
    /// visible-range reads are held at (nil when nothing happened).
    @discardableResult
    func markUnread(_ channelId: String, seq: Int) -> Int? {
        guard status == .online, seq >= 1, let channel = store.channel(channelId), channel.isMember else { return nil }
        // §10.1 10.: moving the position forward reads the rows before `seq`, and unread rows this device never loaded may
        // be among them. Nothing moves and nothing is sent; visible-range reads only pause where they are.
        guard ReadGate.markUnreadOffered(channel, seq: seq) else {
            unreadHold[channelId] = channel.lastReadSeq
            return channel.lastReadSeq
        }
        let target = seq - 1
        unreadHold[channelId] = target
        pendingReads[channelId]?.cancel()
        store.setUnsentRead(channelId, nil) // an advance not sent yet must not undo this
        let later = heldUnread(channelId, after: target)
        store.updateChannel(channelId) { state in
            state.lastReadSeq = target
            state.unreadCount = later.count
            state.mentionCount = later.mentions
            state.firstUnreadAt = later.firstAt
        }
        onBadge?(store.badgeCount)
        pendingReads[channelId] = Task { [weak self] in
            guard let self else { return }
            self.pendingReads[channelId] = nil
            guard let state = try? await self.api.setReadPosition(channelId: channelId, lastReadSeq: target) else { return }
            _ = try? await self.enqueue { [self] in self.applyReadState(channelId, state, allowDecrease: true) }.value
        }
        return target
    }

    /// Visible-range marks (`force` false) do nothing until every unread row is held (§10.1): the rows on screen may be
    /// the newest page of many more unread ones this device never loaded. Explicit reads (「既読にする」) always apply.
    func markRead(_ channelId: String, seq: Int, force: Bool = false) {
        guard status == .online, isActive() else { return }
        if force { unreadHold[channelId] = nil } else if unreadHold[channelId] != nil { return }
        guard let channel = store.channel(channelId), channel.isMember, seq > channel.lastReadSeq else { return }
        if !force && !ReadGate.readRangeReady(channel) { return }
        store.updateChannel(channelId) { state in
            state.lastReadSeq = seq
            if seq >= state.lastSeq { state.unreadCount = 0; state.mentionCount = 0; state.firstUnreadAt = nil }
        }
        store.setUnsentRead(channelId, seq) // kept until the server has it (§10)
        onBadge?(store.badgeCount)
        pendingReads[channelId]?.cancel()
        let options = self.options
        pendingReads[channelId] = Task { [weak self] in
            await options.sleep(options.readDebounce)
            guard let self, !Task.isCancelled else { return }
            self.pendingReads[channelId] = nil
            await self.sendRead(channelId)
        }
    }

    /// PUT the remembered position. A temporary failure keeps it for the next connection (§10); a refusal
    /// (left the conversation) drops it.
    private func sendRead(_ channelId: String) async {
        guard let target = store.unsentReads[channelId] else { return }
        let state: ReadStateOut
        do {
            state = try await api.markRead(channelId: channelId, lastReadSeq: target)
        } catch {
            if let apiError = error as? ApiError, apiError.isRefused { store.setUnsentRead(channelId, nil) }
            return
        }
        if (store.unsentReads[channelId] ?? 0) <= target { store.setUnsentRead(channelId, nil) }
        _ = try? await enqueue { [self] in self.applyReadState(channelId, state) }.value
        scheduleActivityRefreshAfterRead() // the server has my read: the mentions it covers leave the activity badge (§6.4)
    }

    /// §10: bootstrap's read state is the server's; a position this device reached but could not send yet goes on
    /// top of it again (optimistically, as when it was marked) and is resent once connected.
    private func reapplyUnsentReads() {
        for (key, seq) in store.unsentReads where !key.hasPrefix(Self.threadReadPrefix) {
            guard let channel = store.channel(key), channel.isMember, seq > channel.lastReadSeq else {
                store.setUnsentRead(key, nil) // gone, or the server is already there
                continue
            }
            store.updateChannel(key) { state in
                state.lastReadSeq = seq
                if seq >= state.lastSeq { state.unreadCount = 0; state.mentionCount = 0; state.firstUnreadAt = nil }
            }
        }
    }

    /// After connecting: the read marks (channels and threads) that could not be sent before.
    private func resendReads() async {
        for (key, seq) in store.unsentReads where pendingReads[key] == nil {
            if key.hasPrefix(Self.threadReadPrefix) {
                let parentId = String(key.dropFirst(Self.threadReadPrefix.count))
                threadReadFloor[parentId] = max(threadReadFloor[parentId] ?? 0, seq)
                await sendThreadRead(parentId)
            } else {
                await sendRead(key)
            }
        }
    }

    /// Waits for debounced read marks (tests).
    func flushReads() async {
        for task in Array(pendingReads.values) { await task.value }
        await idle()
    }

    // MARK: followed threads (THREADS.md §5)

    /// The threads view opens (or switches filter): fetch the first page; `more` appends the next one.
    func loadThreads(filter: String, more: Bool = false) async {
        _ = try? await enqueue { [self] in
            guard status == .online else { return }
            let cursor = more && store.threadsFilter == filter ? store.threadsCursor : nil
            if more && cursor == nil { return }
            let page = try await api.threads(filter: filter, cursor: cursor, limit: options.threadPageSize)
            let items = page.items.map { ThreadItem(parent: $0.parent, state: floored($0.state), latestReplies: $0.latestReplies) }
            store.setThreadPage(filter: filter, items: items, cursor: page.nextCursor, append: cursor != nil, pageSize: options.threadPageSize)
            store.setThreadSummary(page.summary)
            onBadge?(store.badgeCount)
        }.value
    }

    /// A thread opened from a channel: fetch my relation to it (follow flag, read position).
    /// False when the state could not be fetched (offline, or the request failed): the thread view offers a retry.
    @discardableResult
    func loadThreadState(_ parentId: String, parent: MessageOut? = nil) async -> Bool {
        var loaded = false
        _ = try? await enqueue { [self] in
            guard status == .online else { return }
            applyThreadState(try await api.threadState(messageId: parentId), parent: parent)
            loaded = true
        }.value
        return loaded
    }

    /// The reply with `seq` was shown: the thread position moves now (monotonic) and is sent after a debounce.
    /// Ignored until the whole thread has been fetched (§10.2).
    func markThreadRead(_ parentId: String, seq: Int) {
        guard status == .online, isActive(), threadComplete(parentId) else { return }
        let current = max(store.threads[parentId]?.state.lastReadSeq ?? 0, threadReadFloor[parentId] ?? 0)
        guard seq > current else { return }
        threadReadFloor[parentId] = seq
        if var state = store.threads[parentId]?.state {
            let newest = store.replies(state.channelId, parentId: parentId).compactMap(\.seq).max() ?? 0
            state.lastReadSeq = seq
            if seq >= newest { state.unreadCount = 0; state.mentionCount = 0 }
            store.applyThreadState(state)
            onBadge?(store.badgeCount)
        }
        let key = Self.threadReadPrefix + parentId
        store.setUnsentRead(key, seq) // kept until the server has it (§10)
        pendingReads[key]?.cancel()
        let options = self.options
        pendingReads[key] = Task { [weak self] in
            await options.sleep(options.readDebounce)
            guard let self, !Task.isCancelled else { return }
            self.pendingReads[key] = nil
            await self.sendThreadRead(parentId)
        }
    }

    private func sendThreadRead(_ parentId: String) async {
        let key = Self.threadReadPrefix + parentId
        guard let target = store.unsentReads[key] else { return }
        let state: ThreadState
        do {
            state = try await api.markThreadRead(messageId: parentId, lastReadSeq: target)
        } catch {
            if let apiError = error as? ApiError, apiError.isRefused { store.setUnsentRead(key, nil) }
            return
        }
        if (store.unsentReads[key] ?? 0) <= target { store.setUnsentRead(key, nil) }
        _ = try? await enqueue { [self] in
            self.applyThreadState(state) // the position reached here stays even when the server keeps none (not followed)
            self.onBadge?(self.store.badgeCount)
        }.value
        scheduleActivityRefreshAfterRead() // the replies and mentions read here leave the activity badge (MOBILE_UI.md §6.4)
    }

    /// False when nothing changed (offline, or the request failed): the caller tells the reader.
    @discardableResult
    func setThreadFollow(_ parentId: String, following: Bool) async -> Bool {
        var done = false
        _ = try? await enqueue { [self] in
            guard status == .online else { return }
            applyThreadState(try await api.setThreadFollow(messageId: parentId, following: following))
            onBadge?(store.badgeCount)
            done = true
        }.value
        return done
    }

    /// 「スレッド」's 「すべて既読にする」 (THREADS.md §3.2). Every followed row held here reads at once (to the newest reply held
    /// for it, if further) and the badge drops to 0; the server's answer then applies as threads.read_all does. On a
    /// failure the rows not changed meanwhile and the badge go back (and the server is asked again a moment later, for
    /// whatever changed meanwhile), and the error is the caller's to show.
    func markAllThreadsRead() async throws {
        let summaryBefore = store.threadSummary
        var before: [String: ThreadState] = [:]
        var shown: [String: ThreadState] = [:]
        for (id, entry) in store.threads where entry.state.following {
            var state = entry.state
            let newest = store.replies(state.channelId, parentId: id).compactMap(\.seq).max() ?? 0
            state.lastReadSeq = max(state.lastReadSeq, newest)
            state.unreadCount = 0
            state.mentionCount = 0
            guard state != entry.state else { continue }
            before[id] = entry.state
            shown[id] = state
            store.applyThreadState(state)
        }
        let cleared = ThreadSummary(unreadCount: 0, mentionCount: 0)
        store.setThreadSummary(cleared)
        onBadge?(store.badgeCount)
        let out: ThreadsReadAllOut
        do {
            out = try await api.readAllThreads()
        } catch {
            for (id, state) in before where store.threads[id]?.state == shown[id] { store.applyThreadState(state) }
            // The rows put back moved the summary with them (Store.applyThreadState counts a row's unread in and out),
            // so it is the held rows' count now, not the server's (which counts the threads not held here too): the
            // summary from before, as Android's restoreThreadsReadAll; the refresh then takes the server's word again.
            store.setThreadSummary(summaryBefore)
            onBadge?(store.badgeCount)
            scheduleThreadRefresh()
            throw error
        }
        applyThreadsReadAll(out)
        // The replies and mentions read here leave the activity badge (MOBILE_UI.md §6.4), now rather than after the event.
        if (store.activity?.unreadCount ?? 0) > 0 {
            activityRefreshTask?.cancel()
            await refreshActivity()
        }
    }

    /// POST /threads/read-all's answer or threads.read_all (THREADS.md §3.2): each listed thread held here moves forward
    /// only (never below this device's position or read floor) and takes the counts after the move; the badge is the
    /// summary. The activity dots follow the thread positions (ActivityRules.conversationRead).
    func applyThreadsReadAll(_ out: ThreadsReadAllOut) {
        for row in out.threads {
            guard var state = store.threads[row.parentId]?.state else { continue }
            if row.lastReadSeq >= state.lastReadSeq {
                state.lastReadSeq = row.lastReadSeq
                state.unreadCount = row.unreadCount
                state.mentionCount = row.mentionCount
            } else {
                // This device read further: the server's counts are from an older position.
                state.unreadCount = min(state.unreadCount, row.unreadCount)
                state.mentionCount = min(state.mentionCount, row.mentionCount)
            }
            applyThreadState(state)
        }
        store.setThreadSummary(out.summary)
        onBadge?(store.badgeCount)
    }

    /// §10.2: a thread's state from the server (thread.updated, GET state, the threads list, the PUT read and follow
    /// responses) never takes its read position below what this device reached there, debounced or unsent PUTs
    /// included. An older position puts the first unread reply above the screen again: the open thread drops its anchor
    /// and replies already read show as unread.
    private func floored(_ state: ThreadState) -> ThreadState {
        guard let floor = threadReadFloor[state.parentId], floor > state.lastReadSeq else { return state }
        var state = state
        state.lastReadSeq = floor
        // As markThreadRead counts it: every reply held is read when the thread is complete.
        let newest = store.replies(state.channelId, parentId: state.parentId).compactMap(\.seq).max() ?? 0
        if threadComplete(state.parentId) && floor >= newest { state.unreadCount = 0; state.mentionCount = 0 }
        return state
    }

    private func applyThreadState(_ state: ThreadState, parent: MessageOut? = nil) {
        store.applyThreadState(floored(state), parent: parent)
    }

    private func scheduleThreadRefresh() {
        threadRefreshTask?.cancel()
        let options = self.options
        threadRefreshTask = Task { [weak self] in
            await options.sleep(options.threadRefresh)
            guard let self, !Task.isCancelled, self.status == .online else { return }
            await self.refreshThreads()
        }
    }

    /// Re-read the badge (and the open list) from the server; cheap, and always consistent.
    func refreshThreads() async {
        if store.threadsLoaded {
            await loadThreads(filter: store.threadsFilter)
        } else if let page = try? await api.threads(filter: "unread", cursor: nil, limit: 1) {
            store.setThreadSummary(page.summary)
            onBadge?(store.badgeCount)
        }
    }

    // MARK: activity (M39, MOBILE_UI.md §7.2)

    /// The events that may move the activity badge collapse into one GET /activity/summary a moment later. Nothing to
    /// do for a server before M39 (no summary held).
    private func scheduleActivityRefresh() {
        guard api is ActivityApi, store.activity != nil else { return }
        activityRefreshTask?.cancel()
        let options = self.options
        activityRefreshTask = Task { [weak self] in
            await options.sleep(options.activityRefresh)
            guard let self, !Task.isCancelled, self.status == .online else { return }
            await self.refreshActivity()
        }
    }

    /// MOBILE_UI.md §6.4 (2026-10-06): a read position of mine moved, so mentions and replies read in their conversation
    /// may leave the badge. A position moving forward cannot lower a badge already at 0 (every post of mine moves mine):
    /// fetched only when it shows something, or when a position moved back (「ここから未読にする」).
    private func scheduleActivityRefreshAfterRead(movedBack: Bool = false) {
        guard movedBack || (store.activity?.unreadCount ?? 0) > 0 else { return }
        scheduleActivityRefresh()
    }

    /// The activity badge from the server; a failure waits for the next event or bootstrap.
    func refreshActivity() async {
        guard let api = api as? ActivityApi, store.activity != nil else { return }
        if let summary = try? await api.activitySummary() { store.setActivity(summary) }
    }

    /// Everything in the activity up to `readAt` is read (「すべて既読にする」). The server only moves it forward; its
    /// answer is the new badge, and my other devices get activity.read. Being on screen reads nothing (MOBILE_UI.md §6.4,
    /// 2026-10-07).
    func markActivityRead(_ readAt: String) async throws {
        guard let api = api as? ActivityApi else { return }
        activityRefreshTask?.cancel()
        store.setActivity(try await api.markActivityRead(readAt: readAt))
    }

    /// 2026-10-07 (MOBILE_UI.md §6.4 「開いたら既読」): I opened these activity items. Their dots go at once, read as they
    /// were shown (up to their `at`, not this device's clock, which may be ahead of the server's; activity.items_read
    /// brings the server's time). The server's answer is the new badge. False: nothing to send (no item carries the
    /// server's id: a server before it, whose rows wait for the read position).
    @discardableResult
    func markActivityItemsRead(_ items: [(id: String, at: String)]) async throws -> Bool {
        guard let api = api as? ActivityApi, !items.isEmpty else { return false }
        for item in items { store.noteActivityItemsRead([item.id], readAt: item.at) }
        activityRefreshTask?.cancel()
        store.setActivity(try await api.markActivityItemsRead(itemIds: items.map(\.id)))
        return true
    }

    /// Waits for the debounced activity refresh (tests).
    func flushActivity() async {
        await activityRefreshTask?.value
    }

    /// Waits for the debounced thread refresh and read marks (tests).
    func flushThreads() async {
        await threadRefreshTask?.value
        await flushReads()
    }

    /// §7.3, and §7.4 for the count: the unread count covers the rows up to `countedTo` (the bootstrap's and the live
    /// events'); what the catch-up brings past it, up to the new synced seq, is counted here — their events were lost,
    /// and nothing else counts them until the next bootstrap. The channel's last seq when not given (a reconnect's
    /// catch-up after the bootstrap counted everything).
    func catchUp(_ channelId: String, countedTo: Int? = nil) async throws {
        guard let channel = store.channel(channelId) else { return }
        let counted = countedTo ?? channel.lastSeq
        var brought: [String: MessageOut] = [:]
        try await catchUpRows(channelId, into: &brought)
        let synced = store.channel(channelId)?.syncedSeq ?? counted
        for message in brought.values.filter({ $0.seq > counted && $0.seq <= synced }).sorted(by: { $0.seq < $1.seq }) { countUnread(message) }
        // §10.6: a counted row deleted while the events were lost came back as a tombstone; whether it mentioned me went
        // with its body, so the server says what is left.
        guard let after = store.channel(channelId), after.unreadCount > 0 else { return }
        let meId = store.me?.id
        if brought.values.contains(where: { $0.deleted && $0.seq <= counted && $0.updatedSeq > counted && $0.seq > after.lastReadSeq && ReadGate.countableRow($0, meId: meId) }) {
            refetchCounts(channelId)
        }
    }

    private func catchUpRows(_ channelId: String, into brought: inout [String: MessageOut]) async throws {
        catchUps += 1
        guard var channel = store.channel(channelId) else { return }
        // Far behind, or a timeline stored before its window was tracked: read the newest page again (§7.3).
        if let synced = channel.syncedSeq, channel.lastSeq - synced > options.gapLimit || channel.oldestLoadedSeq == nil {
            store.clearMessages(channelId)
            forgetThreads(of: channelId)
            store.updateChannel(channelId) { $0.syncedSeq = nil; $0.oldestLoadedSeq = nil; $0.hasOlder = true }
            channel = store.channel(channelId) ?? channel
            reloads += 1
        }
        guard var since = channel.syncedSeq else {
            let page = try await api.history(channelId: channelId, beforeSeq: nil, limit: options.pageSize)
            for message in page.messages { store.upsertMessage(message); brought[message.id] = message }
            store.updateChannel(channelId) { state in
                state.syncedSeq = page.channelLastSeq
                state.lastSeq = max(state.lastSeq, page.channelLastSeq)
                state.hasOlder = page.hasMore && !page.messages.isEmpty
                state.oldestLoadedSeq = state.hasOlder ? page.messages.map(\.seq).min() : 0 // the window starts with this page
            }
            return
        }
        while true {
            let delta = try await api.delta(channelId: channelId, sinceSeq: since, limit: options.deltaLimit)
            for message in delta.messages { store.upsertMessage(message); brought[message.id] = message } // by id: a row changed between two pages counts once
            since = delta.nextSinceSeq
            store.updateChannel(channelId) { $0.syncedSeq = since; $0.lastSeq = max($0.lastSeq, since) }
            if !delta.hasMore { return }
        }
    }

    /// Scroll-up pagination (§7.3): the page before the window's first seq, which then grows by that page.
    /// Rows stored outside the window (older ones that arrived on their own) never serve as the cursor.
    func loadOlder(_ channelId: String) async {
        _ = try? await enqueue { [self] in
            guard status == .online else { return }
            guard let channel = store.channel(channelId), channel.isMember, channel.hasOlder, let oldest = channel.oldestLoadedSeq, oldest > 0 else { return }
            prepend(channelId, try await api.history(channelId: channelId, beforeSeq: oldest, limit: options.pageSize), before: oldest)
        }.value
    }

    /// A page read before the window's start joins the window: one rule for scrolling up and 「最初の未読へ」.
    private func prepend(_ channelId: String, _ page: HistoryOut, before oldest: Int) {
        for message in page.messages { store.upsertMessage(message) }
        store.updateChannel(channelId) { state in
            state.hasOlder = page.hasMore && !page.messages.isEmpty
            state.oldestLoadedSeq = state.hasOlder ? min(oldest, page.messages.map(\.seq).min() ?? oldest) : 0
        }
    }

    /// Visible-range marks may move the read position (§10.1).
    func readRangeReady(_ channelId: String) -> Bool { store.channel(channelId).map(ReadGate.readRangeReady) ?? false }

    /// 「最初の未読へ」 (§10.1 6.): pages backwards from the window's start, as scrolling up does, until every row after the
    /// read position (as it was when pressed) is held; at most jumpMaxPages pages per press, and a press again continues.
    /// Paging backwards keeps the one contiguous window, so nothing else changes. True when the range is held.
    func loadFirstUnread(_ channelId: String) async throws -> Bool {
        guard let target = store.channel(channelId)?.lastReadSeq else { return false } // when pressed, not when the queue gets to it
        var covered = false
        try await enqueue { [self] in
            var pages = 0
            while let channel = store.channel(channelId), !ReadGate.covers(channel.oldestLoadedSeq, target), channel.hasOlder,
                  let oldest = channel.oldestLoadedSeq, oldest > 0, pages < ReadGate.jumpMaxPages, status == .online, currentChannelId == channelId {
                prepend(channelId, try await api.history(channelId: channelId, beforeSeq: oldest, limit: ReadGate.jumpPageSize), before: oldest)
                pages += 1
            }
            covered = ReadGate.covers(store.channel(channelId)?.oldestLoadedSeq, target)
        }.value
        return covered
    }

    // MARK: §9 optimistic send

    func send(_ channelId: String, body: String, clientMsgId: String? = nil, parentId: String? = nil, attachmentIds: [String] = [],
              options sendOptions: SendOptions = SendOptions()) async {
        let clientMsgId = clientMsgId ?? options.newId()
        let createdAt = options.now()
        let shared = sendOptions.alsoInChannel && parentId != nil // M15c: only replies can also go to the channel
        let priority = parentId == nil ? sendOptions.priority : nil // M15e: top-level posts only
        let ackRequested = parentId == nil && sendOptions.ackRequested
        store.addOutbox(OutboxItem(clientMsgId: clientMsgId, channelId: channelId, body: body, createdAt: createdAt, failed: nil, parentId: parentId,
                                   attachmentIds: attachmentIds, alsoInChannel: shared ? true : nil, priority: priority,
                                   ackRequested: ackRequested ? true : nil))
        store.putPlaceholder(MessageState(placeholderFor: clientMsgId, channelId: channelId, senderId: store.me?.id ?? "", body: body, createdAt: createdAt,
                                          parentId: parentId, alsoInChannel: shared, priority: priority, ackRequested: ackRequested))
        if parentId == nil { onPostedHere?(channelId) }
        await flushOutbox()
    }

    /// 「再送」 on one failed message: that message only (others stay failed until their own 再送).
    func retryFailed(_ clientMsgId: String) async {
        if store.outbox.contains(where: { $0.clientMsgId == clientMsgId && $0.failed != nil }) {
            store.markOutboxFailed(clientMsgId, reason: nil)
        }
        await flushOutbox()
    }

    func discardFailed(_ clientMsgId: String) {
        guard let item = store.outbox.first(where: { $0.clientMsgId == clientMsgId }) else { return }
        var tombstone = MessageState(placeholderFor: clientMsgId, channelId: item.channelId, senderId: "", body: "", createdAt: "")
        tombstone.clientMsgId = nil
        tombstone.updatedSeq = Int.max
        tombstone.deleted = true
        store.upsertMessage(tombstone)
        store.removeOutbox(clientMsgId)
    }

    /// Sends queued messages one at a time, in order (§9). The queue is read again for every item, so whatever is
    /// added meanwhile goes out in the same run. A refused item (4xx) stays as failed and the next one is tried;
    /// a temporary failure (429 / 5xx / network) pauses the queue until the backoff timer, while connected, or the
    /// next connection.
    func flushOutbox() async {
        if flushing {
            flushAgain = true
            return
        }
        guard status == .online else { return }
        flushing = true
        flushAgain = false
        var paused = false
        while status == .online, let item = store.outbox.first(where: { $0.failed == nil }) {
            do {
                let (message, created) = try await api.postMessage(channelId: item.channelId, clientMsgId: item.clientMsgId, body: item.body, parentId: item.parentId,
                                                             attachmentIds: item.attachmentIds,
                                                             options: SendOptions(alsoInChannel: item.alsoInChannel ?? false, priority: item.priority,
                                                                                  ackRequested: item.ackRequested ?? false))
                store.upsertMessage(message)
                store.removeOutbox(item.clientMsgId)
                readOwnPost(message, created: created)
                outboxRetryAttempt = 0
            } catch let error as ApiError where error.isRefused {
                store.markOutboxFailed(item.clientMsgId, reason: error.code) // persisted: still 「送信に失敗」 after a restart
            } catch {
                paused = true
                break
            }
        }
        flushing = false
        if paused {
            scheduleOutboxRetry()
        } else if flushAgain {
            await flushOutbox()
        }
    }

    /// §9: 2 s, 4 s … 30 s between attempts while connected; a new connection flushes the queue anyway.
    private func scheduleOutboxRetry() {
        guard status == .online, outboxRetryTask == nil else { return }
        outboxRetryAttempt += 1
        let delay = min(options.outboxRetryMin * pow(2, Double(outboxRetryAttempt - 1)), options.outboxRetryMax)
        outboxRetryTask = Task { [weak self] in
            // A real clock: the injectable `sleep` is stubbed in tests, and a stubbed timer would spin.
            try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
            guard let self, !Task.isCancelled else { return }
            self.outboxRetryTask = nil
            await self.flushOutbox()
        }
    }
}
