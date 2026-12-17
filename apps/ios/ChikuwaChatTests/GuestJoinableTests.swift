import SwiftUI
import UIKit
import XCTest
@testable import ChikuwaChat

/// M244 (docs/SECURITY.md §3.1): channels open to guests — the model, who may switch it, the browser's rules for a guest
/// and everyone else, and the switch's PATCH (the desktop's tests/guestJoinable.test.tsx).
@MainActor
final class GuestJoinableTests: XCTestCase {
    override func tearDown() {
        StubProtocol.handler = nil
        super.tearDown()
    }

    private func channel(_ id: String, type: String = "public", archived: Bool = false, times: String? = nil, open: Bool? = nil,
                         mine: Bool = false) -> ChannelOut {
        var out = ChannelOut(id: id, type: type, name: id, topic: nil, purpose: nil, archived: archived, createdBy: nil, lastSeq: 0,
                             lastMessageAt: nil, createdAt: "2026-12-01T00:00:00Z", updatedAt: "2026-12-01T00:00:00Z",
                             membership: mine ? MembershipOut(role: "member", joinedAt: "2026-12-01T00:00:00Z") : nil, dmUserIds: nil,
                             memberCount: 3)
        out.timesOwnerId = times
        out.guestJoinable = open
        return out
    }

    private func me(role: String, capabilities: String?) throws -> UserMe {
        let json = """
        {"id":"u1","username":"kano","display_name":"加納","role":"\(role)","deactivated_at":null,"created_at":"2026-12-01T00:00:00Z",
         "updated_at":"2026-12-01T00:00:00Z","email":null,"must_change_password":false\(capabilities.map { #","capabilities":\#($0)"# } ?? "")}
        """
        return try JSON.snakeDecoder.decode(UserMe.self, from: Data(json.utf8))
    }

    // MARK: the model

    private static let channelJson = #""id":"c","type":"public","name":"lobby","topic":null,"purpose":null,"archived":false,"created_by":null,"last_seq":0,"created_at":"x","updated_at":"x","dm_user_ids":null"#

    func testDecodesGuestJoinableAndAServerBeforeM244AsNotOpen() throws {
        func decode(_ extra: String) throws -> ChannelOut {
            try JSON.snakeDecoder.decode(ChannelOut.self, from: Data("{\(Self.channelJson)\(extra)}".utf8))
        }
        let older = try decode("")
        XCTAssertNil(older.guestJoinable)
        XCTAssertFalse(older.isGuestJoinable)
        XCTAssertTrue(try decode(#","guest_joinable":true"#).isGuestJoinable)
        XCTAssertFalse(try decode(#","guest_joinable":false"#).isGuestJoinable)
    }

    func testTheCacheKeepsItAndAChannelCachedBeforeStillDecodes() throws {
        let open = channel("c", open: true)
        let cached = try JSON.plainDecoder.decode(ChannelOut.self, from: JSON.plainEncoder.encode(open))
        XCTAssertTrue(cached.isGuestJoinable)
        // A row written before M244 has no such key.
        var object = try XCTUnwrap(JSONSerialization.jsonObject(with: JSON.plainEncoder.encode(channel("c"))) as? [String: Any])
        object["guestJoinable"] = nil
        let before = try JSON.plainDecoder.decode(ChannelOut.self, from: JSONSerialization.data(withJSONObject: object))
        XCTAssertFalse(before.isGuestJoinable)
    }

    /// Every ChannelOut of the server says it (channel.updated included), so the store takes the newest, like a name.
    func testTheStoreFollowsTheServersAnswers() {
        let store = Store()
        store.upsertChannel(channel("c", open: true, mine: true), isMember: true)
        XCTAssertEqual(store.channel("c")?.channel.isGuestJoinable, true)
        // An event's channel: no membership, closed again (made private, say).
        store.upsertChannel(channel("c", open: false))
        XCTAssertEqual(store.channel("c")?.channel.isGuestJoinable, false)
        XCTAssertNotNil(store.channel("c")?.channel.membership)  // kept as before
        XCTAssertEqual(store.channel("c")?.isMember, true)
    }

    // MARK: who may switch it

    func testAdministratorsAndManagersSwitchAPublicChannelThatIsNotATimesNorArchived() {
        let manage = { (capability: String) in capability == "channels.manage" }
        let none = { (_: String) in false }
        XCTAssertTrue(GuestJoinable.canSwitch(channel("c"), can: manage))
        XCTAssertFalse(GuestJoinable.canSwitch(channel("c"), can: none))
        XCTAssertFalse(GuestJoinable.canSwitch(channel("c", type: "private"), can: manage))
        XCTAssertTrue(GuestJoinable.canSwitch(channel("c", times: "u2"), can: manage))  // M249: a times too
        XCTAssertFalse(GuestJoinable.canSwitch(channel("c", archived: true), can: manage))
        XCTAssertFalse(GuestJoinable.canSwitch(channel("c", type: "dm"), can: manage))
        XCTAssertFalse(GuestJoinable.canSwitch(channel("c", type: "group_dm"), can: manage))
    }

    /// `me.capabilities` (M142, docs/ROLES.md §2.1) decide; a server before M142 sends none: an administrator may do
    /// everything there, anyone else nothing.
    func testCapabilitiesComeFromMe() throws {
        let manager = try me(role: "manager", capabilities: #"["channels.manage","users.view"]"#)
        XCTAssertTrue(manager.can("channels.manage"))
        XCTAssertFalse(manager.can("channels.make_public"))
        XCTAssertFalse(try me(role: "member", capabilities: "[]").can("channels.manage"))
        XCTAssertFalse(try me(role: "guest", capabilities: "[]").can("channels.manage"))
        XCTAssertTrue(try me(role: "admin", capabilities: nil).can("channels.manage"))
        XCTAssertFalse(try me(role: "manager", capabilities: nil).can("channels.manage"))

        let controller = AppController()
        XCTAssertFalse(controller.can("channels.manage"))  // no one signed in
        controller.store.setMe(manager)
        XCTAssertTrue(controller.can("channels.manage"))
    }

    // MARK: the browser

    func testAGuestOpensOnlyTheChannelsTheyAreIn() {
        let lobby = channel("lobby", open: true)
        XCTAssertFalse(GuestJoinable.opensRow(lobby, mine: false, guest: true))  // no preview: 「参加」 joins
        XCTAssertTrue(GuestJoinable.opensRow(lobby, mine: true, guest: true))
        // Everyone else reads a public channel before joining (M27), not an archived one nor a private one.
        XCTAssertTrue(GuestJoinable.opensRow(lobby, mine: false, guest: false))
        XCTAssertFalse(GuestJoinable.opensRow(channel("old", archived: true), mine: false, guest: false))
        XCTAssertFalse(GuestJoinable.opensRow(channel("p", type: "private"), mine: false, guest: false))
        XCTAssertTrue(GuestJoinable.opensRow(channel("p", type: "private"), mine: true, guest: false))
    }

    func testTheBadgeIsForEveryoneButGuests() {
        XCTAssertTrue(GuestJoinable.showsBadge(channel("lobby", open: true), guest: false))
        XCTAssertFalse(GuestJoinable.showsBadge(channel("lobby", open: true), guest: true))
        XCTAssertFalse(GuestJoinable.showsBadge(channel("closed", open: false), guest: false))
        XCTAssertFalse(GuestJoinable.showsBadge(channel("older"), guest: false))
    }

    func testAGuestWithNothingToJoinIsToldWhereChannelsComeFrom() {
        let mine = channel("project", mine: true)
        let lobby = channel("lobby", open: true)
        let isMine = { (c: ChannelOut) in c.membership != nil }
        func empty(_ listed: [ChannelOut], _ rows: [ChannelOut], query: String = "", guest: Bool) -> GuestJoinable.Empty? {
            GuestJoinable.empty(listed: listed, rows: rows, query: query, guest: guest, mine: isMine)
        }
        XCTAssertEqual(empty([mine], [mine], guest: true), .nothingForGuests)
        XCTAssertEqual(empty([], [], guest: true), .nothingForGuests)
        XCTAssertNil(empty([mine, lobby], [mine, lobby], guest: true))
        // Filtering: as for everyone.
        XCTAssertEqual(empty([mine, lobby], [], query: "zzz", guest: true), .notFound)
        XCTAssertNil(empty([mine, lobby], [lobby], query: "lob", guest: true))
        // Everyone else: only when no row is left.
        XCTAssertNil(empty([mine], [mine], guest: false))
        XCTAssertEqual(empty([], [], guest: false), .noChannels)
        XCTAssertEqual(empty([mine], [], query: "zzz", guest: false), .notFound)
        XCTAssertFalse(GuestJoinable.Empty.nothingForGuests.text.isEmpty)
    }

    /// Lays a screen out in a window; writes a PNG when SNAPSHOT_DIR is set (as BrowserSnapshotTests).
    private func render<V: View>(_ view: V, name: String, height: CGFloat = 700) throws {
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let size = CGSize(width: 390, height: height)
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(origin: .zero, size: size))
        window.frame = CGRect(origin: .zero, size: size)
        let host = UIHostingController(rootView: view)
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.frame = window.bounds
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.6))
        let image = UIGraphicsImageRenderer(bounds: window.bounds).image { context in
            if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) { window.layer.render(in: context.cgContext) }
        }
        window.isHidden = true
        XCTAssertGreaterThan(image.size.width, 0)
        if let dir = ProcessInfo.processInfo.environment["SNAPSHOT_DIR"], let data = image.pngData() {
            try data.write(to: URL(fileURLWithPath: dir).appendingPathComponent(name))
        }
    }

    /// The guest's browser, a member's (the badge) and the channel's info (the switch, the line) lay out without a server.
    func testTheBrowserAndTheChannelInfoRender() throws {
        let controller = AppController()
        let store = controller.store
        func signIn(_ user: UserMe) {
            controller.me = user
            store.setMe(user)
        }
        signIn(try me(role: "guest", capabilities: "[]"))
        XCTAssertTrue(controller.isGuest)
        let project = channel("project", mine: true)
        store.upsertChannel(project, isMember: true)
        let lobby = channel("lobby", open: true)
        try render(ChannelBrowserView(controller: controller, onOpen: { _ in }, initial: [project, lobby]), name: "M244-guest-browser.png", height: 400)
        try render(ChannelBrowserView(controller: controller, onOpen: { _ in }, initial: [project]), name: "M244-guest-empty.png", height: 400)

        signIn(try me(role: "member", capabilities: "[]"))
        try render(ChannelBrowserView(controller: controller, onOpen: { _ in }, initial: [project, lobby, channel("closed")]),
                   name: "M244-member-browser.png", height: 400)
        store.upsertChannel(channel("project", open: true, mine: true), isMember: true)
        try render(NavigationStack { ChannelInfoView(controller: controller, channelId: "project") }, name: "M244-member-info.png", height: 1400)

        signIn(try me(role: "admin", capabilities: #"["channels.manage"]"#))
        try render(NavigationStack { ChannelInfoView(controller: controller, channelId: "project") }, name: "M244-admin-info.png", height: 1400)
    }

    // MARK: the switch

    private func client(_ reply: @escaping (URLRequest, String) -> (Int, String)) -> ApiClient {
        StubProtocol.handler = { request in
            let body = request.httpBodyStream.map { stream -> String in
                stream.open()
                defer { stream.close() }
                var data = Data()
                var buffer = [UInt8](repeating: 0, count: 4096)
                while stream.hasBytesAvailable {
                    let read = stream.read(&buffer, maxLength: buffer.count)
                    if read <= 0 { break }
                    data.append(buffer, count: read)
                }
                return String(decoding: data, as: UTF8.self)
            } ?? request.httpBody.map { String(decoding: $0, as: UTF8.self) } ?? ""
            let (status, answer) = reply(request, body)
            return (status, Data(answer.utf8))
        }
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubProtocol.self]
        let client = ApiClient(baseUrl: URL(string: "http://server")!, session: URLSession(configuration: configuration))
        client.accessToken = "t"
        return client
    }

    func testTheSwitchSendsThePatchAndKeepsTheAnswer() async {
        let controller = AppController()
        controller.store.upsertChannel(channel("c", mine: true), isMember: true)
        var asked: [String] = []
        controller.api = client { request, body in
            asked.append("\(request.httpMethod ?? "") \(request.url!.path) \(body)")
            return (200, "{\(Self.channelJson),\"guest_joinable\":true,\"member_count\":3}")
        }
        let done = await controller.setGuestJoinable("c", on: true)
        XCTAssertTrue(done)
        XCTAssertEqual(asked, [#"PATCH /api/v1/channels/c {"guest_joinable":true}"#])
        XCTAssertEqual(controller.store.channel("c")?.channel.isGuestJoinable, true)
        XCTAssertEqual(controller.store.channel("c")?.isMember, true)
        XCTAssertNil(controller.error)
    }

    func testARefusalSaysWhyAndChangesNothing() async {
        let controller = AppController()
        // A channel made private on another device meanwhile (M249: a times may be opened).
        controller.store.upsertChannel(channel("c", mine: true), isMember: true)
        controller.api = client { _, _ in
            (409, #"{"error":{"code":"guest_joinable_invalid","message":"Only a public channel can be open to guests"}}"#)
        }
        let done = await controller.setGuestJoinable("c", on: true)
        XCTAssertFalse(done)
        XCTAssertEqual(controller.store.channel("c")?.channel.isGuestJoinable, false)
        // The generated text (ErrorMessages) in the app's language, not the server's English.
        XCTAssertEqual(controller.error?.contains(ErrorMessages.byCode["guest_joinable_invalid"]!), true)
    }
}
