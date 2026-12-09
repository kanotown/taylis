import XCTest
@testable import ChikuwaChat

@MainActor
final class SyncEngineTests: XCTestCase {
    struct World {
        let server: FakeServer
        let alice: UserPublic
        let bob: UserPublic
        let channel: ChannelOut
        let store: Store
        let engine: SyncEngine
        let api: FakeServer.Api
    }

    private var notifications: [String] = []

    private func makeWorld(hold: Bool = false, heartbeat: TimeInterval? = nil, outboxRetry: TimeInterval = 2) -> World {
        let server = FakeServer()
        let alice = server.addUser("alice")
        let bob = server.addUser("bob")
        let channel = server.createChannel("general", ownerId: alice.id)
        server.join(channel.id, bob.id)
        let store = Store()
        var options = EngineOptions()
        options.pageSize = 3
        options.gapLimit = 5
        options.reconnectMin = 0
        options.sleep = { _ in }
        options.random = { 0.5 }
        options.heartbeatInterval = heartbeat
        options.outboxRetryMin = outboxRetry
        options.outboxRetryMax = outboxRetry * 8
        let api = server.api(for: bob.id)
        let engine = SyncEngine(api: api, connect: server.connector(for: bob.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "token" }, options: options)
        engine.isActive = { false }
        engine.onNotify = { [weak self] message, _ in self?.notifications.append(message.body) }
        server.holdEvents = hold
        return World(server: server, alice: alice, bob: bob, channel: channel, store: store, engine: engine, api: api)
    }

    private func settle(_ engine: SyncEngine) async {
        for _ in 0..<50 {
            await engine.idle()
            await Task.yield()
        }
    }

    /// Waits until the engine is connected again (after a drop), then for what the connection started.
    private func waitOnline(_ engine: SyncEngine) async {
        for _ in 0..<50 where engine.status != .online { await settle(engine) }
        await engine.flushReads()
        await settle(engine)
    }

    func testConversationDraftsPersistSeparatelyIncludingAttachments() {
        let store = Store()
        let attachment = AttachmentOut(id: "a", filename: "note.txt", contentType: "text/plain", sizeBytes: 4,
            width: nil, height: nil, hasThumbnail: false, status: "pending", createdAt: "")
        store.setDraft("c1") { $0.text = "channel"; $0.attachments = [attachment] }
        store.setDraft("c1", parentId: "p1") { $0.text = "thread" }
        store.setDraft("c2") { $0.text = "other" }
        store.trackUpload("c1", delta: 1)
        let restored = Store.fromSnapshot(store.snapshot())
        XCTAssertEqual(restored.draft("c1").attachments, [attachment])
        XCTAssertEqual(restored.draft("c1", parentId: "p1").text, "thread")
        XCTAssertEqual(restored.draft("c2").text, "other")
        XCTAssertEqual(restored.uploading("c1"), 0)
        restored.setDraft("c1") { $0 = Draft() }
        let reloaded = Store.fromSnapshot(restored.snapshot()).draft("c1")
        XCTAssertEqual(reloaded.text, "")
        XCTAssertEqual(reloaded.attachments, [])
        XCTAssertTrue(reloaded.isDirty) // M15d: the delete still has to reach the server
        XCTAssertEqual(restored.draft("c1", parentId: "p1").text, "thread")
    }

    /// PUSH_NOTIFICATIONS.md §4.1: the server counts a new connection as in use; one from the background says it is not
    /// at once, not a heartbeat later (the reader's pushes were held back meanwhile).
    func testAConnectionNotInUseSaysSoAtOnce() async throws {
        for active in [false, true] {
            let w = makeWorld()
            w.engine.isActive = { active }
            await w.engine.start()
            await settle(w.engine)
            XCTAssertEqual(w.server.sockets.first?.pings, active ? [] : [false])
            w.engine.stop()
        }
    }

    /// §7.4 (M28e, the Android rule): a live gap's catch-up counts every unread row it brings, once, so the count
    /// matches the server's — before, only the event that showed the gap was counted and the lost rows waited for the
    /// next bootstrap.
    func testALiveGapCountsEveryRowItsCatchUpBringsOnce() async throws {
        let w = makeWorld()
        for i in 1...3 { try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m\(i)") }
        _ = try w.server.markRead(userId: w.bob.id, channelId: w.channel.id, seq: 3)
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 0)
        w.server.sockets.forEach { $0.dropNext = 1 }
        let lost = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "lost").0 // 4, its event lost
        _ = try w.server.react(channelId: w.channel.id, userId: w.alice.id, messageId: lost.id, emoji: "👍", present: true) // 5: a gap, no new row
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id)?.syncedSeq, 5)
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 1)
        XCTAssertEqual(w.server.readState(userId: w.bob.id, channelId: w.channel.id).unreadCount, 1)
        w.server.sockets.forEach { $0.dropNext = 1 }
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "lost too") // 6, lost
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "opens the gap") // 7
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "live") // 8
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id)?.syncedSeq, 8)
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 4)
        XCTAssertEqual(w.server.readState(userId: w.bob.id, channelId: w.channel.id).unreadCount, 4)
        w.engine.stop()
    }

    func testOpeningDoesNotReadAndBackgroundReadIsIgnored() async throws {
        let w = makeWorld()
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "unseen")
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 1)
        w.engine.markRead(w.channel.id, seq: 1)
        XCTAssertEqual(w.store.channel(w.channel.id)?.lastReadSeq, 0)
        w.engine.stop()
        w.engine.isActive = { true }
        w.engine.markRead(w.channel.id, seq: 1)
        XCTAssertEqual(w.store.channel(w.channel.id)?.lastReadSeq, 0)
        await w.engine.send(w.channel.id, body: "offline send")
        XCTAssertEqual(w.store.outbox.count, 1)
        await w.engine.start()
        await settle(w.engine)
        XCTAssertEqual(w.store.outbox.count, 0)
        w.engine.stop()
    }

    func testSessionRestorationRetriesTemporaryFailure() async {
        let w = makeWorld()
        var attempts = 0
        w.store.setDraft("c1") { $0.text = "offline draft" }
        w.engine.prepareConnection = { _ in
            attempts += 1
            if attempts == 1 { throw ApiError.network(URLError(.notConnectedToInternet)) }
        }
        await w.engine.start()
        await settle(w.engine)
        XCTAssertEqual(w.engine.status, .online)
        XCTAssertEqual(attempts, 2)
        XCTAssertEqual(w.store.draft("c1").text, "offline draft")
        w.engine.stop()
    }

    func testRevokedSessionDuringRestorationSignsOut() async {
        let w = makeWorld()
        w.engine.prepareConnection = { _ in throw ApiError.api(status: 401, code: "session_revoked", message: "revoked") }
        await w.engine.start()
        XCTAssertEqual(w.engine.status, .signedOut)
        w.engine.stop()
    }

    func testAppliesLiveEditsDeletionsAndReactions() async throws {
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        let (m1, _) = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m1")
        let (m2, _) = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m2")
        await settle(w.engine)
        try w.server.edit(channelId: w.channel.id, userId: w.alice.id, messageId: m1.id, body: "m1 edited")
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m1 edited", "m2"])
        XCTAssertNotNil(w.store.messages(w.channel.id).first?.editedAt)
        try w.server.react(channelId: w.channel.id, userId: w.bob.id, messageId: m2.id, emoji: "👍", present: true)
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).last?.reactions.map(\.emoji), ["👍"])
        XCTAssertEqual(w.store.messages(w.channel.id).last?.reactedBy(w.bob.id, "👍"), true)
        try w.server.react(channelId: w.channel.id, userId: w.bob.id, messageId: m2.id, emoji: "👍", present: false)
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).last?.reactions.count, 0)
        try w.server.delete(channelId: w.channel.id, userId: w.alice.id, messageId: m2.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m1 edited"])
        XCTAssertEqual(w.store.channel(w.channel.id)?.syncedSeq, 6)
        w.engine.stop()
    }

    func testChannelMentionsNotify() async throws {
        let w = makeWorld()
        await w.engine.start()
        await settle(w.engine)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "plain")
        await settle(w.engine)
        XCTAssertEqual(notifications, [])
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "hey <@\(w.bob.id)>")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "<!channel> all")
        await settle(w.engine)
        XCTAssertEqual(notifications, ["hey <@\(w.bob.id)>", "<!channel> all"])
        w.engine.stop()
    }

    /// M35: the overall setting decides what a channel without a level of its own notifies me of; the channel's own
    /// level and 「ミュート」 arrive with notification_preference.updated (the old payload shape still works).
    func testTheOverallSettingAndTheChannelsOwnLevelDecideLocalNotifications() async throws {
        let w = makeWorld()
        w.server.notificationDefault[w.bob.id] = "all"
        await w.engine.start()
        await settle(w.engine)
        XCTAssertEqual(w.store.me?.overallNotification, "all")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "plain 1")
        await settle(w.engine)
        XCTAssertEqual(notifications, ["plain 1"])  // follows the overall "all"

        let id = w.channel.id
        w.server.emitNotificationPreference(w.bob.id, ["channel_id": .string(id), "level": .string("mentions"), "muted_until": .null,
                                                       "follows_default": .bool(false), "muted": .bool(false)])
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(id)?.ownNotificationLevel, "mentions")
        try w.server.post(channelId: id, senderId: w.alice.id, body: "plain 2")
        try w.server.post(channelId: id, senderId: w.alice.id, body: "hey <@\(w.bob.id)>")
        await settle(w.engine)
        XCTAssertEqual(notifications, ["plain 1", "hey <@\(w.bob.id)>"])

        // Muted until unmuted: nothing notifies, and only mentions count as unread.
        w.server.emitNotificationPreference(w.bob.id, ["channel_id": .string(id), "level": .string("all"), "muted_until": .null,
                                                       "follows_default": .bool(true), "muted": .bool(true)])
        await settle(w.engine)
        let muted = try XCTUnwrap(w.store.channel(id))
        XCTAssertNil(muted.ownNotificationLevel)
        XCTAssertTrue(muted.isMuted)
        try w.server.post(channelId: id, senderId: w.alice.id, body: "again <@\(w.bob.id)>")
        await settle(w.engine)
        XCTAssertEqual(notifications.count, 2)

        // A server before M35: no follows_default / muted, the level counts as the channel's own.
        w.server.emitNotificationPreference(w.bob.id, ["channel_id": .string(id), "level": .string("none"), "muted_until": .null])
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(id)?.ownNotificationLevel, "none")
        XCTAssertEqual(w.store.channel(id)?.channel.notification?.muted, false)
        XCTAssertEqual(w.store.channel(id)?.isMuted, true)
        w.engine.stop()
    }

    func testTheOverallSettingNoneSilencesEvenMentions() async throws {  // M35
        let w = makeWorld()
        w.server.notificationDefault[w.bob.id] = "none"
        await w.engine.start()
        await settle(w.engine)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "hey <@\(w.bob.id)>")
        await settle(w.engine)
        XCTAssertEqual(notifications, [])
        // Pushes only: the mention is still unread and not muted.
        XCTAssertEqual(w.store.channel(w.channel.id)?.isMuted, false)
        XCTAssertEqual(w.store.channel(w.channel.id)?.hasUnread(me: w.store.me), true)
        w.engine.stop()
    }

    func testMyNotificationKeywordsCountAsMentionsHere() async throws {  // M16a: keyword hits stay on the server
        let w = makeWorld()
        w.server.notifyKeywords[w.bob.id] = ["Deploy", "リリース"]
        await w.engine.start()
        await settle(w.engine)
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "plain")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "the deploy is done")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "明日リリースします")
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.unreadCount, $0.mentionCount] }, [3, 2])
        XCTAssertEqual(notifications, ["the deploy is done", "明日リリースします"])
        w.engine.markUnread(w.channel.id, seq: 1) // recounted here with the same rule
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.unreadCount, $0.mentionCount] }, [3, 2])
        await w.engine.flushReads()
        w.engine.stop()
    }

    func testMarkUnreadMovesBackHoldsVisibleMarkingAndFollowsOtherDevices() async throws {
        let w = makeWorld()
        w.engine.isActive = { true }
        for body in ["m1", "m2", "m3"] { try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: body) }
        await w.engine.start()
        await settle(w.engine)
        await w.engine.openChannel(w.channel.id)
        w.engine.markRead(w.channel.id, seq: 3)
        await w.engine.flushReads()
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 0)

        w.engine.markUnread(w.channel.id, seq: 2) // 「ここから未読にする」 on m2
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.lastReadSeq, $0.unreadCount] }, [1, 2])
        await w.engine.flushReads()
        await settle(w.engine)
        XCTAssertEqual(w.server.readState(userId: w.bob.id, channelId: w.channel.id).lastReadSeq, 1)
        w.engine.markRead(w.channel.id, seq: 3) // visible-range marking is on hold
        await w.engine.flushReads()
        XCTAssertEqual(w.store.channel(w.channel.id)?.lastReadSeq, 1)
        w.engine.markRead(w.channel.id, seq: 3, force: true) // an explicit read overrides the hold
        await w.engine.flushReads()
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id)?.lastReadSeq, 3)

        try w.server.markRead(userId: w.bob.id, channelId: w.channel.id, seq: 0, mode: "set") // another device
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.lastReadSeq, $0.unreadCount] }, [0, 3])
        // A plain advance event behind the local position (an older PUT of ours) must not lower it.
        w.engine.markRead(w.channel.id, seq: 3)
        try w.server.markRead(userId: w.bob.id, channelId: w.channel.id, seq: 2)
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id)?.lastReadSeq, 3)
        await w.engine.flushReads()
        w.engine.stop()
    }

    func testUnreadCountsFollowReadsAcrossDevices() async throws {
        let w = makeWorld()
        w.engine.isActive = { true }
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m1")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m2")
        await w.engine.start()
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 2)
        await w.engine.openChannel(w.channel.id) // visible rows mark read only once the unread ones are loaded (§10.1)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "hey <@\(w.bob.id)>")
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.unreadCount, $0.mentionCount] }, [3, 1])
        w.engine.markRead(w.channel.id, seq: 2)
        await w.engine.flushReads()
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.lastReadSeq, $0.unreadCount, $0.mentionCount] }, [2, 1, 1])
        try w.server.markRead(userId: w.bob.id, channelId: w.channel.id, seq: 3) // another device of bob
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.lastReadSeq, $0.unreadCount, $0.mentionCount] }, [3, 0, 0])
        w.engine.markRead(w.channel.id, seq: 1) // stale: ignored
        await w.engine.flushReads()
        XCTAssertEqual(w.store.channel(w.channel.id)?.lastReadSeq, 3)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m4")
        await settle(w.engine)
        await w.engine.openChannel(w.channel.id)
        await w.engine.send(w.channel.id, body: "mine")
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.lastReadSeq, $0.unreadCount, $0.mentionCount] }, [5, 0, 0])
        w.engine.stop()
    }

    func testPriorityAndAckRequestSurviveTheOutboxOnTopLevelPostsOnly() async throws {  // M15e
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        w.api.pendingFailure = ApiError.network(URLError(.notConnectedToInternet)) // the first attempt fails: the flags must survive the retry
        await w.engine.send(w.channel.id, body: "本番を止めます", options: SendOptions(priority: "urgent", ackRequested: true))
        XCTAssertEqual(w.store.outbox.first?.priority, "urgent")
        XCTAssertEqual(w.store.outbox.first?.ackRequested, true)
        await w.engine.flushOutbox()
        await settle(w.engine)
        let sent = try XCTUnwrap(w.store.messages(w.channel.id).last)
        XCTAssertEqual(sent.body, "本番を止めます")
        XCTAssertEqual(sent.priority, "urgent")
        XCTAssertTrue(sent.ackRequested)
        XCTAssertFalse(sent.pending)
        await w.engine.send(w.channel.id, body: "返信", parentId: sent.id, options: SendOptions(priority: "important", ackRequested: true))
        await settle(w.engine)
        let reply = try XCTUnwrap(w.store.replies(w.channel.id, parentId: sent.id).last)
        XCTAssertNil(reply.priority)
        XCTAssertFalse(reply.ackRequested)
        w.engine.stop()
    }

    func testReplyAlsoSentToTheChannelShowsInBothPlacesAndCountsUnread() async throws {  // M15c
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        let (parent, _) = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "topic")
        await settle(w.engine)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "quiet", parentId: parent.id)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "loud", parentId: parent.id, options: SendOptions(alsoInChannel: true))
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["topic", "loud"])
        XCTAssertEqual(w.store.replies(w.channel.id, parentId: parent.id).map(\.body), ["quiet", "loud"])
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 2) // the topic and the shared reply

        await w.engine.send(w.channel.id, body: "mine too", parentId: parent.id, options: SendOptions(alsoInChannel: true))
        await settle(w.engine)
        let mine = try XCTUnwrap(w.store.messages(w.channel.id).last)
        XCTAssertEqual(mine.body, "mine too")
        XCTAssertTrue(mine.alsoInChannel)
        XCTAssertFalse(mine.pending)

        // Another device finds both shared replies in the channel history.
        let restored = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        options.pageSize = 3
        let second = SyncEngine(api: w.server.api(for: w.bob.id), connect: w.server.connector(for: w.bob.id), wsUrl: URL(string: "ws://fake")!,
                                store: restored, getAccessToken: { "t" }, options: options)
        await second.start()
        await second.openChannel(w.channel.id)
        await settle(second)
        XCTAssertEqual(restored.messages(w.channel.id).map(\.body), ["topic", "loud", "mine too"])
        second.stop()
        w.engine.stop()
    }

    func testThreadsKeepRepliesOutOfTheTimelineAndUpdateTheParent() async throws {
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        let (parent, _) = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "topic")
        await settle(w.engine)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "reply 1", parentId: parent.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["topic"])
        XCTAssertEqual(w.store.replies(w.channel.id, parentId: parent.id).map(\.body), ["reply 1"])
        XCTAssertEqual(w.store.message(w.channel.id, id: parent.id)?.replyCount, 1)
        XCTAssertEqual(notifications, []) // bob is not part of the thread
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 1) // replies are not unread items

        await w.engine.send(w.channel.id, body: "reply 2", parentId: parent.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.replies(w.channel.id, parentId: parent.id).map(\.body), ["reply 1", "reply 2"])
        XCTAssertEqual(w.store.message(w.channel.id, id: parent.id)?.replyCount, 2)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "reply 3", parentId: parent.id)
        await settle(w.engine)
        XCTAssertEqual(notifications, ["reply 3"]) // bob replied, so alice's reply notifies him

        // A fresh client loads the thread on demand.
        let restored = Store.fromSnapshot(Snapshot(meta: [:], users: Array(w.store.users.values), channels: Array(w.store.channels.values), messages: [], outbox: []))
        var options = EngineOptions()
        options.sleep = { _ in }
        let second = SyncEngine(api: w.server.api(for: w.bob.id), connect: w.server.connector(for: w.bob.id), wsUrl: URL(string: "ws://fake")!,
                                store: restored, getAccessToken: { "t" }, options: options)
        await second.start()
        await settle(second)
        XCTAssertEqual(restored.replies(w.channel.id, parentId: parent.id).count, 0)
        await second.loadReplies(w.channel.id, parentId: parent.id)
        XCTAssertEqual(restored.replies(w.channel.id, parentId: parent.id).map(\.body), ["reply 1", "reply 2", "reply 3"])
        second.stop()
        w.engine.stop()
    }

    func testFollowedThreadsListUnreadRepliesAndReadPosition() async throws {
        let w = makeWorld()
        w.engine.isActive = { true }
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        XCTAssertEqual(w.store.threadSummary, ThreadSummary(unreadCount: 0, mentionCount: 0))

        // bob's own topic: alice's reply makes it a followed, unread thread (badge via thread.updated).
        await w.engine.send(w.channel.id, body: "topic")
        await settle(w.engine)
        let parent = try w.server.messageByBody(w.channel.id, "topic")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "<@\(w.bob.id)> reply 1", parentId: parent.id)
        await w.engine.flushThreads()
        await settle(w.engine)
        XCTAssertEqual(w.store.threadSummary, ThreadSummary(unreadCount: 1, mentionCount: 1))
        XCTAssertEqual(w.store.badgeCount, 1) // a thread mention counts on the app badge
        XCTAssertFalse(w.store.threadsLoaded) // only the badge until the view opens

        await w.engine.loadThreads(filter: "all")
        let rows = w.store.threadList()
        XCTAssertEqual(rows.map(\.parent.body), ["topic"])
        XCTAssertEqual(rows.first?.state.unreadCount, 1)
        XCTAssertEqual(rows.first?.state.mentionCount, 1)
        XCTAssertEqual(rows.first?.state.participantIds, [w.bob.id, w.alice.id])

        // Showing the reply marks the thread read (debounced PUT); the badge drops at once.
        let reply = try w.server.messageByBody(w.channel.id, "<@\(w.bob.id)> reply 1")
        await w.engine.loadReplies(w.channel.id, parentId: parent.id)
        w.engine.markThreadRead(parent.id, seq: reply.seq)
        XCTAssertEqual(w.store.threads[parent.id]?.state.unreadCount, 0)
        XCTAssertEqual(w.store.threadSummary, ThreadSummary(unreadCount: 0, mentionCount: 0))
        await w.engine.flushThreads()
        await settle(w.engine)
        XCTAssertEqual(try w.server.threadState(userId: w.bob.id, parentId: parent.id).lastReadSeq, reply.seq)
        XCTAssertEqual(w.store.threadList(filter: "unread").count, 0)

        // Unfollowing drops the thread from the list; the next reply does not bring it back.
        await w.engine.setThreadFollow(parent.id, following: false)
        XCTAssertEqual(w.store.threads[parent.id]?.state.following, false)
        XCTAssertEqual(w.store.threadList().count, 0)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "reply 2", parentId: parent.id)
        await w.engine.flushThreads()
        await settle(w.engine)
        XCTAssertEqual(w.store.threadList().count, 0)
        XCTAssertEqual(w.store.threadSummary.unreadCount, 0)
        XCTAssertEqual(try w.server.threadState(userId: w.alice.id, parentId: parent.id).participantIds, [w.alice.id]) // bob is no push target

        await w.engine.setThreadFollow(parent.id, following: true)
        await w.engine.flushThreads()
        await settle(w.engine)
        XCTAssertEqual(w.store.threadList().map(\.parent.id), [parent.id])
        XCTAssertEqual(w.store.threads[parent.id]?.state.unreadCount, 1)

        // A fresh client asks for the state when a thread pane opens from the channel.
        let fresh = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let second = SyncEngine(api: w.server.api(for: w.bob.id), connect: w.server.connector(for: w.bob.id), wsUrl: URL(string: "ws://fake")!,
                                store: fresh, getAccessToken: { "t" }, options: options)
        await second.start()
        await second.openChannel(w.channel.id)
        await settle(second)
        XCTAssertEqual(fresh.threadSummary.unreadCount, 1) // from bootstrap
        XCTAssertNil(fresh.threads[parent.id])
        await second.loadThreadState(parent.id)
        XCTAssertEqual(fresh.threads[parent.id]?.state.following, true)
        XCTAssertEqual(fresh.threads[parent.id]?.state.unreadCount, 1)
        second.stop()
        w.engine.stop()
    }

    func testPresenceAndTypingAreVolatile() async throws {
        let w = makeWorld()
        // alice is connected before bob bootstraps: listed in bootstrap.
        let aliceSocket = try await w.server.connector(for: w.alice.id)(URL(string: "ws://fake")!, "t")
        try await aliceSocket.send(ClientFrame.auth(token: "t"))
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.presenceOf(w.alice.id), "online")
        XCTAssertEqual(w.store.presenceOf(w.bob.id), "online") // own connection announced too

        w.server.awayUsers.insert(w.alice.id)
        w.server.announcePresence(w.alice.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.presenceOf(w.alice.id), "away")
        aliceSocket.close()
        await settle(w.engine)
        XCTAssertEqual(w.store.presenceOf(w.alice.id), "offline")
        XCTAssertNil(w.store.presence[w.alice.id])

        // Typing from alice shows up for bob, expires, and is cleared by her message.
        let aliceAgain = try await w.server.connector(for: w.alice.id)(URL(string: "ws://fake")!, "t")
        try await aliceAgain.send(ClientFrame.auth(token: "t"))
        try await aliceAgain.send(ClientFrame.typing(channelId: w.channel.id, parentId: nil))
        await settle(w.engine)
        XCTAssertEqual(w.store.typingUsers(w.channel.id, parentId: nil), [w.alice.id])
        XCTAssertEqual(w.store.typingUsers(w.channel.id, parentId: nil, now: Date().addingTimeInterval(6)), []) // 5 s TTL
        try await aliceAgain.send(ClientFrame.typing(channelId: w.channel.id, parentId: "p1"))
        await settle(w.engine)
        XCTAssertEqual(w.store.typingUsers(w.channel.id, parentId: "p1"), [w.alice.id])
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "here it is")
        await settle(w.engine)
        XCTAssertEqual(w.store.typingUsers(w.channel.id, parentId: nil), [])

        // Our own typing goes out at most once per interval and never comes back to us.
        w.engine.sendTyping(w.channel.id)
        w.engine.sendTyping(w.channel.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.typingUsers(w.channel.id, parentId: nil), [])
        w.engine.stop()
    }

    func testPinsTravelAsMessageUpdatesAndBookmarksFollowTheUserEvent() async throws {
        let w = makeWorld()
        let (message, _) = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "keep this")
        w.server.setBookmark(w.bob.id, messageId: message.id, on: true) // saved on another device before this one started
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)
        XCTAssertTrue(w.store.isBookmarked(message.id))

        // A pin is an ordinary seq-consuming update: the row gets pinnedBy without a resync.
        try w.server.pin(channelId: w.channel.id, userId: w.alice.id, messageId: message.id, pinned: true)
        await settle(w.engine)
        XCTAssertEqual(w.store.message(w.channel.id, id: message.id)?.pinnedBy, w.alice.id)
        XCTAssertEqual(w.store.message(w.channel.id, id: message.id)?.updatedSeq, 2)
        XCTAssertEqual(w.store.channel(w.channel.id)?.syncedSeq, 2)
        try w.server.pin(channelId: w.channel.id, userId: w.bob.id, messageId: message.id, pinned: false)
        await settle(w.engine)
        XCTAssertNil(w.store.message(w.channel.id, id: message.id)?.pinnedAt)

        // Another device removes the bookmark: the flag follows the user event.
        w.server.setBookmark(w.bob.id, messageId: message.id, on: false)
        await settle(w.engine)
        XCTAssertFalse(w.store.isBookmarked(message.id))
        w.server.setBookmark(w.bob.id, messageId: message.id, on: true)
        await settle(w.engine)
        XCTAssertTrue(w.store.isBookmarked(message.id))
        w.engine.stop()
    }

    func testAttachmentIdsTravelWithTheOutbox() async throws {
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await w.engine.send(w.channel.id, body: "", attachmentIds: ["a1", "a2"])
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).first?.attachments.map(\.id), ["a1", "a2"])
        XCTAssertEqual(w.server.channels[w.channel.id]?.messages.first?.attachments.map(\.id), ["a1", "a2"])
        w.engine.stop()
    }

    func testBootstrapLoadsLatestPageOfTheOpenedChannel() async throws {
        let w = makeWorld()
        for i in 1...5 { try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m\(i)") }
        await w.engine.openChannel(w.channel.id)
        await w.engine.start()
        await settle(w.engine)
        XCTAssertEqual(w.engine.status, .online)
        XCTAssertEqual(w.store.me?.username, "bob")
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m3", "m4", "m5"])
        XCTAssertEqual(w.store.channel(w.channel.id)?.syncedSeq, 5)
        await w.engine.loadOlder(w.channel.id)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m1", "m2", "m3", "m4", "m5"])
        XCTAssertEqual(w.store.channel(w.channel.id)?.hasOlder, false)
        w.engine.stop()
    }

    func testContiguousEventsAndGapDetection() async throws {
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m1")
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m1"])
        w.server.sockets(of: w.bob.id).first?.dropNext = 2
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m2")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m3")
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m1"])
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m4") // gap → catch_up
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m1", "m2", "m3", "m4"])
        XCTAssertEqual(w.store.channel(w.channel.id)?.syncedSeq, 4)
        w.engine.stop()
    }

    func testEventsDuringBootstrapAreBuffered() async throws {
        let w = makeWorld(hold: true)
        await w.engine.openChannel(w.channel.id)
        let started = Task { await w.engine.start() }
        await Task.yield()
        w.server.holdEvents = false
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "during")
        await started.value
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["during"])
        w.engine.stop()
    }

    func testOptimisticSendRetriesWithoutDuplicates() async throws {
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        w.api.pendingFailure = ApiError.network(URLError(.notConnectedToInternet))
        await w.engine.send(w.channel.id, body: "hello")
        XCTAssertEqual(w.store.outbox.count, 1)
        XCTAssertEqual(w.store.messages(w.channel.id).map { ($0.body, $0.pending) }.map { "\($0.0):\($0.1)" }, ["hello:true"])
        await w.engine.flushOutbox()
        await settle(w.engine)
        XCTAssertEqual(w.store.outbox.count, 0)
        XCTAssertEqual(w.store.messages(w.channel.id).map { "\($0.body):\($0.seq ?? -1):\($0.pending)" }, ["hello:1:false"])
        XCTAssertEqual(w.server.channels[w.channel.id]?.messages.count, 1)
        w.engine.stop()
    }

    func testPermanentFailureCanBeDiscarded() async throws {
        let w = makeWorld()
        await w.engine.start()
        w.api.pendingFailure = ApiError.api(status: 409, code: "channel_archived", message: "archived")
        await w.engine.send(w.channel.id, body: "nope")
        XCTAssertEqual(w.store.outbox.first?.failed, "channel_archived")
        XCTAssertEqual(w.store.messages(w.channel.id).first?.failed, true)
        w.engine.discardFailed(w.store.outbox.first!.clientMsgId)
        XCTAssertEqual(w.store.outbox.count, 0)
        XCTAssertEqual(w.store.messages(w.channel.id).count, 0)
        w.engine.stop()
    }

    func testReconnectRecoversMissedEvents() async throws {
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m1")
        await settle(w.engine)
        w.server.disconnect(w.bob.id)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m2")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m3")
        for _ in 0..<50 where w.engine.status != .online { await settle(w.engine) }
        await settle(w.engine)
        XCTAssertEqual(w.engine.status, .online)
        XCTAssertEqual(w.engine.reconnects, 1)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m1", "m2", "m3"])
        w.engine.stop()
    }

    /// M193: the app hears of every connection, the first and each one after a drop (pictures that failed ask again).
    func testEveryConnectIsToldOnce() async throws {
        let w = makeWorld()
        var online = 0
        w.engine.onOnline = { online += 1 }
        await w.engine.start()
        await settle(w.engine)
        XCTAssertEqual(online, 1)
        w.server.disconnect(w.bob.id)
        for _ in 0..<50 where online < 2 { await settle(w.engine) }
        XCTAssertEqual(w.engine.status, .online)
        XCTAssertEqual(online, 2)
        await settle(w.engine)
        XCTAssertEqual(online, 2)
        w.engine.stop()
    }

    func testPullToRefreshBootstrapsAgainAndCatchesUpTheOpenConversation() async throws {  // M37 (5)
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)
        w.server.sockets(of: w.bob.id).first?.dropNext = 2 // lost without a later event to show the gap
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m1")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m2")
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), [])
        let bootstraps = w.api.calls.filter { $0 == "bootstrap" }.count
        await w.engine.resync()
        await settle(w.engine)
        XCTAssertEqual(w.api.calls.filter { $0 == "bootstrap" }.count, bootstraps + 1)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m1", "m2"])
        XCTAssertEqual(w.store.channel(w.channel.id)?.syncedSeq, 2)
        XCTAssertEqual(w.engine.status, .online)
        w.engine.stop()
    }

    func testSessionRevocationSignsOut() async throws {
        let w = makeWorld()
        var signedOut = false
        w.engine.onSignedOut = { signedOut = true }
        await w.engine.start()
        w.server.revokeSession(w.bob.id)
        await settle(w.engine)
        XCTAssertEqual(w.engine.status, .signedOut)
        XCTAssertTrue(signedOut)
    }

    func testDirectMessagesNotifyWhenInactive() async throws {
        let w = makeWorld()
        let dm = w.server.createChannel("", ownerId: w.alice.id, type: "dm")
        w.server.join(dm.id, w.bob.id)
        await w.engine.start()
        try w.server.post(channelId: dm.id, senderId: w.alice.id, body: "psst")
        await settle(w.engine)
        XCTAssertEqual(notifications, ["psst"])
        XCTAssertEqual(w.store.channel(dm.id)?.lastSeq, 1)
        w.engine.stop()
    }

    func testResumesFromPersistedSnapshot() async throws {
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m1")
        await settle(w.engine)
        w.engine.stop()
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m2")
        let restored = Store.fromSnapshot(w.store.snapshot())
        var options = EngineOptions()
        options.pageSize = 3
        options.sleep = { _ in }
        let second = SyncEngine(api: w.server.api(for: w.bob.id), connect: w.server.connector(for: w.bob.id), wsUrl: URL(string: "ws://fake")!,
                                store: restored, getAccessToken: { "t" }, options: options)
        await second.openChannel(w.channel.id)
        await second.start()
        await settle(second)
        XCTAssertEqual(restored.messages(w.channel.id).map(\.body), ["m1", "m2"])
        XCTAssertEqual(restored.channel(w.channel.id)?.syncedSeq, 2)
        second.stop()
    }

    /// 2026-11-05: an archived public channel opened from a link (AppController.ensureChannel) is never in the browsable
    /// list; reloading that list (a reconnect) keeps it while it is the conversation on screen, else drops it as before.
    func testAnArchivedPreviewOpenedFromALinkStaysWhileOnScreen() async throws {
        let server = FakeServer()
        let alice = server.addUser("alice")
        _ = server.createChannel("general", ownerId: alice.id)
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: alice.id), connect: server.connector(for: alice.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "t" }, options: options)
        func archived(_ id: String) -> ChannelOut {
            ChannelOut(id: id, type: "public", name: id, topic: nil, purpose: nil, archived: true, createdBy: nil, lastSeq: 1,
                       lastMessageAt: nil, createdAt: "", updatedAt: "", membership: nil, dmUserIds: nil)
        }
        store.upsertChannel(archived("old"), isMember: false)
        store.upsertChannel(archived("older"), isMember: false)
        engine.currentChannelId = "old"
        await engine.loadBrowsableChannels()
        XCTAssertNotNil(store.channel("old"))
        XCTAssertNil(store.channel("older"))
        engine.currentChannelId = nil
        await engine.loadBrowsableChannels()
        XCTAssertNil(store.channel("old"))
    }

    /// M244: a guest's store holds no channel they are not in; 「チャンネルを探す」 lists the channels open to guests itself,
    /// so they never show among the jump's 「参加できるチャンネル」 (a guest is refused their preview).
    func testAGuestsStoreHoldsNoChannelTheyAreNotIn() async throws {
        let server = FakeServer()
        let alice = server.addUser("alice")
        let guest = server.addUser("guest", role: "guest")
        let lab = server.createChannel("lab", ownerId: alice.id).id
        server.join(lab, guest.id)
        let lobby = server.createChannel("lobby", ownerId: alice.id).id
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: guest.id), connect: server.connector(for: guest.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "t" }, options: options)
        await engine.start()
        await engine.idle()
        XCTAssertEqual(store.me?.role, "guest")
        XCTAssertEqual(store.channel(lab)?.isMember, true)
        XCTAssertNil(store.channel(lobby))
        await engine.loadBrowsableChannels()
        XCTAssertNil(store.channel(lobby))
        engine.stop()
    }

    func testCustomEmojiLoadFromBootstrapAndFollowEvents() async throws {
        let server = FakeServer()
        let alice = server.addUser("alice")
        _ = server.createChannel("general", ownerId: alice.id)
        _ = server.addEmoji("party_parrot", userId: alice.id)
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: alice.id), connect: server.connector(for: alice.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "t" }, options: options)
        await engine.start()
        await settle(engine)
        XCTAssertEqual(Array(store.customEmoji.keys), ["party_parrot"])
        let ok = server.addEmoji("ok", userId: alice.id)
        server.emitEmoji(ok, deleted: false)
        await settle(engine)
        XCTAssertEqual(store.customEmoji.keys.sorted(), ["ok", "party_parrot"])
        server.emitEmoji(ok, deleted: true)
        await settle(engine)
        XCTAssertEqual(Array(store.customEmoji.keys), ["party_parrot"])
        engine.stop()
    }

    /// L4: my role in a channel follows channel.member_updated (owner-only actions appear); someone else's only
    /// asks open member lists to load again.
    func testMemberRoleChangesFollowTheEvent() async throws {
        let server = FakeServer()
        let alice = server.addUser("alice")
        let bob = server.addUser("bob")
        let channel = server.createChannel("announce", ownerId: alice.id)
        server.join(channel.id, bob.id)
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: bob.id), connect: server.connector(for: bob.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "t" }, options: options)
        await engine.start()
        await settle(engine)
        XCTAssertEqual(store.channel(channel.id)?.channel.membership?.role, "member")
        server.emitMemberRole(channelId: channel.id, userId: bob.id, role: "owner")
        await settle(engine)
        XCTAssertEqual(store.channel(channel.id)?.channel.membership?.role, "owner")
        XCTAssertEqual(store.memberListVersion[channel.id], 1)
        server.emitMemberRole(channelId: channel.id, userId: alice.id, role: "member")
        await settle(engine)
        XCTAssertEqual(store.channel(channel.id)?.channel.membership?.role, "owner")
        XCTAssertEqual(store.memberListVersion[channel.id], 2)
        engine.stop()
    }

    /// A channel I made on another device arrives by channel.created without a membership: I own it (its owner actions
    /// show at once); one someone else made that I was added to does not become mine.
    func testChannelIMadeElsewhereIsMine() async throws {
        let server = FakeServer()
        let alice = server.addUser("alice")
        let bob = server.addUser("bob")
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: alice.id), connect: server.connector(for: alice.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "t" }, options: options)
        await engine.start()
        await settle(engine)
        let mine = server.createChannel("made-on-the-web", ownerId: alice.id)
        server.emitMembership(mine.id, alice.id)
        let theirs = server.createChannel("bobs", ownerId: bob.id)
        server.join(theirs.id, alice.id)
        server.emitMembership(theirs.id, alice.id)
        await settle(engine)
        XCTAssertEqual(store.channel(mine.id)?.channel.membership?.role, "owner")
        XCTAssertNil(store.channel(theirs.id)?.channel.membership)
        engine.stop()
    }

    func testL4FieldsDecode() throws {
        let reminder = try JSON.snakeDecoder.decode(ReminderOut.self, from: Data(#"{"id":"r","message_id":"m","channel_id":"c","note":"Alice さんから確認のお願い","preview":"p","remind_at":"2026-09-29T00:00:00Z","status":"fired","fired_at":null,"created_at":"2026-09-29T00:00:00Z","kind":"ack"}"#.utf8))
        XCTAssertEqual(reminder.kind, "ack")
        let older = try JSON.snakeDecoder.decode(ReminderOut.self, from: Data(#"{"id":"r","message_id":"m","channel_id":"c","note":null,"preview":"p","remind_at":"2026-09-29T00:00:00Z","status":"pending","fired_at":null,"created_at":"2026-09-29T00:00:00Z"}"#.utf8))
        XCTAssertNil(older.kind) // an older server
    }

    /// M233 (WIKI.md §34.24): a reminder about a page's date mention — no message or channel, the page, its title, the
    /// mention and its state; it arrives on its own event (wiki.reminder.updated) and nudges like a message's.
    func testM233PageReminderDecodesAndArrivesOnItsOwnEvent() async throws {
        let json = #"{"id":"r","message_id":null,"channel_id":null,"note":"準備","preview":"締切は 2026-12-04 15:00 です","remind_at":"2026-12-04T05:00:00Z","status":"pending","fired_at":null,"created_at":"2026-12-03T00:00:00Z","kind":"personal","page_id":"p1","page_title":"計画","mention":"2026-12-04T15:00+09:00","mention_state":"orphaned"}"#
        let page = try JSON.snakeDecoder.decode(ReminderOut.self, from: Data(json.utf8))
        XCTAssertNil(page.messageId)
        XCTAssertNil(page.channelId)
        XCTAssertEqual(page.pageId, "p1")
        XCTAssertEqual(page.pageTitle, "計画")
        XCTAssertEqual(page.mention, "2026-12-04T15:00+09:00")
        XCTAssertEqual(page.mentionState, "orphaned")
        XCTAssertTrue(page.isPage)
        let message = try JSON.snakeDecoder.decode(ReminderOut.self, from: Data(#"{"id":"r","message_id":"m","channel_id":"c","note":null,"preview":"p","remind_at":"2026-09-29T00:00:00Z","status":"pending","fired_at":null,"created_at":"2026-09-29T00:00:00Z"}"#.utf8))
        XCTAssertFalse(message.isPage) // a server before M233 has none of the page fields
        XCTAssertNil(message.mentionState)
        // The row's words: the page's title, its line (the date alone when the page has none), and the push's wording.
        XCTAssertEqual(PageReminderText.title(page), "計画")
        let untitled = ReminderOut(id: "u", messageId: nil, channelId: nil, note: nil, preview: "", remindAt: page.remindAt, status: "fired",
                                   firedAt: nil, createdAt: page.createdAt, pageId: "p2", pageTitle: nil, mention: "2026-12-05", mentionState: "ok")
        XCTAssertEqual(PageReminderText.title(untitled), "無題")
        XCTAssertEqual(PageReminderText.preview(untitled, users: [:], groups: [:]), "2026-12-05")
        XCTAssertEqual(PageReminderText.line(page, users: [:], groups: [:]), "「計画」：締切は 2026-12-04 15:00 です")

        let server = FakeServer()
        let alice = server.addUser("alice")
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: alice.id), connect: server.connector(for: alice.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "t" }, options: options)
        var nudges: [String] = []
        engine.onReminder = { nudges.append($0.id) }
        await engine.start()
        await settle(engine)
        server.emitReminder(alice.id, page)
        await settle(engine)
        XCTAssertEqual(store.listReminders().map(\.pageId), ["p1"])
        let fired = ReminderOut(id: page.id, messageId: nil, channelId: nil, note: page.note, preview: page.preview, remindAt: page.remindAt,
                                status: "fired", firedAt: "2026-12-04T05:00:00Z", createdAt: page.createdAt, kind: "personal",
                                pageId: page.pageId, pageTitle: page.pageTitle, mention: page.mention, mentionState: "ok")
        server.emitReminder(alice.id, fired)
        server.emitReminder(alice.id, fired) // a replayed event
        await settle(engine)
        XCTAssertEqual(nudges, ["r"])
        XCTAssertEqual(store.firedReminderCount, 1)
        XCTAssertEqual(store.reminders["r"]?.mentionState, "ok")
        engine.stop()
    }

    func testRemindersLoadListFiredFirstAndNudgeOnce() async throws {
        let server = FakeServer()
        let alice = server.addUser("alice")
        let general = server.createChannel("general", ownerId: alice.id)
        let (message, _) = try server.post(channelId: general.id, senderId: alice.id, body: "remember me")
        let later = server.remind(alice.id, channelId: general.id, messageId: message.id, remindAt: "2026-10-03T00:00:00Z")
        let sooner = server.remind(alice.id, channelId: general.id, messageId: message.id, remindAt: "2026-10-02T00:00:00Z", note: "reply")
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: alice.id), connect: server.connector(for: alice.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "t" }, options: options)
        var nudges: [String] = []
        engine.onReminder = { nudges.append($0.id) }
        await engine.start()
        await settle(engine)
        XCTAssertEqual(store.listReminders().map(\.id), [sooner.id, later.id])
        let fired = ReminderOut(id: sooner.id, messageId: sooner.messageId, channelId: sooner.channelId, note: sooner.note, preview: sooner.preview,
                                remindAt: sooner.remindAt, status: "fired", firedAt: "2026-10-02T00:00:00Z", createdAt: sooner.createdAt)
        server.emitReminder(alice.id, fired)
        server.emitReminder(alice.id, fired) // a replayed event
        await settle(engine)
        XCTAssertEqual(nudges, [sooner.id])
        XCTAssertEqual(store.firedReminderCount, 1)
        XCTAssertEqual(store.listReminders().map(\.status), ["fired", "pending"])
        server.emitReminder(alice.id, ReminderOut(id: sooner.id, messageId: sooner.messageId, channelId: sooner.channelId, note: nil, preview: "", remindAt: sooner.remindAt,
                                                  status: "done", firedAt: nil, createdAt: sooner.createdAt))
        server.emitReminder(alice.id, ReminderOut(id: later.id, messageId: later.messageId, channelId: later.channelId, note: nil, preview: "", remindAt: later.remindAt,
                                                  status: "cancelled", firedAt: nil, createdAt: later.createdAt))
        await settle(engine)
        XCTAssertTrue(store.listReminders().isEmpty)
        engine.stop()
    }

    /// The reminders load after the bootstrap's badge: the icon badge must follow them then, and drop once one is done.
    func testFiredRemindersLoadedAfterTheBootstrapReachTheIconBadge() async throws {
        let server = FakeServer()
        let alice = server.addUser("alice")
        let general = server.createChannel("general", ownerId: alice.id)
        let (message, _) = try server.post(channelId: general.id, senderId: alice.id, body: "remember me")
        let row = server.remind(alice.id, channelId: general.id, messageId: message.id, remindAt: "2026-10-02T00:00:00Z")
        let fired = ReminderOut(id: row.id, messageId: row.messageId, channelId: row.channelId, note: nil, preview: row.preview,
                                remindAt: row.remindAt, status: "fired", firedAt: "2026-10-02T00:00:00Z", createdAt: row.createdAt)
        server.reminders[alice.id] = [fired]
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: alice.id), connect: server.connector(for: alice.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "t" }, options: options)
        var badges: [Int] = []
        engine.onBadge = { badges.append($0) }
        await engine.start()
        await settle(engine)
        XCTAssertEqual(store.firedReminderCount, 1)
        XCTAssertEqual(badges.last, 1)
        server.emitReminder(alice.id, ReminderOut(id: row.id, messageId: row.messageId, channelId: row.channelId, note: nil, preview: "", remindAt: row.remindAt,
                                                  status: "done", firedAt: nil, createdAt: row.createdAt))
        await settle(engine)
        XCTAssertEqual(badges.last, 0)
        engine.stop()
    }

    func testScheduledRowsLoadAfterBootstrapAndFollowEvents() async throws {
        let server = FakeServer()
        let alice = server.addUser("alice")
        let general = server.createChannel("general", ownerId: alice.id)
        let row = server.schedule(alice.id, channelId: general.id, body: "later", sendAt: "2026-10-03T00:00:00Z")
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: alice.id), connect: server.connector(for: alice.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "t" }, options: options)
        await engine.start()
        await settle(engine)
        XCTAssertEqual(store.listScheduled().map(\.body), ["later"])
        let second = server.schedule(alice.id, channelId: general.id, body: "sooner", sendAt: "2026-10-02T00:00:00Z")
        server.emitScheduled(alice.id, second)
        await settle(engine)
        XCTAssertEqual(store.listScheduled().map(\.body), ["sooner", "later"]) // soonest first
        server.emitScheduled(alice.id, ScheduledOut(id: row.id, channelId: row.channelId, parentId: nil, clientMsgId: row.clientMsgId, body: row.body, attachments: [],
                                                     sendAt: row.sendAt, status: "sent", error: nil, sentMessageId: "m1", createdAt: row.createdAt))
        server.emitScheduled(alice.id, ScheduledOut(id: second.id, channelId: second.channelId, parentId: nil, clientMsgId: second.clientMsgId, body: second.body, attachments: [],
                                                     sendAt: second.sendAt, status: "cancelled", error: nil, sentMessageId: nil, createdAt: second.createdAt))
        await settle(engine)
        XCTAssertTrue(store.listScheduled().isEmpty)
        engine.stop()
    }

    func testFavoritesSyncAndReadAllClearsEveryChannel() async throws {
        let server = FakeServer()
        let alice = server.addUser("alice")
        let bob = server.addUser("bob")
        let general = server.createChannel("general", ownerId: alice.id)
        let random = server.createChannel("random", ownerId: alice.id)
        server.join(general.id, bob.id)
        server.join(random.id, bob.id)
        server.setFavorite(bob.id, channelId: random.id, on: true)
        _ = try server.post(channelId: general.id, senderId: alice.id, body: "one")
        _ = try server.post(channelId: general.id, senderId: alice.id, body: "two")
        _ = try server.post(channelId: random.id, senderId: alice.id, body: "three")
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: bob.id), connect: server.connector(for: bob.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "t" }, options: options)
        await engine.start()
        await settle(engine)
        XCTAssertEqual(store.favorites, [random.id])
        XCTAssertEqual(store.channel(general.id)?.unreadCount, 2)
        XCTAssertEqual(store.channel(random.id)?.unreadCount, 1)

        server.setFavorite(bob.id, channelId: general.id, on: true) // another device starred it
        await settle(engine)
        XCTAssertTrue(store.isFavorite(general.id))

        try await engine.markAllRead()
        XCTAssertEqual(store.channel(general.id)?.unreadCount, 0)
        XCTAssertEqual(store.channel(general.id)?.lastReadSeq, 2)
        XCTAssertEqual(store.channel(random.id)?.unreadCount, 0)
        engine.stop()
    }

    func testChannelSettingsKeepMyRoleAndHideChannelsMadePrivate() async throws {  // M15
        let server = FakeServer()
        let alice = server.addUser("alice")
        let bob = server.addUser("bob")
        let general = server.createChannel("general", ownerId: alice.id)
        var options = EngineOptions()
        options.sleep = { _ in }
        let owner = Store()
        let outsider = Store()
        let engines = [(alice.id, owner), (bob.id, outsider)].map { id, store in
            SyncEngine(api: server.api(for: id), connect: server.connector(for: id), wsUrl: URL(string: "ws://fake")!, store: store,
                       getAccessToken: { "t" }, options: options)
        }
        for engine in engines {
            await engine.start()
            await settle(engine)
        }
        XCTAssertEqual(owner.channel(general.id)?.channel.membership?.role, "owner")
        XCTAssertEqual(outsider.channel(general.id)?.isMember, false)

        server.updateChannel(general.id, postingPolicy: "owners")
        for engine in engines { await settle(engine) }
        XCTAssertEqual(owner.channel(general.id)?.channel.isAnnouncement, true)
        XCTAssertEqual(owner.channel(general.id)?.canPostTopLevel(isAdmin: false), true) // the event carries no membership

        server.updateChannel(general.id, type: "private")
        for engine in engines { await settle(engine) }
        XCTAssertEqual(owner.channel(general.id)?.channel.type, "private")
        XCTAssertNil(outsider.channel(general.id))
        for engine in engines { engine.stop() }
    }

    func testBrowsablePublicChannelsAndJoining() async throws {
        let server = FakeServer()
        let alice = server.addUser("alice")
        let bob = server.addUser("bob")
        let general = server.createChannel("general", ownerId: alice.id)
        let secret = server.createChannel("secret", ownerId: alice.id, type: "private")
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: bob.id), connect: server.connector(for: bob.id), wsUrl: URL(string: "ws://fake")!, store: store,
                                getAccessToken: { "t" }, options: options)
        await engine.start()
        await settle(engine)
        XCTAssertEqual(store.channel(general.id)?.isMember, false)
        XCTAssertEqual(store.channel(general.id)?.channel.memberCount, 1) // M11h: shown by the channel browser
        XCTAssertNil(store.channel(secret.id))
        server.join(general.id, bob.id)
        server.emitMembership(general.id, bob.id)
        await settle(engine)
        XCTAssertEqual(store.channel(general.id)?.isMember, true)
        XCTAssertEqual(store.channel(general.id)?.channel.memberCount, 2) // member_added keeps the count current
        engine.stop()
    }

    // MARK: release fixes (SYNC_PROTOCOL.md §5.3, §7.2–§7.4, §9, §10, §11)

    func testOutboxSendsWhatIsQueuedMeanwhileAndBacksOffOnTemporaryFailures() async throws {  // §9
        let w = makeWorld(outboxRetry: 0.02)
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)

        // A send queued while another one is in flight goes out in the same run, in order.
        var release: CheckedContinuation<Void, Never>?
        w.api.beforePost = {
            if w.api.calls.filter({ $0 == "post" }).count == 1 { await withCheckedContinuation { release = $0 } }
        }
        let first = Task { await w.engine.send(w.channel.id, body: "first") }
        for _ in 0..<100 where release == nil { await Task.yield() }
        XCTAssertNotNil(release)
        await w.engine.send(w.channel.id, body: "second")
        XCTAssertEqual(w.store.outbox.map(\.body), ["first", "second"])
        release?.resume()
        await first.value
        await settle(w.engine)
        XCTAssertTrue(w.store.outbox.isEmpty)
        XCTAssertEqual(w.server.channels[w.channel.id]?.messages.map(\.body), ["first", "second"])
        w.api.beforePost = nil

        // Temporary failures (503, no network) pause the queue; the backoff timer resumes it while connected.
        w.api.failures["post"] = [ApiError.api(status: 503, code: "unavailable", message: ""), ApiError.network(URLError(.timedOut))]
        await w.engine.send(w.channel.id, body: "third")
        XCTAssertEqual(w.store.outbox.map(\.body), ["third"])
        for _ in 0..<100 where !w.store.outbox.isEmpty {
            try await Task.sleep(nanoseconds: 20_000_000)
            await settle(w.engine)
        }
        XCTAssertTrue(w.store.outbox.isEmpty)
        XCTAssertEqual(w.api.calls.filter { $0 == "post" }.count, 5) // first, second, and third three times
        XCTAssertEqual(w.server.channels[w.channel.id]?.messages.map(\.body), ["first", "second", "third"])

        // A refused message stays failed (after a restart too) and the ones behind it still go out.
        w.engine.stop()
        await w.engine.send(w.channel.id, body: "refused")
        await w.engine.send(w.channel.id, body: "fourth")
        w.api.failures["post"] = [ApiError.api(status: 403, code: "posting_restricted", message: "")]
        await w.engine.start()
        await settle(w.engine)
        XCTAssertEqual(w.store.outbox.map(\.body), ["refused"])
        XCTAssertEqual(w.store.outbox.first?.failed, "posting_restricted")
        XCTAssertEqual(w.store.messages(w.channel.id).first { $0.body == "refused" }?.failed, true)
        XCTAssertEqual(Store.fromSnapshot(w.store.snapshot()).outbox.first?.failed, "posting_restricted")
        XCTAssertEqual(w.server.channels[w.channel.id]?.messages.last?.body, "fourth")
        w.engine.stop()
    }

    func testHalfOpenConnectionIsDroppedTwoIntervalsAfterTheLastFrame() async throws {  // §5.3
        let w = makeWorld(heartbeat: 0.2) // ping every 0.2 s, dead after 0.4 s of silence
        await w.engine.start()
        await settle(w.engine)
        let first = try XCTUnwrap(w.server.sockets(of: w.bob.id).first)
        first.silent = true // pings still go out, nothing comes back
        for _ in 0..<100 where w.engine.reconnects == 0 { try await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertTrue(first.closed)
        XCTAssertEqual(w.engine.reconnects, 1)
        await waitOnline(w.engine)
        XCTAssertEqual(w.engine.status, .online)

        // Answered pings keep a healthy connection up across many intervals.
        try await Task.sleep(nanoseconds: 1_200_000_000)
        await settle(w.engine)
        XCTAssertEqual(w.engine.reconnects, 1)
        XCTAssertEqual(w.engine.status, .online)
        w.engine.stop()
    }

    func testAuthRefusalRenewsTheTokenAndReconnectsInsteadOfSigningOut() async throws {  // §5.3, §7.2
        let w = makeWorld()
        var refreshes: [Bool] = []
        var signedOut = false
        w.engine.onSignedOut = { signedOut = true }
        w.engine.prepareConnection = { refresh in refreshes.append(refresh) }
        w.server.refuseAuths = ["auth_required"] // the auth frame reached the server after its 5 s window
        await w.engine.start()
        await waitOnline(w.engine)
        XCTAssertEqual(w.engine.status, .online)
        XCTAssertEqual(refreshes, [false, true])
        XCTAssertFalse(signedOut)

        // A live connection closed with 4001 does the same.
        w.server.disconnect(w.bob.id, code: closeAuthFailed)
        await waitOnline(w.engine)
        XCTAssertEqual(refreshes, [false, true, true])

        // An ordinary drop keeps a token that is still valid.
        w.server.disconnect(w.bob.id)
        await waitOnline(w.engine)
        XCTAssertEqual(refreshes, [false, true, true, false])
        XCTAssertFalse(signedOut)

        // Only a refresh the server rejects signs out.
        w.engine.prepareConnection = { refresh in
            refreshes.append(refresh)
            if refresh { throw ApiError.api(status: 401, code: "session_revoked", message: "revoked") }
        }
        w.server.refuseAuths = ["session_revoked"]
        w.server.disconnect(w.bob.id)
        for _ in 0..<50 where w.engine.status != .signedOut { await settle(w.engine) }
        XCTAssertEqual(w.engine.status, .signedOut)
        XCTAssertEqual(refreshes.suffix(2), [false, true])
        XCTAssertTrue(signedOut)
    }

    func testTimelineWindowKeepsOldRowsOutAndPagesFromItsStart() async throws {  // §7.3
        let w = makeWorld() // pages of 3
        for i in 1...6 { try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m\(i)") }
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m4", "m5", "m6"])
        XCTAssertEqual(w.store.channel(w.channel.id)?.oldestLoadedSeq, 4)

        // Older rows arrive on their own: a live reaction on m2, and (while away) a reply that bumps m1 into the delta.
        let m1 = try w.server.messageByBody(w.channel.id, "m1")
        let m2 = try w.server.messageByBody(w.channel.id, "m2")
        try w.server.react(channelId: w.channel.id, userId: w.alice.id, messageId: m2.id, emoji: "👍", present: true)
        await settle(w.engine)
        w.server.disconnect(w.bob.id)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "reply", parentId: m1.id)
        await waitOnline(w.engine)
        XCTAssertNotNil(w.store.message(w.channel.id, id: m2.id)) // kept …
        XCTAssertEqual(w.store.message(w.channel.id, id: m1.id)?.replyCount, 1)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m4", "m5", "m6"]) // … but outside the window: no hole

        await w.engine.loadOlder(w.channel.id) // before seq 4, not before m1
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m1", "m2", "m3", "m4", "m5", "m6"])
        XCTAssertEqual(w.store.messages(w.channel.id).first { $0.body == "m2" }?.reactions.map(\.emoji), ["👍"])
        XCTAssertEqual(w.store.channel(w.channel.id)?.oldestLoadedSeq, 0)
        XCTAssertEqual(w.store.channel(w.channel.id)?.hasOlder, false)
        XCTAssertEqual(Store.fromSnapshot(w.store.snapshot()).channel(w.channel.id)?.oldestLoadedSeq, 0) // persisted with the channel

        // A timeline stored before the window existed is read again from the newest page when it is caught up;
        // a message still waiting to be sent survives that.
        w.engine.stop()
        w.store.updateChannel(w.channel.id) { $0.oldestLoadedSeq = nil }
        await w.engine.send(w.channel.id, body: "unsent")
        w.api.failures["post"] = [ApiError.network(URLError(.notConnectedToInternet))]
        await w.engine.start()
        await settle(w.engine)
        XCTAssertEqual(w.engine.reloads, 1)
        XCTAssertEqual(w.store.channel(w.channel.id)?.oldestLoadedSeq, 4)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.body), ["m4", "m5", "m6", "unsent"])
        XCTAssertEqual(w.store.messages(w.channel.id).last?.pending, true)
        w.engine.stop()
    }

    func testBootstrapReadStateIsTheServersAndUnsentMarksAreSentAgain() async throws {  // §10
        let w = makeWorld()
        w.engine.isActive = { true }
        for body in ["m1", "m2", "m3"] { try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: body) }
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)

        // A mark whose PUT fails is remembered (persisted with the store) …
        w.api.failures["markRead"] = [ApiError.network(URLError(.notConnectedToInternet))]
        w.engine.markRead(w.channel.id, seq: 3)
        await w.engine.flushReads()
        XCTAssertEqual(w.server.readState(userId: w.bob.id, channelId: w.channel.id).lastReadSeq, 0)
        XCTAssertEqual(Store.fromSnapshot(w.store.snapshot()).unsentReads[w.channel.id], 3)
        // … and sent after reconnecting: bootstrap's position is taken as it is, then the mark goes on top again.
        w.server.disconnect(w.bob.id)
        await waitOnline(w.engine)
        XCTAssertEqual(w.server.readState(userId: w.bob.id, channelId: w.channel.id).lastReadSeq, 3)
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.lastReadSeq, $0.unreadCount] }, [3, 0])
        XCTAssertTrue(w.store.unsentReads.isEmpty)

        // No max merge: another device moved the position back while this one was away …
        w.server.disconnect(w.bob.id)
        try w.server.markRead(userId: w.bob.id, channelId: w.channel.id, seq: 1, mode: "set")
        await waitOnline(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.lastReadSeq, $0.unreadCount] }, [1, 2])
        // … so the rows on screen can be read again.
        w.engine.markRead(w.channel.id, seq: 3)
        await w.engine.flushReads()
        await settle(w.engine)
        XCTAssertEqual(w.server.readState(userId: w.bob.id, channelId: w.channel.id).lastReadSeq, 3)
        w.engine.stop()
    }

    func testUnsentThreadReadsAndMarksMadeBeforeQuittingAreSentLater() async throws {  // §10
        let w = makeWorld()
        w.engine.isActive = { true }
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await w.engine.send(w.channel.id, body: "topic") // bob's own post: he follows its thread
        await settle(w.engine)
        let topic = try w.server.messageByBody(w.channel.id, "topic")
        let (answer, _) = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "answer", parentId: topic.id)
        await settle(w.engine)
        await w.engine.loadReplies(w.channel.id, parentId: topic.id) // the thread opens: its read marks count once it is complete (§10.2)

        w.api.failures["markThreadRead"] = [ApiError.network(URLError(.timedOut))]
        w.engine.markThreadRead(topic.id, seq: answer.seq)
        await w.engine.flushReads()
        XCTAssertEqual(try w.server.threadState(userId: w.bob.id, parentId: topic.id).lastReadSeq, 0)
        w.server.disconnect(w.bob.id)
        await waitOnline(w.engine)
        XCTAssertEqual(try w.server.threadState(userId: w.bob.id, parentId: topic.id).lastReadSeq, answer.seq)
        XCTAssertTrue(w.store.unsentReads.isEmpty)

        // The app quits while a mark is still debouncing: the next launch sends it.
        let (late, _) = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "late")
        await settle(w.engine)
        w.api.failures["markRead"] = [ApiError.network(URLError(.timedOut))]
        w.engine.markRead(w.channel.id, seq: late.seq)
        let saved = w.store.snapshot()
        w.engine.stop()
        var options = EngineOptions()
        options.sleep = { _ in }
        let restored = Store.fromSnapshot(saved)
        let next = SyncEngine(api: w.server.api(for: w.bob.id), connect: w.server.connector(for: w.bob.id), wsUrl: URL(string: "ws://fake")!,
                              store: restored, getAccessToken: { "t" }, options: options)
        await next.start()
        await waitOnline(next)
        XCTAssertEqual(w.server.readState(userId: w.bob.id, channelId: w.channel.id).lastReadSeq, late.seq)
        XCTAssertEqual(restored.channel(w.channel.id).map { [$0.lastReadSeq, $0.unreadCount] }, [late.seq, 0])
        XCTAssertTrue(restored.unsentReads.isEmpty)
        next.stop()
    }

    func testThreadOpenedWithoutItsTimelineStaysLive() async throws {  // §7.4
        let w = makeWorld()
        let (parent, _) = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "topic")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "r1", parentId: parent.id)
        await w.engine.start() // no conversation open: the channel's timeline is not loaded
        await settle(w.engine)
        XCTAssertNil(w.store.channel(w.channel.id)?.syncedSeq)
        await w.engine.loadReplies(w.channel.id, parentId: parent.id) // the thread opens from 「スレッド」
        XCTAssertEqual(w.store.replies(w.channel.id, parentId: parent.id).map(\.body), ["r1"])

        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "r2", parentId: parent.id)
        let r1 = try w.server.messageByBody(w.channel.id, "r1")
        try w.server.edit(channelId: w.channel.id, userId: w.alice.id, messageId: r1.id, body: "r1 edited")
        await settle(w.engine)
        XCTAssertEqual(w.store.replies(w.channel.id, parentId: parent.id).map(\.body), ["r1 edited", "r2"])

        // Rows nobody holds stay out, and the timeline is still not loaded.
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "elsewhere")
        await settle(w.engine)
        XCTAssertNil(w.store.message(w.channel.id, id: try w.server.messageByBody(w.channel.id, "elsewhere").id))
        XCTAssertNil(w.store.channel(w.channel.id)?.syncedSeq)
        XCTAssertEqual(w.store.channel(w.channel.id)?.lastSeq, 5)
        w.engine.stop()
    }

    func testMyThreadReplyLeavesTheChannelUnread() async throws {  // §10
        let w = makeWorld()
        let (parent, _) = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "topic")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "later")
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.lastReadSeq, $0.unreadCount] }, [0, 2])

        await w.engine.send(w.channel.id, body: "my reply", parentId: parent.id)
        await w.engine.send(w.channel.id, body: "shared reply", parentId: parent.id, options: SendOptions(alsoInChannel: true))
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.lastReadSeq, $0.unreadCount] }, [0, 2])
        XCTAssertEqual(w.server.readState(userId: w.bob.id, channelId: w.channel.id).unreadCount, 2)

        await w.engine.send(w.channel.id, body: "top-level") // a post in the channel reads it
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.lastReadSeq, $0.unreadCount] }, [5, 0])
        w.engine.stop()
    }

    func testLosingTheOpenChannelDoesNotBreakReconnecting() async throws {  // §7.3, §7.6
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)

        // Removed while this device was away: bootstrap drops the channel and the browse list brings it back as a
        // public channel to join; the connection does not try to catch it up (403 not_a_member) and stays up.
        w.server.disconnect(w.bob.id)
        w.server.channels[w.channel.id]?.members.remove(w.bob.id)
        await waitOnline(w.engine)
        XCTAssertEqual(w.engine.status, .online)
        XCTAssertEqual(w.engine.reconnects, 1)
        XCTAssertNil(w.engine.currentChannelId)
        XCTAssertEqual(w.store.channel(w.channel.id)?.isMember, false)
        w.server.disconnect(w.bob.id)
        await waitOnline(w.engine)
        XCTAssertEqual(w.engine.reconnects, 2) // one reconnect per drop, no loop

        // Re-joined, then removed live: member_removed forgets it as the open conversation as well.
        w.server.join(w.channel.id, w.bob.id)
        w.server.emitMembership(w.channel.id, w.bob.id)
        await settle(w.engine)
        await w.engine.openChannel(w.channel.id)
        XCTAssertEqual(w.engine.currentChannelId, w.channel.id)
        w.server.removeMember(w.channel.id, w.bob.id)
        await settle(w.engine)
        XCTAssertNil(w.engine.currentChannelId)
        XCTAssertNil(w.store.channel(w.channel.id))

        // One conversation refusing its catch-up (403 / 404) does not fail the whole connection either.
        w.server.join(w.channel.id, w.bob.id)
        w.server.emitMembership(w.channel.id, w.bob.id)
        await settle(w.engine)
        await w.engine.openChannel(w.channel.id)
        XCTAssertNotNil(w.store.channel(w.channel.id)?.syncedSeq)
        w.api.failures["delta"] = [ApiError.api(status: 403, code: "not_a_member", message: "")]
        w.server.disconnect(w.bob.id)
        await waitOnline(w.engine)
        XCTAssertEqual(w.engine.status, .online)
        XCTAssertEqual(w.engine.reconnects, 3)
        XCTAssertEqual(w.api.failures["delta"]?.count, 0) // it was asked, and refused
        w.engine.stop()
    }

    func testNewTopLevelMessagesMoveTheConversationUp() async throws {  // §7.4
        let w = makeWorld()
        let dm = w.server.createChannel("", ownerId: w.alice.id, type: "dm")
        w.server.join(dm.id, w.bob.id)
        await w.engine.start()
        await settle(w.engine)
        XCTAssertNil(w.store.channel(dm.id)?.channel.lastMessageAt)
        let (first, _) = try w.server.post(channelId: dm.id, senderId: w.alice.id, body: "hi")
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(dm.id)?.channel.lastMessageAt, first.createdAt)
        try w.server.post(channelId: dm.id, senderId: w.alice.id, body: "in a thread", parentId: first.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(dm.id)?.channel.lastMessageAt, first.createdAt) // a plain reply does not
        let (shared, _) = try w.server.post(channelId: dm.id, senderId: w.alice.id, body: "shared", parentId: first.id, options: SendOptions(alsoInChannel: true))
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(dm.id)?.channel.lastMessageAt, shared.createdAt)
        w.engine.stop()
    }

    func testAccountStoreFileIsPerAccountAndGoesAtSignOut() throws {  // §11
        let a = try SQLitePersistence.location(profile: "https://chat.example.com|toru.k")
        let b = try SQLitePersistence.location(profile: "https://chat.example.com|toru-k")
        XCTAssertNotEqual(a, b) // the old sanitised names were both "…-toru-k"
        let profile = "https://test.invalid|" + UUID().uuidString
        let persistence = try SQLitePersistence.open(profile: profile)
        let store = Store(persistence: persistence)
        store.setDraft("c1") { $0.text = "secret draft" }
        let url = try SQLitePersistence.location(profile: profile)
        XCTAssertTrue(FileManager.default.fileExists(atPath: url.path))
        store.close()
        SQLitePersistence.destroy(profile: profile)
        for suffix in ["", "-wal", "-shm"] { XCTAssertFalse(FileManager.default.fileExists(atPath: url.path + suffix), suffix) }
        store.setDraft("c1") { $0.text = "after sign-out" } // a closed store fails quietly, it does not recreate the file
        XCTAssertFalse(FileManager.default.fileExists(atPath: url.path))
    }

    // MARK: the cap on held messages (SYNC_PROTOCOL.md §7.7, M22)

    /// The timeline's seqs are one unbroken run from the window's start to the newest message.
    private func unbroken(_ store: Store, _ channelId: String) -> Bool {
        let seqs = store.messages(channelId).compactMap(\.seq)
        return seqs.first == store.channel(channelId)?.oldestLoadedSeq && zip(seqs, seqs.dropFirst()).allSatisfy { $1 == $0 + 1 }
    }

    func testLoadingKeepsTheNewest500MessagesPerChannelAndMovesTheWindowPastThePrunedOnes() throws {  // §7.7
        let server = FakeServer()
        let alice = server.addUser("alice")
        let channel = server.createChannel("general", ownerId: alice.id)
        let messages = server.seed(channel.id, senderId: alice.id, count: 520)
        let path = FileManager.default.temporaryDirectory.appendingPathComponent("trim-\(UUID().uuidString).db").path
        defer { for suffix in ["", "-wal", "-shm"] { try? FileManager.default.removeItem(atPath: path + suffix) } }
        let persistence = try SQLitePersistence(db: SQLiteDatabase(path: path))
        defer { persistence.close() }
        let writer = Store(persistence: persistence)
        writer.upsertChannel(channel, isMember: true)
        writer.updateChannel(channel.id) { $0.syncedSeq = 520; $0.lastSeq = 520; $0.oldestLoadedSeq = 0; $0.hasOlder = false }
        for message in messages { writer.upsertMessage(message) }
        writer.putPlaceholder(MessageState(placeholderFor: "c1", channelId: channel.id, senderId: alice.id, body: "unsent", createdAt: "9999"))

        let reader = Store(persistence: persistence)
        reader.load()
        let timeline = reader.messages(channel.id)
        XCTAssertEqual(timeline.count, 501)
        XCTAssertEqual([timeline[0].body, timeline[499].body, timeline[500].body], ["m21", "m520", "unsent"])
        XCTAssertEqual(reader.channel(channel.id).map { [$0.oldestLoadedSeq, $0.syncedSeq] }, [21, 520])
        XCTAssertEqual(reader.channel(channel.id)?.hasOlder, true)
        let stored = try persistence.loadAll()
        XCTAssertEqual(stored.messages.count, 501) // pruned on disk too; the pending row stays
        XCTAssertEqual(stored.channels.first?.oldestLoadedSeq, 21)
    }

    func testLeavingAConversationTrimsItNeverWhileOpenAndItPagesBackInWithoutAGap() async throws {  // §7.7
        let w = makeWorld() // pages of 3
        let other = w.server.createChannel("random", ownerId: w.alice.id)
        w.server.join(other.id, w.bob.id)
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        for i in 1...620 { try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m\(i)") }
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).count, 620) // open: every live row stays

        await w.engine.openChannel(other.id)
        await settle(w.engine)
        let kept = w.store.messages(w.channel.id)
        XCTAssertEqual(kept.count, 500)
        XCTAssertEqual([kept.first?.body, kept.last?.body], ["m121", "m620"])
        XCTAssertEqual(w.store.channel(w.channel.id).map { [$0.oldestLoadedSeq, $0.syncedSeq] }, [121, 620])
        XCTAssertEqual(w.store.channel(w.channel.id)?.hasOlder, true)

        await w.engine.openChannel(w.channel.id)
        await w.engine.loadOlder(w.channel.id) // back from the window's new start, with no gap
        XCTAssertEqual(w.store.messages(w.channel.id).prefix(4).map(\.body), ["m118", "m119", "m120", "m121"])
        XCTAssertTrue(unbroken(w.store, w.channel.id))

        w.engine.closeConversation() // back to the list (iPhone): the conversation left is trimmed as well
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).count, 500)
        XCTAssertEqual(w.store.messages(w.channel.id).first?.body, "m121")
        w.engine.stop()
    }

    func testAChannelNobodyLooksAtIsTrimmedOnceLiveRowsPassTheCapByTheMargin() async throws {  // §7.7
        let w = makeWorld()
        let other = w.server.createChannel("random", ownerId: w.alice.id)
        w.server.join(other.id, w.bob.id)
        await w.engine.start()
        await w.engine.openChannel(w.channel.id) // synced: its live rows are kept
        let (topic, _) = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "topic")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "r1", parentId: topic.id)
        await settle(w.engine)
        await w.engine.loadReplies(w.channel.id, parentId: topic.id)
        await w.engine.openChannel(other.id)
        await settle(w.engine)
        XCTAssertTrue(w.engine.threadComplete(topic.id)) // nothing to trim yet

        for i in 1...650 { try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m\(i)") }
        await settle(w.engine)
        let held = w.store.messages(w.channel.id)
        XCTAssertTrue((500...600).contains(held.count), "\(held.count)")
        XCTAssertEqual(held.last?.body, "m650")
        XCTAssertTrue(unbroken(w.store, w.channel.id))
        XCTAssertEqual(w.store.channel(w.channel.id)?.hasOlder, true)
        XCTAssertEqual(w.store.channel(w.channel.id)?.syncedSeq, 652)
        XCTAssertFalse(w.engine.threadComplete(topic.id)) // its reply went: opening it fetches the replies again (§10.2)
        w.engine.stop()
    }

    func testAnOpenThreadKeepsItsChannelWholeUntilItCloses() async throws {  // §7.7
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        for i in 1...520 { try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m\(i)") }
        await settle(w.engine)
        let thread = w.engine.viewing(w.channel.id)
        let behind = w.engine.viewing(w.channel.id) // a second view of the same channel
        w.engine.closeConversation() // the thread stays open over the list, as one opened from 「スレッド」
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).count, 520)
        for i in 521...610 { try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m\(i)") }
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).count, 610) // past the cap and margin, still shown

        thread()
        thread() // once only: the other view still holds the rows
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).count, 610)
        behind()
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).count, 500)
        XCTAssertEqual(w.store.messages(w.channel.id).first?.body, "m111")
        w.engine.stop()
    }

    func testAPageStillLoadingLandsBeforeTheTrimSoTheWindowHasNoGap() async throws {  // §7.7
        let w = makeWorld() // pages of 3
        w.server.seed(w.channel.id, senderId: w.alice.id, count: 10)
        await w.engine.start()
        await w.engine.openChannel(w.channel.id) // the newest page: m8...m10
        for i in 11...630 { try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m\(i)") }
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id)?.oldestLoadedSeq, 8)

        var resume: CheckedContinuation<Void, Never>?
        w.api.beforeHistory = { await withCheckedContinuation { resume = $0 } }
        let paging = Task { await w.engine.loadOlder(w.channel.id) }
        for _ in 0..<200 where resume == nil { await Task.yield() }
        XCTAssertNotNil(resume) // the page before seq 8 is on its way …
        w.engine.closeConversation() // … when the reader leaves
        w.api.beforeHistory = nil
        resume?.resume()
        await paging.value
        await settle(w.engine)
        let kept = w.store.messages(w.channel.id)
        XCTAssertEqual(kept.count, 500)
        XCTAssertEqual([kept.first?.body, kept.last?.body], ["m131", "m630"]) // the page landed first, then the trim
        XCTAssertTrue(unbroken(w.store, w.channel.id))
        w.engine.stop()
    }
}

/// The threads list's reply previews (THREADS.md §5): GET /threads `latest_replies`, kept live by message events.
extension SyncEngineTests {
    private func previewWorld(previews: Bool = true) async throws -> (World, MessageOut) {
        let w = makeWorld()
        w.server.threadPreviews = previews
        let carol = w.server.addUser("carol")
        w.server.join(w.channel.id, carol.id)
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await w.engine.send(w.channel.id, body: "topic")
        await settle(w.engine)
        let parent = try w.server.messageByBody(w.channel.id, "topic")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "first", parentId: parent.id)
        try w.server.post(channelId: w.channel.id, senderId: carol.id, body: "second", parentId: parent.id)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "third", parentId: parent.id)
        await w.engine.flushThreads()
        await settle(w.engine)
        await w.engine.loadThreads(filter: "all")
        return (w, parent)
    }

    func testThreadsListShowsTheNewestRepliesAndKeepsThemLive() async throws {
        let (w, parent) = try await previewWorld()
        XCTAssertEqual(w.store.threads[parent.id]?.latestReplies?.map(\.body), ["second", "third"])
        let card = try XCTUnwrap(ThreadCardRules.replies(try XCTUnwrap(w.store.threads[parent.id]), me: w.bob.id, isBlocked: { _ in false }))
        XCTAssertEqual(card.more, 1)
        XCTAssertEqual(card.replies.map(\.unread), [true, true])

        // Events (and the replies held here) keep the newest two.
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "fourth", parentId: parent.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.threads[parent.id]?.latestReplies?.map(\.body), ["third", "fourth"])
        let fourth = try w.server.messageByBody(w.channel.id, "fourth")
        _ = try w.server.edit(channelId: w.channel.id, userId: w.alice.id, messageId: fourth.id, body: "fourth (edited)")
        await settle(w.engine)
        XCTAssertEqual(w.store.threads[parent.id]?.latestReplies?.map(\.body), ["third", "fourth (edited)"])
        await w.engine.loadReplies(w.channel.id, parentId: parent.id)
        _ = try w.server.delete(channelId: w.channel.id, userId: w.alice.id, messageId: fourth.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.threads[parent.id]?.latestReplies?.map(\.body), ["second", "third"])
        w.engine.stop()
    }

    func testThreadPreviewsFollowMessagesWithoutTheList() {
        // The store alone: a reply event changes the card with no GET /threads.
        let store = Store()
        func reply(_ id: String, _ seq: Int, sender: String = "u2") -> MessageOut {
            MessageOut(id: id, channelId: "c1", senderId: sender, seq: seq, updatedSeq: seq, clientMsgId: nil, body: id, createdAt: "2026-10-07T01:00:00Z",
                       editedAt: nil, deleted: false, parentId: "p")
        }
        let parent = MessageOut(id: "p", channelId: "c1", senderId: "me", seq: 1, updatedSeq: 1, clientMsgId: nil, body: "topic",
                                createdAt: "2026-10-07T00:00:00Z", editedAt: nil, deleted: false, replyCount: 3)
        let state = ThreadState(parentId: "p", channelId: "c1", following: true, lastReadSeq: 3, unreadCount: 1, mentionCount: 0, replyCount: 3,
                                lastReplyAt: nil, participantIds: [])
        store.setThreadPage(filter: "all", items: [ThreadItem(parent: parent, state: state, latestReplies: [reply("b", 3), reply("c", 4)])],
                            cursor: nil, append: false, pageSize: 50)
        store.upsertMessage(reply("d", 5))
        XCTAssertEqual(store.threads["p"]?.latestReplies?.map(\.id), ["c", "d"])
        store.setBlocked("u9", on: true)
        store.upsertMessage(reply("e", 6, sender: "u9")) // someone I blocked: not in the card
        XCTAssertEqual(store.threads["p"]?.latestReplies?.map(\.id), ["c", "d"])
        let card = ThreadCardRules.replies(store.threads["p"]!, me: "me", isBlocked: store.isBlocked)!
        XCTAssertEqual(card.replies.map(\.unread), [true, true]) // both after my position 3
        XCTAssertEqual(card.more, 1)
        // An older server: no previews, the card is the parent only, and events add none.
        store.setThreadPage(filter: "all", items: [ThreadItem(parent: parent, state: state)], cursor: nil, append: false, pageSize: 50)
        store.upsertMessage(reply("f", 7))
        XCTAssertNil(store.threads["p"]?.latestReplies)
        XCTAssertNil(ThreadCardRules.replies(store.threads["p"]!, me: "me", isBlocked: { _ in false }))
    }

    func testThreadsFilterSwitchesLocallyBeforeTheFetch() {
        // 「すべて」/「未読」: the rows held are filtered at once; a page for the filter left meanwhile only adds rows.
        let store = Store()
        func item(_ id: String, unread: Int, minute: Int) -> ThreadItem {
            let at = String(format: "2026-10-07T01:%02d:00Z", minute)
            let parent = MessageOut(id: id, channelId: "c1", senderId: "me", seq: minute, updatedSeq: minute, clientMsgId: nil, body: id,
                                    createdAt: at, editedAt: nil, deleted: false, replyCount: 1)
            return ThreadItem(parent: parent, state: ThreadState(parentId: id, channelId: "c1", following: true, lastReadSeq: 0, unreadCount: unread,
                                                                 mentionCount: 0, replyCount: 1, lastReplyAt: at, participantIds: []))
        }
        store.setThreadPage(filter: "all", items: [item("a", unread: 1, minute: 3), item("b", unread: 0, minute: 2), item("c", unread: 2, minute: 1)],
                            cursor: "next", append: false, pageSize: 3)
        XCTAssertTrue(store.threadsHasMore)
        store.selectThreadsFilter("unread")
        XCTAssertEqual(store.threadsFilter, "unread")
        XCTAssertEqual(store.threadList().map(\.parent.id), ["a", "c"])
        XCTAssertFalse(store.threadsHasMore) // 「さらに表示」 waits for the unread page's cursor
        XCTAssertNil(store.threadsCursor)
        store.selectThreadsFilter("all")
        XCTAssertEqual(store.threadList().map(\.parent.id), ["a", "b", "c"])
        // The unread page arrives after the switch back: its rows merge, the filter, cursor and held rows stay.
        store.setThreadPage(filter: "unread", items: [item("d", unread: 1, minute: 4)], cursor: "u", append: false, pageSize: 1)
        XCTAssertEqual(store.threadsFilter, "all")
        XCTAssertNil(store.threadsCursor)
        XCTAssertEqual(store.threadList().map(\.parent.id), ["d", "a", "b", "c"])
        // The page of the filter shown sets it all, as before.
        store.setThreadPage(filter: "all", items: [item("d", unread: 1, minute: 4)], cursor: "n2", append: false, pageSize: 1)
        XCTAssertEqual(store.threadsCursor, "n2")
        XCTAssertTrue(store.threadsHasMore)
    }

    func testThreadsListFromAnOlderServerHasNoPreviews() async throws {
        let (w, parent) = try await previewWorld(previews: false)
        XCTAssertNotNil(w.store.threads[parent.id])
        XCTAssertNil(w.store.threads[parent.id]?.latestReplies)
        w.engine.stop()
    }

    // MARK: THREADS.md §5 「元のメッセージの削除」

    /// Bob's thread open (replies fetched); `rootSender` posts the root, alice replies. The watch has seen it live.
    private func openThread(_ w: World, rootSender: String) async throws -> (MessageOut, ThreadRootWatch) {
        w.engine.isActive = { true }
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        let root = try w.server.post(channelId: w.channel.id, senderId: rootSender, body: "root").0
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "reply", parentId: root.id)
        await settle(w.engine)
        var watch = ThreadRootWatch()
        let loaded = await w.engine.loadReplies(w.channel.id, parentId: root.id)
        XCTAssertTrue(loaded)
        watch.repliesLoaded(rootDeleted: w.store.deletedThreadRoots.contains(root.id))
        XCTAssertEqual(watch.next(rootDeleted: w.store.deletedThreadRoots.contains(root.id)), .show)
        return (root, watch)
    }

    func testRootDeletedByAnEventClosesTheThreadWithTheNotice() async throws {
        let w = makeWorld()
        let controller = AppController()
        var (root, watch) = try await openThread(w, rootSender: w.alice.id)
        try w.server.delete(channelId: w.channel.id, userId: w.alice.id, messageId: root.id)
        await settle(w.engine)
        XCTAssertTrue(w.store.deletedThreadRoots.contains(root.id))
        XCTAssertEqual(watch.next(rootDeleted: true), .close)
        controller.threadClosedForDeletedRoot(root.id)
        XCTAssertEqual(controller.notice, "元のメッセージが削除されたため、スレッドを閉じました")
        XCTAssertEqual(watch.next(rootDeleted: true), .deletedState) // closes once
        w.engine.stop()
    }

    func testMyOwnDeleteFromTheThreadClosesItWithoutTheNotice() async throws {
        let w = makeWorld()
        let controller = AppController()
        var (root, watch) = try await openThread(w, rootSender: w.bob.id)
        controller.markThreadRootDeletedHere(root.id) // the thread screen's root row (MessageSheets)
        _ = w.store.upsertMessage(try w.server.delete(channelId: w.channel.id, userId: w.bob.id, messageId: root.id)) // the answer
        await settle(w.engine)
        XCTAssertEqual(watch.next(rootDeleted: w.store.deletedThreadRoots.contains(root.id)), .close)
        controller.threadClosedForDeletedRoot(root.id)
        XCTAssertNil(controller.notice)
        // The mark is taken: another thread's root deleted later shows the notice.
        controller.threadClosedForDeletedRoot("other")
        XCTAssertNotNil(controller.notice)
        w.engine.stop()
    }

    func testAThreadOpenedAfterItsRootWasDeletedSaysSoInsteadOfClosing() async throws {
        let w = makeWorld()
        w.engine.isActive = { true }
        await w.engine.start()
        let root = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "root").0
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "reply", parentId: root.id)
        try w.server.delete(channelId: w.channel.id, userId: w.alice.id, messageId: root.id)
        await settle(w.engine)
        // A stale link: the replies answer 404, which is the deletion (no thread, no error).
        var watch = ThreadRootWatch()
        let loaded = await w.engine.loadReplies(w.channel.id, parentId: root.id)
        XCTAssertFalse(loaded)
        let deleted = w.store.deletedThreadRoots.contains(root.id)
        XCTAssertTrue(deleted)
        watch.repliesLoaded(rootDeleted: deleted)
        XCTAssertEqual(watch.next(rootDeleted: deleted), .deletedState)
        w.engine.stop()
    }

    func testARootDeletionDropsTheThreadRowAndItsReplyDraft() async throws {
        let w = makeWorld()
        let (root, _) = try await openThread(w, rootSender: w.bob.id)
        await w.engine.loadThreads(filter: "all")
        XCTAssertNotNil(w.store.threads[root.id])
        w.store.setDraft(w.channel.id, parentId: root.id) { $0.text = "書きかけ" }
        w.store.setDraft(w.channel.id) { $0.text = "チャンネルの書きかけ" }
        try w.server.delete(channelId: w.channel.id, userId: w.bob.id, messageId: root.id) // another device of mine
        await settle(w.engine)
        XCTAssertNil(w.store.threads[root.id])
        XCTAssertEqual(w.store.draft(w.channel.id, parentId: root.id).text, "")
        XCTAssertEqual(w.store.draft(w.channel.id).text, "チャンネルの書きかけ")
        w.engine.stop()
    }

    func testRepliesAnswering404ForgetTheThreadLikeADeletion() async throws {
        let w = makeWorld()
        let (root, _) = try await openThread(w, rootSender: w.bob.id)
        w.store.setDraft(w.channel.id, parentId: root.id) { $0.text = "書きかけ" }
        w.server.holdEvents = true // the deletion is missed (no event reaches this device)
        try w.server.delete(channelId: w.channel.id, userId: w.bob.id, messageId: root.id)
        XCTAssertFalse(w.store.deletedThreadRoots.contains(root.id))
        let loaded = await w.engine.loadReplies(w.channel.id, parentId: root.id) // the refetch on reconnecting
        XCTAssertFalse(loaded)
        XCTAssertTrue(w.store.deletedThreadRoots.contains(root.id))
        XCTAssertNil(w.store.message(w.channel.id, root.id))
        XCTAssertEqual(w.store.draft(w.channel.id, parentId: root.id).text, "")
        w.engine.stop()
    }

    /// A thread opened from 「スレッド」 with no timeline of its channel: the root is held by the list's row only, and its
    /// message.deleted still reaches the thread (the engine took events only for rows it held).
    func testARootHeldOnlyByTheThreadsListTakesItsDeletion() async throws {
        let w = makeWorld()
        let root = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "root").0
        try w.server.post(channelId: w.channel.id, senderId: w.bob.id, body: "my reply", parentId: root.id)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "<@\(w.bob.id)> reply", parentId: root.id)
        await w.engine.start() // no conversation open
        await settle(w.engine)
        await w.engine.loadThreads(filter: "all")
        XCTAssertNil(w.store.channel(w.channel.id)?.syncedSeq)
        XCTAssertNil(w.store.message(w.channel.id, root.id))
        XCTAssertNotNil(w.store.threads[root.id])
        XCTAssertEqual(w.store.threadSummary.mentionCount, 1)
        var watch = ThreadRootWatch()
        let loaded = await w.engine.loadReplies(w.channel.id, parentId: root.id)
        XCTAssertTrue(loaded)
        watch.repliesLoaded(rootDeleted: w.store.deletedThreadRoots.contains(root.id))

        try w.server.delete(channelId: w.channel.id, userId: w.alice.id, messageId: root.id)
        await settle(w.engine)
        XCTAssertTrue(w.store.deletedThreadRoots.contains(root.id))
        XCTAssertNil(w.store.threads[root.id])
        XCTAssertEqual(w.store.threadList().count, 0)
        XCTAssertEqual(w.store.threadSummary.mentionCount, 0) // its unread mention leaves the badge with it
        XCTAssertEqual(watch.next(rootDeleted: true), .close)
        w.engine.stop()
    }

    /// The deletion shown before the server answers (hideMessage) is not the root's deletion yet: a refusal puts it back,
    /// and the thread, its row and its draft stay.
    func testARootHiddenBeforeTheAnswerKeepsItsThread() async throws {
        let w = makeWorld()
        let (root, _) = try await openThread(w, rootSender: w.bob.id)
        w.store.setDraft(w.channel.id, parentId: root.id) { $0.text = "書きかけ" }
        var hidden = try XCTUnwrap(w.store.message(w.channel.id, root.id))
        let shown = hidden
        hidden.deleted = true
        w.store.upsertMessage(hidden, replacingSameVersion: true)
        XCTAssertFalse(w.store.deletedThreadRoots.contains(root.id))
        XCTAssertEqual(w.store.draft(w.channel.id, parentId: root.id).text, "書きかけ")
        w.store.upsertMessage(shown, replacingSameVersion: true) // refused
        XCTAssertNotNil(w.store.message(w.channel.id, root.id))
        w.engine.stop()
    }

    // MARK: §10.6: a deletion leaves the counts (2026-10-09, a DM deleted before it was read kept its red badge)

    func testAnUnreadDmDeletedBeforeItWasReadLeavesTheBadge() async throws {
        let w = makeWorld()
        let dm = w.server.createChannel("dm", ownerId: w.alice.id, type: "dm")
        w.server.join(dm.id, w.bob.id)
        var badges: [Int] = []
        w.engine.onBadge = { badges.append($0) }
        var read: [String] = []
        w.engine.onRead = { read.append($0) }
        await w.engine.start()
        await settle(w.engine)
        let message = try w.server.post(channelId: dm.id, senderId: w.alice.id, body: "oops").0
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(dm.id)?.unreadCount, 1)
        XCTAssertEqual(w.store.badgeCount, 1)
        XCTAssertNil(w.store.channel(dm.id)?.syncedSeq) // never opened: the row is not held
        try w.server.delete(channelId: dm.id, userId: w.alice.id, messageId: message.id)
        await settle(w.engine)
        await w.engine.flushReads()
        let channel = try XCTUnwrap(w.store.channel(dm.id))
        XCTAssertEqual(channel.unreadCount, 0)
        XCTAssertEqual(channel.mentionCount, 0)
        XCTAssertNil(channel.firstUnreadAt)
        XCTAssertEqual(w.store.badgeCount, 0)
        XCTAssertEqual(badges.last, 0)
        XCTAssertEqual(read, [dm.id])
        XCTAssertFalse(w.api.calls.contains("markRead")) // nothing left to ask
        w.engine.stop()
    }

    func testAMentionNotHeldDeletedAsksTheServerForTheCounts() async throws {
        let w = makeWorld()
        w.server.activity[w.bob.id] = ActivitySummary(readAt: "2026-10-09T00:00:00Z", unreadCount: 1, mentionUnread: true)
        await w.engine.start()
        await settle(w.engine)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "first")
        let mention = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "<@\(w.bob.id)> look").0
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "third")
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 3)
        XCTAssertEqual(w.store.channel(w.channel.id)?.mentionCount, 1)
        XCTAssertEqual(w.store.badgeCount, 1)
        w.server.activity[w.bob.id] = ActivitySummary(readAt: "2026-10-09T00:00:00Z", unreadCount: 0, mentionUnread: false)
        try w.server.delete(channelId: w.channel.id, userId: w.alice.id, messageId: mention.id)
        await settle(w.engine)
        await w.engine.flushReads()
        await settle(w.engine)
        await w.engine.flushActivity()
        XCTAssertTrue(w.api.calls.contains("markRead"))
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 2)
        XCTAssertEqual(w.store.channel(w.channel.id)?.mentionCount, 0) // the server's answer
        XCTAssertEqual(w.store.channel(w.channel.id)?.lastReadSeq, 0) // PUT {last_read_seq: 0} moved nothing
        XCTAssertEqual(w.store.badgeCount, 0)
        XCTAssertEqual(w.store.activity?.unreadCount, 0) // the activity badge was read again
        w.engine.stop()
    }

    func testAHeldMentionDeletedDropsAtOnceWithoutAsking() async throws {
        let w = makeWorld()
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "first")
        let mention = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "<@\(w.bob.id)> look").0
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)
        XCTAssertNotNil(w.store.message(w.channel.id, id: mention.id))
        XCTAssertEqual(w.store.channel(w.channel.id)?.mentionCount, 1)
        try w.server.delete(channelId: w.channel.id, userId: w.alice.id, messageId: mention.id)
        await settle(w.engine)
        await w.engine.flushReads()
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 1)
        XCTAssertEqual(w.store.channel(w.channel.id)?.mentionCount, 0)
        XCTAssertFalse(w.api.calls.contains("markRead"))
        w.engine.stop()
    }

    /// A count no held row backs (a store persisted by an older build) is asked again when the conversation opens.
    func testOpeningAConversationWhoseCountNoRowBacksAsksTheServer() async throws {
        let w = makeWorld()
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "read")
        _ = try w.server.markRead(userId: w.bob.id, channelId: w.channel.id, seq: 1)
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)
        w.store.updateChannel(w.channel.id) { $0.unreadCount = 2; $0.mentionCount = 1 } // stale
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)
        await w.engine.flushReads()
        await settle(w.engine)
        XCTAssertTrue(w.api.calls.contains("markRead"))
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 0)
        XCTAssertEqual(w.store.channel(w.channel.id)?.mentionCount, 0)
        w.engine.stop()
    }

    /// §10.6: a counted row deleted while its events were lost comes back as a tombstone in the catch-up: the server
    /// says what is left.
    func testACatchUpBringingATombstoneOfACountedRowAsksTheServer() async throws {
        let w = makeWorld()
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)
        let gone = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "<@\(w.bob.id)> gone").0 // 1, counted live
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "stays") // 2
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 2)
        w.server.sockets.forEach { $0.dropNext = 1 }
        try w.server.delete(channelId: w.channel.id, userId: w.alice.id, messageId: gone.id) // 3, its event lost
        try w.server.post(channelId: w.channel.id, senderId: w.bob.id, body: "mine", advanceRead: false) // 4: the gap
        await settle(w.engine)
        await w.engine.flushReads()
        await settle(w.engine)
        XCTAssertEqual(w.store.channel(w.channel.id)?.syncedSeq, 4)
        XCTAssertTrue(w.api.calls.contains("markRead"))
        XCTAssertEqual(w.store.channel(w.channel.id)?.unreadCount, 1)
        XCTAssertEqual(w.store.channel(w.channel.id)?.mentionCount, 0)
        w.engine.stop()
    }
}

/// 「スレッド」's 「すべて既読にする」 (THREADS.md §3.2): POST /threads/read-all and threads.read_all.
extension SyncEngineTests {
    /// bob follows two threads with alice's unread replies (one mentions him); the list is loaded, one thread's replies held.
    private func readAllWorld(activityUnread: Int = 0) async throws -> (World, first: MessageOut, second: MessageOut) {
        let w = makeWorld()
        w.server.activity[w.bob.id] = ActivitySummary(readAt: "2026-09-30T00:00:00Z", unreadCount: activityUnread, mentionUnread: activityUnread > 0)
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await w.engine.send(w.channel.id, body: "topic 1")
        await w.engine.send(w.channel.id, body: "topic 2")
        await settle(w.engine)
        let first = try w.server.messageByBody(w.channel.id, "topic 1")
        let second = try w.server.messageByBody(w.channel.id, "topic 2")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "<@\(w.bob.id)> a", parentId: first.id)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "b", parentId: first.id)
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "c", parentId: second.id)
        await w.engine.flushThreads()
        await settle(w.engine)
        await w.engine.loadThreads(filter: "all")
        await w.engine.loadReplies(w.channel.id, parentId: first.id)
        XCTAssertEqual(w.store.threadSummary, ThreadSummary(unreadCount: 2, mentionCount: 1))
        XCTAssertEqual(w.store.threads[first.id]?.state.unreadCount, 2)
        return (w, first, second)
    }

    func testAllThreadsReadShowsAtOnceThenTakesTheServersAnswer() async throws {
        let (w, first, second) = try await readAllWorld(activityUnread: 1)
        XCTAssertNotNil(w.store.activity)
        let newestFirst = try w.server.messageByBody(w.channel.id, "b").seq
        let newestSecond = try w.server.messageByBody(w.channel.id, "c").seq
        // The first badge change comes before the request: every row read (to the newest reply held), the badge at 0.
        var optimistic: (summary: ThreadSummary, first: ThreadState?, second: ThreadState?, calls: [String])?
        w.engine.onBadge = { [store = w.store, api = w.api] _ in
            if optimistic == nil { optimistic = (store.threadSummary, store.threads[first.id]?.state, store.threads[second.id]?.state, api.calls) }
        }
        let summaryCallsBefore = w.api.calls.filter { $0 == "activitySummary" }.count
        try await w.engine.markAllThreadsRead()
        let seen = try XCTUnwrap(optimistic)
        XCTAssertFalse(seen.calls.contains("readAllThreads"))
        XCTAssertEqual(seen.summary, ThreadSummary(unreadCount: 0, mentionCount: 0))
        XCTAssertEqual(seen.first?.unreadCount, 0)
        XCTAssertEqual(seen.first?.mentionCount, 0)
        XCTAssertEqual(seen.first?.lastReadSeq, newestFirst) // its replies are held here
        XCTAssertEqual(seen.second?.unreadCount, 0)
        XCTAssertEqual(seen.second?.lastReadSeq, newestSecond) // held from its live event (the channel is open)

        // The answer: the positions the server reached, the badge its summary; the activity badge is fetched now.
        XCTAssertEqual(w.store.threads[first.id]?.state.lastReadSeq, newestFirst)
        XCTAssertEqual(w.store.threads[second.id]?.state.lastReadSeq, newestSecond)
        XCTAssertEqual(w.store.threadSummary, ThreadSummary(unreadCount: 0, mentionCount: 0))
        XCTAssertEqual(w.store.threadList(filter: "unread").count, 0)
        XCTAssertGreaterThan(w.api.calls.filter { $0 == "activitySummary" }.count, summaryCallsBefore)
        XCTAssertEqual(try w.server.threadState(userId: w.bob.id, parentId: first.id).lastReadSeq, newestFirst)
        XCTAssertEqual(try w.server.threadState(userId: w.bob.id, parentId: second.id).lastReadSeq, newestSecond)

        // The event of my own call changes nothing more.
        await w.engine.flushThreads()
        await settle(w.engine)
        XCTAssertEqual(w.store.threads[second.id]?.state.lastReadSeq, newestSecond)
        XCTAssertEqual(w.store.threadSummary, ThreadSummary(unreadCount: 0, mentionCount: 0))
        // Nothing left to read: no rows, no event.
        XCTAssertEqual(w.server.readAllThreads(w.bob.id).threads, [])
        w.engine.stop()
    }

    func testAFailedAllThreadsReadPutsTheRowsAndTheBadgeBack() async throws {
        let (w, first, second) = try await readAllWorld()
        // A third unread thread held here (its reply mentions bob)...
        await w.engine.send(w.channel.id, body: "topic 3")
        await settle(w.engine)
        let third = try w.server.messageByBody(w.channel.id, "topic 3")
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "<@\(w.bob.id)> d", parentId: third.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.threads[third.id]?.state.unreadCount, 1)
        XCTAssertEqual(w.store.threadSummary, ThreadSummary(unreadCount: 3, mentionCount: 2))
        // ...while the server's summary counts two more unread threads this device does not hold.
        let summary = ThreadSummary(unreadCount: 5, mentionCount: 2)
        w.store.setThreadSummary(summary)
        let before = (w.store.threads[first.id]?.state, w.store.threads[second.id]?.state, w.store.threads[third.id]?.state)
        w.api.failures["readAllThreads"] = [ApiError.network(URLError(.notConnectedToInternet))]
        do {
            try await w.engine.markAllThreadsRead()
            XCTFail("the error reaches the caller")
        } catch {}
        XCTAssertEqual(w.store.threads[first.id]?.state, before.0)
        XCTAssertEqual(w.store.threads[second.id]?.state, before.1)
        XCTAssertEqual(w.store.threads[third.id]?.state, before.2)
        // The badge is the server's count from before, not the held rows' (3, 2) that putting the rows back added up.
        XCTAssertEqual(w.store.threadSummary, summary)
        XCTAssertEqual(w.store.badgeCount, 2) // the thread mentions again
        XCTAssertEqual(try w.server.threadState(userId: w.bob.id, parentId: first.id).lastReadSeq, 0)
        // Then the server is asked again (for whatever changed meanwhile), as after a thread.updated.
        let threadCallsBefore = w.api.calls.filter { $0 == "threads" }.count
        await w.engine.flushThreads()
        await settle(w.engine)
        XCTAssertGreaterThan(w.api.calls.filter { $0 == "threads" }.count, threadCallsBefore)
        XCTAssertEqual(w.store.threadSummary, w.server.threadSummary(for: w.bob.id))
        XCTAssertEqual(w.store.threadSummary, ThreadSummary(unreadCount: 3, mentionCount: 2))
        w.engine.stop()
    }

    func testAllThreadsReadOnAnotherDeviceArrivesAsOneEvent() async throws {
        let (w, first, second) = try await readAllWorld()
        let newestSecond = try w.server.messageByBody(w.channel.id, "c").seq
        w.server.readAllThreads(w.bob.id) // another of bob's devices
        await settle(w.engine)
        XCTAssertEqual(w.store.threads[first.id]?.state.unreadCount, 0)
        XCTAssertEqual(w.store.threads[second.id]?.state.lastReadSeq, newestSecond)
        XCTAssertEqual(w.store.threadSummary, ThreadSummary(unreadCount: 0, mentionCount: 0))
        XCTAssertEqual(w.store.badgeCount, 0)
        w.engine.stop()
    }

    func testAllThreadsReadNeverMovesAPositionBackAndTakesTheSummary() async throws {
        let (w, first, second) = try await readAllWorld()
        let newestFirst = try w.server.messageByBody(w.channel.id, "b").seq
        // This device read the first thread to its end already; an answer from an older position does not undo it.
        w.engine.isActive = { true }
        w.engine.markThreadRead(first.id, seq: newestFirst)
        XCTAssertEqual(w.store.threads[first.id]?.state.unreadCount, 0)
        let summary = ThreadSummary(unreadCount: 1, mentionCount: 0)
        w.engine.applyThreadsReadAll(ThreadsReadAllOut(summary: summary, threads: [
            ThreadReadStateOut(parentId: first.id, channelId: w.channel.id, lastReadSeq: 1, unreadCount: 1, mentionCount: 1),
            ThreadReadStateOut(parentId: second.id, channelId: w.channel.id, lastReadSeq: 0, unreadCount: 1, mentionCount: 0),
            ThreadReadStateOut(parentId: "not-held", channelId: w.channel.id, lastReadSeq: 9, unreadCount: 0, mentionCount: 0),
        ]))
        XCTAssertEqual(w.store.threads[first.id]?.state.lastReadSeq, newestFirst)
        XCTAssertEqual(w.store.threads[first.id]?.state.unreadCount, 0)
        XCTAssertEqual(w.store.threads[first.id]?.state.mentionCount, 0)
        XCTAssertEqual(w.store.threads[second.id]?.state.unreadCount, 1)
        XCTAssertNil(w.store.threads["not-held"])
        XCTAssertEqual(w.store.threadSummary, summary) // the badge is the server's
        w.engine.stop()
    }

    // MARK: a post sent from a message's surroundings (SYNC_PROTOCOL.md §10.1 4.)

    /// User report 2026-10-10: in a long channel, jumped to a pinned message (the conversation shows the server's window
    /// around it, far from the newest rows), then sent a message: it did not appear until 「最新の会話へ」. A top-level post
    /// sent from here leaves the focus for the live conversation, which ends with the newest rows and the post.
    func testAPostSentFromAMessagesSurroundingsLeavesThemForTheNewestRows() async throws {
        let w = makeWorld() // pages of 3
        var posted: [MessageOut] = []
        for i in 1...20 { posted.append(try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "m\(i)").0) }
        w.engine.isActive = { true }
        await w.engine.start()
        await w.engine.openChannel(w.channel.id)
        await settle(w.engine)
        XCTAssertEqual(w.store.messages(w.channel.id).map(\.seq), [18, 19, 20])
        let controller = AppController(defaults: UserDefaults(suiteName: "focus-send-\(UUID())")!)
        controller.attachForTesting(store: w.store, engine: w.engine)
        // Opened at a pin far from the newest rows: the server's window around it (GET /messages/{id}/context).
        controller.messageFocus = .init(channelId: w.channel.id, messageId: posted[4].id, parentId: nil, context: posted[2...7].map(MessageState.init))

        // Rows from others, a reply in a thread and a post elsewhere leave the window as it is.
        try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "from alice")
        await w.engine.send(w.channel.id, body: "a reply", parentId: posted[4].id)
        await settle(w.engine)
        XCTAssertEqual(controller.messageFocus?.messageId, posted[4].id)
        XCTAssertNil(controller.focusLeftByPost)

        await w.engine.send(w.channel.id, body: "from the pin")
        XCTAssertNil(controller.messageFocus) // no window, no highlight
        XCTAssertEqual(controller.focusLeftByPost, w.channel.id) // ChannelView lands at the newest row, not on a divider
        await settle(w.engine)
        let rows = w.store.messages(w.channel.id)
        XCTAssertEqual(rows.last?.body, "from the pin")
        XCTAssertEqual(rows.map(\.seq), [18, 19, 20, 21, 23]) // the newest rows (22 is the reply), then the post
        XCTAssertEqual(ReadGate.openTarget(rows, focusId: nil, mark: nil, meId: w.bob.id), .bottom)
        w.engine.stop()
    }

    /// A poll of mine (its own endpoint, no placeholder) leaves the surroundings the same way; one into another
    /// conversation does not.
    func testAPollOfMineLeavesTheSurroundingsOfItsConversationOnly() async throws {
        let w = makeWorld()
        let pinned = try w.server.post(channelId: w.channel.id, senderId: w.alice.id, body: "pinned").0
        let controller = AppController(defaults: UserDefaults(suiteName: "focus-poll-\(UUID())")!)
        controller.attachForTesting(store: w.store, engine: w.engine)
        controller.messageFocus = .init(channelId: "elsewhere", messageId: "x", parentId: nil, context: [])
        w.engine.postedFromHere(try w.server.post(channelId: w.channel.id, senderId: w.bob.id, body: "poll").0)
        XCTAssertEqual(controller.messageFocus?.messageId, "x")
        controller.messageFocus = .init(channelId: w.channel.id, messageId: pinned.id, parentId: nil, context: [MessageState(pinned)])
        w.engine.postedFromHere(try w.server.post(channelId: w.channel.id, senderId: w.bob.id, body: "poll 2").0)
        XCTAssertNil(controller.messageFocus)
        XCTAssertEqual(controller.focusLeftByPost, w.channel.id)
    }

    /// REVIEW-v0.1.84 #3: only the times setting changes (on another device: user.updated → GET /users/me). Someone
    /// else's times with unread posts and no mention turns unread / quiet; the badge number stays, and the workspace's
    /// saved unread dot (AppController.activeBadgeChanged, run by onBadge) must follow all the same.
    func testTheTimesSettingAloneRefreshesTheWorkspaceUnreadDot() async throws {
        let server = FakeServer()
        let alice = server.addUser("alice")
        let bob = server.addUser("bob")
        let times = server.createChannel("times-alice", ownerId: alice.id)
        server.join(times.id, bob.id)
        for body in ["one", "two", "three"] { try server.post(channelId: times.id, senderId: alice.id, body: body) }
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: bob.id), connect: server.connector(for: bob.id), wsUrl: URL(string: "ws://fake")!,
                                store: store, getAccessToken: { "t" }, options: options)
        engine.isActive = { false }
        await engine.start()
        await settle(engine)
        store.channels[times.id]?.channel.timesOwnerId = alice.id  // the fake's bootstrap leaves the owner out
        XCTAssertEqual(store.channels[times.id]?.unreadCount, 3)
        XCTAssertEqual(store.channels[times.id]?.mentionCount, 0)
        var dots: [Bool] = []
        engine.onBadge = { [store] _ in dots.append(store.channels.values.contains { $0.hasUnread(me: store.me) }) }
        XCTAssertFalse(store.channels.values.contains { $0.hasUnread(me: store.me) })

        func answer(_ timesDefault: String?, after seconds: TimeInterval) throws {
            let held = try XCTUnwrap(store.me)
            var fresh = UserMe(id: held.id, username: held.username, displayName: held.displayName, role: held.role, deactivatedAt: nil,
                               createdAt: held.createdAt, updatedAt: ISO8601DateFormatter().string(from: Date().addingTimeInterval(seconds)),
                               email: nil, mustChangePassword: false)
            fresh.timesNotificationDefault = timesDefault
            server.meAnswers[bob.id] = fresh
        }
        try answer("all", after: 60)
        await engine.refreshMe()
        XCTAssertEqual(store.me?.timesDefault, "all")
        XCTAssertEqual(dots, [true])
        // Another field changed, the times setting not: nothing to recompute.
        try answer("all", after: 120)
        await engine.refreshMe()
        XCTAssertEqual(dots, [true])
        try answer("mentions", after: 180)
        await engine.refreshMe()
        XCTAssertEqual(dots, [true, false])
        engine.stop()
    }
}
