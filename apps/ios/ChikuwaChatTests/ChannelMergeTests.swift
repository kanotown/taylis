import SwiftUI
import XCTest
@testable import ChikuwaChat

/// M245 (docs/MEMBERSHIP.md §7): merged channels on the phone — `merged_into_id` and `system_event.channel_ids` in the
/// models, the store and the cache, the notice in place of a merged channel's input, and the two merge lines (the
/// desktop's tests/channelMerge.test.tsx).
@MainActor
final class ChannelMergeTests: XCTestCase {
    private let language = UILanguage.shared
    private var languageBefore: AppLanguage?

    override func setUp() {
        super.setUp()
        languageBefore = language.choice
        language.set(.ja)
    }

    override func tearDown() {
        language.set(languageBefore)
        super.tearDown()
    }

    private func channel(_ id: String, name: String? = nil, type: String = "public", archived: Bool = false, mergedInto: String? = nil,
                         mine: Bool = false) -> ChannelOut {
        var out = ChannelOut(id: id, type: type, name: name ?? id, topic: nil, purpose: nil, archived: archived, createdBy: nil, lastSeq: 0,
                             lastMessageAt: nil, createdAt: "2026-12-13T00:00:00Z", updatedAt: "2026-12-13T00:00:00Z",
                             membership: mine ? MembershipOut(role: "member", joinedAt: "2026-12-13T00:00:00Z") : nil, dmUserIds: nil,
                             memberCount: 3)
        out.mergedIntoId = mergedInto
        return out
    }

    private func state(_ out: ChannelOut, member: Bool) -> ChannelState {
        let store = Store()
        return store.upsertChannel(out, isMember: member)
    }

    // MARK: the models, the store and the cache

    private static let channelJson = #""id":"old","type":"public","name":"old","topic":null,"purpose":null,"archived":true,"created_by":null,"last_seq":4,"created_at":"x","updated_at":"x","dm_user_ids":null"#

    func testDecodesMergedIntoIdAndAServerBeforeM245AsNotMerged() throws {
        func decode(_ extra: String) throws -> ChannelOut {
            try JSON.snakeDecoder.decode(ChannelOut.self, from: Data("{\(Self.channelJson)\(extra)}".utf8))
        }
        XCTAssertNil(try decode("").mergedIntoId)
        XCTAssertNil(try decode(#","merged_into_id":null"#).mergedIntoId)
        XCTAssertEqual(try decode(#","merged_into_id":"lab""#).mergedIntoId, "lab")
    }

    func testTheCacheKeepsItAndAChannelCachedBeforeStillDecodes() throws {
        let merged = channel("old", archived: true, mergedInto: "lab")
        let cached = try JSON.plainDecoder.decode(ChannelOut.self, from: JSON.plainEncoder.encode(merged))
        XCTAssertEqual(cached.mergedIntoId, "lab")
        var object = try XCTUnwrap(JSONSerialization.jsonObject(with: JSON.plainEncoder.encode(merged)) as? [String: Any])
        object["mergedIntoId"] = nil  // a row written before M245
        let before = try JSON.plainDecoder.decode(ChannelOut.self, from: JSONSerialization.data(withJSONObject: object))
        XCTAssertNil(before.mergedIntoId)
        // The store's snapshot (the local cache) keeps it as well.
        let store = Store()
        store.upsertChannel(merged, isMember: true)
        XCTAssertEqual(Store.fromSnapshot(store.snapshot()).channel("old")?.channel.mergedIntoId, "lab")
    }

    /// Every ChannelOut says it (channel events included): merged and archived, then unarchived (cleared).
    func testTheStoreFollowsTheServersAnswers() {
        let store = Store()
        store.upsertChannel(channel("old", mine: true), isMember: true)
        XCTAssertNil(store.channel("old")?.channel.mergedIntoId)
        store.upsertChannel(channel("old", archived: true, mergedInto: "lab"))
        XCTAssertEqual(store.channel("old")?.channel.mergedIntoId, "lab")
        XCTAssertEqual(store.channel("old")?.isMember, true)  // kept as before
        store.upsertChannel(channel("old"))
        XCTAssertNil(store.channel("old")?.channel.mergedIntoId)
    }

    func testDecodesChannelIdsLeniently() throws {
        func event(_ json: String) throws -> SystemEvent? {
            let message = """
            {"id":"m1","channel_id":"lab","sender_id":"a","seq":4,"updated_seq":4,"client_msg_id":null,"body":"本文",
             "created_at":"2026-12-13T10:00:00Z","edited_at":null,"deleted":false,"type":"system","system_event":\(json)}
            """
            return try JSON.snakeDecoder.decode(MessageOut.self, from: Data(message.utf8)).systemEvent
        }
        XCTAssertEqual(try event(#"{"kind":"channels_merged","actor_id":"a","user_ids":["b"],"channel_ids":["x","y"]}"#),
                       SystemEvent(kind: "channels_merged", actorId: "a", userIds: ["b"], channelIds: ["x", "y"]))
        // The old kinds: null or absent.
        XCTAssertNil(try event(#"{"kind":"member_joined","actor_id":"a","user_ids":["a"],"channel_ids":null}"#)?.channelIds)
        XCTAssertNil(try event(#"{"kind":"member_joined","actor_id":"a","user_ids":["a"]}"#)?.channelIds)
        // Something else there does not lose the event.
        let odd = try event(#"{"kind":"channel_merged_into","actor_id":"a","user_ids":[],"channel_ids":"lab"}"#)
        XCTAssertEqual(odd?.kind, "channel_merged_into")
        XCTAssertNil(odd?.channelIds)
    }

    func testThePersistedMessageKeepsChannelIds() throws {
        var message = MessageOut(id: "m1", channelId: "old", senderId: "a", seq: 1, updatedSeq: 1, clientMsgId: nil, body: "body",
                                 createdAt: "2026-12-13T10:00:00Z", editedAt: nil, deleted: false)
        message.type = "system"
        message.systemEvent = SystemEvent(kind: "channel_merged_into", actorId: "a", channelIds: ["lab"])
        let restored = try JSON.plainDecoder.decode(MessageState.self, from: JSON.plainEncoder.encode(MessageState(message)))
        XCTAssertEqual(restored.systemEvent?.channelIds, ["lab"])
    }

    // MARK: the notice in place of the input (the desktop's MergedNotice)

    func testNoNoticeUnlessArchivedAndMerged() {
        let lab = state(channel("lab", mine: true), member: true)
        XCTAssertNil(ChannelMerge.notice(channel("old"), target: lab, isGuest: false))
        XCTAssertNil(ChannelMerge.notice(channel("old", archived: true), target: lab, isGuest: false))
        // Not archived (unarchived on a server that kept the id): the input as usual.
        XCTAssertNil(ChannelMerge.notice(channel("old", mergedInto: "lab"), target: lab, isGuest: false))
    }

    func testAKnownTargetIsNamedWithTheWayThereWhenIMayOpenIt() {
        let merged = channel("old", archived: true, mergedInto: "lab")
        let open = ChannelMerge.Notice(text: "このチャンネルは #lab に統合されました（過去のメッセージは読めます）", openId: "lab",
                                       openLabel: "#lab を開く")
        let named = ChannelMerge.Notice(text: "このチャンネルは #lab に統合されました（過去のメッセージは読めます）", openId: nil, openLabel: nil)
        // A member: always (a guest too).
        XCTAssertEqual(ChannelMerge.notice(merged, target: state(channel("lab", mine: true), member: true), isGuest: false), open)
        XCTAssertEqual(ChannelMerge.notice(merged, target: state(channel("lab", type: "private", mine: true), member: true), isGuest: true), open)
        // Not a member: a public channel, not for a guest (no preview for them).
        XCTAssertEqual(ChannelMerge.notice(merged, target: state(channel("lab"), member: false), isGuest: false), open)
        XCTAssertEqual(ChannelMerge.notice(merged, target: state(channel("lab"), member: false), isGuest: true), named)
        XCTAssertEqual(ChannelMerge.notice(merged, target: state(channel("lab", type: "private"), member: false), isGuest: false), named)
        // Archived since: named, no button.
        XCTAssertEqual(ChannelMerge.notice(merged, target: state(channel("lab", archived: true, mine: true), member: true), isGuest: false), named)
    }

    func testAnUnknownTargetOnlySaysItWentElsewhere() {
        let merged = channel("old", archived: true, mergedInto: "lab")
        let unknown = ChannelMerge.Notice(text: "このチャンネルは別のチャンネルに統合されました（過去のメッセージは読めます）", openId: nil, openLabel: nil)
        XCTAssertEqual(ChannelMerge.notice(merged, target: nil, isGuest: false), unknown)
        XCTAssertEqual(ChannelMerge.notice(merged, target: state(channel("other", mine: true), member: true), isGuest: false), unknown)
        var nameless = channel("lab", mine: true)
        nameless = ChannelOut(id: nameless.id, type: nameless.type, name: nil, topic: nil, purpose: nil, archived: false, createdBy: nil,
                              lastSeq: 0, lastMessageAt: nil, createdAt: "", updatedAt: "", membership: nameless.membership, dmUserIds: nil)
        XCTAssertEqual(ChannelMerge.notice(merged, target: state(nameless, member: true), isGuest: false), unknown)
        // Looked up in the store: there or not.
        let store = Store()
        XCTAssertEqual(ChannelMerge.notice(merged, store: store, isGuest: false), unknown)
        store.upsertChannel(channel("lab", mine: true), isMember: true)
        XCTAssertEqual(ChannelMerge.notice(merged, store: store, isGuest: false)?.openId, "lab")
    }

    /// Snapshot-style (rendered off screen): the text and, when I may open the channel, the button under it.
    func testTheNoticeRendersWithItsButtonOnlyWhenThereIsOne() throws {
        func height(_ notice: ChannelMerge.Notice) throws -> CGFloat {
            let renderer = ImageRenderer(content: MergedChannelNotice(notice: notice).padding().frame(width: 390))
            renderer.scale = 2
            return try XCTUnwrap(renderer.uiImage).size.height
        }
        let merged = channel("old", archived: true, mergedInto: "lab")
        let withButton = try height(XCTUnwrap(ChannelMerge.notice(merged, target: state(channel("lab", mine: true), member: true), isGuest: false)))
        let without = try height(XCTUnwrap(ChannelMerge.notice(merged, target: nil, isGuest: false)))
        XCTAssertGreaterThan(withButton, without + 20)
    }

    func testTheNoticeInEnglish() {
        language.set(.en)
        let merged = channel("old", archived: true, mergedInto: "lab")
        XCTAssertEqual(ChannelMerge.notice(merged, target: state(channel("lab", mine: true), member: true), isGuest: false),
                       ChannelMerge.Notice(text: "This channel was merged into #lab (its messages can still be read)", openId: "lab",
                                           openLabel: "Open #lab"))
        XCTAssertEqual(ChannelMerge.notice(merged, target: nil, isGuest: false)?.text,
                       "This channel was merged into another channel (its messages can still be read)")
    }

    // MARK: the lines (the desktop's systemMessageText)

    private let names = ["a": "Alice", "b": "Bob", "c": "Carol"]
    private let channelNames = ["x": "design", "y": "papers", "lab": "lab"]

    private func text(_ event: SystemEvent, body: String = "サーバの本文") -> String {
        SystemMessage.text(body: body, event: event, nameOf: { self.names[$0] }, channelOf: { self.channelNames[$0] })
    }

    func testTheMergeLinesInTodaysNames() {
        XCTAssertEqual(text(SystemEvent(kind: "channels_merged", actorId: "a", userIds: ["b", "c"], channelIds: ["x", "y"])),
                       "Alice が #design、#papers を統合しました（Bob、Carol が加わりました）")
        // Nobody new joined: no parenthesis.
        XCTAssertEqual(text(SystemEvent(kind: "channels_merged", actorId: "a", userIds: [], channelIds: ["x"])), "Alice が #design を統合しました")
        XCTAssertEqual(text(SystemEvent(kind: "channel_merged_into", actorId: "a", channelIds: ["lab"])), "Alice がこのチャンネルを #lab に統合しました")
    }

    func testTheMergeLinesFallBackToTheBody() {
        // A channel this device does not know (a private one I am not in), a person it does not know, no channels.
        XCTAssertEqual(text(SystemEvent(kind: "channels_merged", actorId: "a", userIds: ["b"], channelIds: ["x", "zz"])), "サーバの本文")
        XCTAssertEqual(text(SystemEvent(kind: "channels_merged", actorId: "a", userIds: ["zz"], channelIds: ["x"])), "サーバの本文")
        XCTAssertEqual(text(SystemEvent(kind: "channels_merged", actorId: "zz", userIds: [], channelIds: ["x"])), "サーバの本文")
        XCTAssertEqual(text(SystemEvent(kind: "channels_merged", actorId: "a", userIds: [], channelIds: nil)), "サーバの本文")
        XCTAssertEqual(text(SystemEvent(kind: "channel_merged_into", actorId: "a", channelIds: ["zz"])), "サーバの本文")
        XCTAssertEqual(text(SystemEvent(kind: "channel_merged_into", actorId: "a", channelIds: [])), "サーバの本文")
        // Without channel names at all (the default): the body.
        XCTAssertEqual(SystemMessage.text(body: "本文", event: SystemEvent(kind: "channel_merged_into", actorId: "a", channelIds: ["lab"]),
                                          nameOf: { self.names[$0] }), "本文")
    }

    func testTheRowReadsTheStoresChannelNames() {
        let store = Store()
        store.upsertUser(UserPublic(id: "a", username: "alice", displayName: "Alice", role: "admin", deactivatedAt: nil, createdAt: "", updatedAt: ""))
        var message = MessageOut(id: "m1", channelId: "old", senderId: "a", seq: 1, updatedSeq: 1, clientMsgId: nil,
                                 body: "Alice がこのチャンネルを #lab に統合しました", createdAt: "2026-12-13T10:00:00Z", editedAt: nil, deleted: false)
        message.type = "system"
        message.systemEvent = SystemEvent(kind: "channel_merged_into", actorId: "a", channelIds: ["lab"])
        let row = MessageState(message)
        func shown() -> String { SystemMessage.text(row, users: store.users) { store.channel($0)?.channel.name } }
        XCTAssertEqual(shown(), "Alice がこのチャンネルを #lab に統合しました")  // not known yet: the body
        store.upsertChannel(channel("lab", name: "lab-2026", mine: true), isMember: true)
        XCTAssertEqual(shown(), "Alice がこのチャンネルを #lab-2026 に統合しました")  // renamed since
    }

    func testTheLinesInEnglish() {
        language.set(.en)
        XCTAssertEqual(text(SystemEvent(kind: "channels_merged", actorId: "a", userIds: ["b"], channelIds: ["x"])),
                       "Alice merged #design into this channel (Bob joined)")
        XCTAssertEqual(text(SystemEvent(kind: "channel_merged_into", actorId: "a", channelIds: ["lab"])), "Alice merged this channel into #lab")
    }
}
