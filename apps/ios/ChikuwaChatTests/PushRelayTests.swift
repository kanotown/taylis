import UserNotifications
import XCTest
@testable import ChikuwaChat

/// docs/PUSH_RELAY.md §4: a server that pushes through the open relay gets a handle, never the APNs token; signing out ends
/// the handle at the relay; the push names only the workspace.
@MainActor
final class PushRelayTests: XCTestCase {
    final class Calls: PushRelayCalls, @unchecked Sendable {
        var made: [(serverKey: String, token: String, ref: String, lang: String)] = []
        var revoked: [String] = []
        var online = true

        func makeHandle(serverKey: String, token: String, environment: String, ref: String, lang: String) async -> (handle: String, tag: String)? {
            guard online else { return nil }
            made.append((serverKey, token, ref, lang))
            return ("trh1.h\(made.count)", "tag")
        }

        func revoke(handle: String) async -> Bool {
            if online { revoked.append(handle) }
            return online
        }
    }

    private let base = URL(string: "https://push.example.com")!
    private let info = PushRelayInfo(url: "https://push.example.com", serverKey: "key")
    private var clock = Date(timeIntervalSince1970: 1_000_000)

    private func relay(_ calls: Calls, _ defaults: UserDefaults) -> PushRelay {
        PushRelay(defaults: defaults, base: base, calls: calls, now: { [unowned self] in clock })
    }

    private func freshDefaults() -> UserDefaults { UserDefaults(suiteName: "PushRelayTests.\(UUID().uuidString)")! }

    func testWhatAServerGets() async throws {
        let calls = Calls()
        let relay = relay(calls, freshDefaults())
        func ask(_ info: PushRelayInfo?) async -> PushRelay.Registration {
            await relay.registration(account: "a", info: info, token: "aa", environment: "production", lang: "ja")
        }
        var given = await ask(nil)
        XCTAssertEqual(given, .token)
        // A server that names another relay would collect tokens: nothing for it, nothing asked.
        given = await ask(PushRelayInfo(url: "https://evil.example.com", serverKey: "key"))
        XCTAssertEqual(given, .nothing)
        XCTAssertTrue(calls.made.isEmpty)
        calls.online = false
        given = await ask(info)
        XCTAssertEqual(given, .later)
        // A build without a relay.
        let none = PushRelay(defaults: freshDefaults(), base: nil)
        given = await none.registration(account: "a", info: info, token: "aa", environment: "production", lang: "ja")
        XCTAssertEqual(given, .nothing)
    }

    func testAHandleIsKeptForAWeekAndMadeAnewWhenSomethingChanged() async throws {
        let calls = Calls()
        let defaults = freshDefaults()
        func ask(token: String = "aa", key: String = "key", lang: String = "ja") async throws -> PushRelayHandle {
            // A new object each time: what is kept survives a restart.
            let registration = await relay(calls, defaults).registration(account: "a", info: PushRelayInfo(url: info.url + "/", serverKey: key),
                                                                          token: token, environment: "production", lang: lang)
            guard case .handle(let handle) = registration else { XCTFail("\(registration)"); throw CancellationError() }
            return handle
        }
        let first = try await ask()
        clock += 6 * 24 * 3600
        let same = try await ask()
        XCTAssertEqual(first, same)
        clock += 2 * 24 * 3600
        _ = try await ask()
        XCTAssertEqual(calls.made.count, 2)
        _ = try await ask(token: "bb")
        _ = try await ask(token: "bb", key: "key2")
        let last = try await ask(token: "bb", key: "key2", lang: "en")
        XCTAssertEqual(calls.made.count, 5)
        XCTAssertEqual(Set(calls.made.map(\.ref)), [first.ref], "the workspace keeps its name")
        XCTAssertEqual(last.lang, "en")
        XCTAssertNotNil(first.ref.range(of: "^[A-Za-z0-9_-]{22}$", options: .regularExpression))
        XCTAssertNotEqual(PushRelay.newRef(), PushRelay.newRef())
    }

    func testASignOutReachesTheRelayEvenLater() async throws {
        let calls = Calls()
        let defaults = freshDefaults()
        let first = relay(calls, defaults)
        _ = await first.registration(account: "a", info: info, token: "aa", environment: "production", lang: "ja")
        calls.online = false
        first.end(account: "a")
        XCTAssertNil(first.ref(account: "a"))
        await first.flush()
        XCTAssertEqual(calls.revoked, [])
        calls.online = true
        let restarted = relay(calls, defaults)
        await restarted.flush()
        XCTAssertEqual(calls.revoked, ["trh1.h1"])
        await restarted.flush()
        XCTAssertEqual(calls.revoked.count, 1)
        restarted.end(account: "a") // nothing left
        await restarted.flush()
        XCTAssertEqual(calls.revoked.count, 1)
    }

    func testTheRelayClient() async throws {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubProtocol.self]
        let client = PushRelayClient(base: base, session: URLSession(configuration: configuration))
        var status = 200
        var paths: [String] = []
        StubProtocol.handler = { request in
            paths.append(request.url!.absoluteString)
            return (status, Data(#"{"handle":"trh1.x","tag":"t","expires_at":"2027-01-01T00:00:00Z"}"#.utf8))
        }
        let made = await client.makeHandle(serverKey: "k", token: "aa", environment: "sandbox", ref: "r", lang: "ja")
        XCTAssertEqual(made?.handle, "trh1.x")
        XCTAssertEqual(paths, ["https://push.example.com/api/v1/push-relay/public/handles"])
        for (answer, done) in [(200, true), (404, true), (422, true), (429, false), (503, false), (-1, false)] {
            status = answer
            let result = await client.revoke(handle: "trh1.x")
            XCTAssertEqual(result, done, "\(answer)")
        }
        status = 503
        let refused = await client.makeHandle(serverKey: "k", token: "aa", environment: "sandbox", ref: "r", lang: "ja")
        XCTAssertNil(refused)
    }

    func testTheServersAnswer() throws {
        func decode(_ relay: String) throws -> ServerInfoOut {
            try JSON.snakeDecoder.decode(ServerInfoOut.self, from: Data(#"{"product":"chikuwachat","workspace_id":"w","name":"Lab"\#(relay)}"#.utf8))
        }
        XCTAssertNil(try decode("").pushRelay)
        XCTAssertNil(try decode(#","push_relay":null"#).pushRelay)
        XCTAssertEqual(try decode(#","push_relay":{"url":"https://push.example.com","server_key":"key"}"#).pushRelay, info)
        XCTAssertEqual(PushRelay.bundleURL?.scheme, "https")
        XCTAssertNil(PushRelay.relayURL("http://push.example.com"))
    }

    func testThePushFindsItsWorkspaceOrNone() {
        let list = [Workspace(serverUrl: "https://a", username: "u", pushRef: "ra"), Workspace(serverUrl: "https://b", username: "u", pushRef: "rb")]
        let push = PushPayload(userInfo: ["kind": "relay", "relay_kind": "message", "ref": "rb", "aps": ["badge": 4]])
        func route(_ payload: PushPayload) -> String? { Workspaces.route(payload, list: list, active: "https://a", hasChannel: { _, _ in true })?.serverUrl }
        XCTAssertEqual(route(push), "https://b")
        XCTAssertNil(route(PushPayload(userInfo: ["kind": "relay", "ref": "other"])))
        XCTAssertNil(route(PushPayload(userInfo: ["kind": "relay"])))
        // On screen already: a message is seen there, a test notification still shows.
        XCTAssertTrue(Workspaces.shouldPresent(push, target: list[1], active: "https://a", openChannelId: nil))
        XCTAssertFalse(Workspaces.shouldPresent(push, target: list[1], active: "https://b", openChannelId: nil))
        let other = PushPayload(userInfo: ["kind": "relay", "relay_kind": "other", "ref": "rb"])
        XCTAssertTrue(Workspaces.shouldPresent(other, target: list[1], active: "https://b", openChannelId: nil))
        // The name survives saving; a list from an older build has none.
        let data = try? JSONEncoder().encode(list)
        XCTAssertEqual(data.flatMap { try? JSONDecoder().decode([Workspace].self, from: $0) }, list)
    }

    func testTheNotificationSaysWhichWorkspace() async {
        let content = UNMutableNotificationContent()
        content.title = "Taylis"
        content.body = "新しいメッセージがあります"
        content.userInfo = ["kind": "relay", "ref": "rb"]
        let saved = [CommunicationNotification.SavedWorkspace(serverUrl: "https://b", workspaceId: nil, name: "化学研究室", pushRef: "rb")]
        let named = await CommunicationNotification.update(content, workspaces: saved) { _ in nil }
        XCTAssertEqual(named.title, "化学研究室")
        XCTAssertEqual(named.body, content.body)
        let unknown = await CommunicationNotification.update(content, workspaces: []) { _ in nil }
        XCTAssertEqual(unknown.title, "Taylis")
    }
}
