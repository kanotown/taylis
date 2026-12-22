import Foundation

// docs/PUSH_RELAY.md §4: a server without the app's APNs key pushes through the open relay. The app has the relay make a
// handle for that one server and registers it there instead of its APNs token, which such a server never gets.

/// GET /server's `push_relay`: the relay this server uses and the key it signs with.
struct PushRelayInfo: Codable, Equatable {
    let url: String
    let serverKey: String
}

/// The handle made for one signed-in account (its server's key), as kept on this device.
struct PushRelayHandle: Codable, Equatable {
    let handle: String
    let tag: String
    /// This app's own random name for the workspace: the push brings it back.
    let ref: String
    let serverKey: String
    let token: String
    let environment: String
    let lang: String
    let madeAt: Date

    /// Made anew every week (the relay's last 90 days) and whenever what it was made of changed.
    static let renewAfter: TimeInterval = 7 * 24 * 3600

    func serves(serverKey: String, token: String, environment: String, lang: String, now: Date) -> Bool {
        self.serverKey == serverKey && self.token == token && self.environment == environment && self.lang == lang
            && madeAt <= now && now.timeIntervalSince(madeAt) < Self.renewAfter
    }
}

/// The relay's two calls for the app.
protocol PushRelayCalls: Sendable {
    func makeHandle(serverKey: String, token: String, environment: String, ref: String, lang: String) async -> (handle: String, tag: String)?
    /// Whether nothing is left to do: ended, or a handle the relay does not take back (never a reason to ask forever).
    func revoke(handle: String) async -> Bool
}

struct PushRelayClient: PushRelayCalls {
    let base: URL
    var session: URLSession = .shared

    func makeHandle(serverKey: String, token: String, environment: String, ref: String, lang: String) async -> (handle: String, tag: String)? {
        struct Answer: Decodable { let handle: String; let tag: String }
        guard let (data, status) = await post("handles", [
            "server_key": serverKey, "provider": "apns", "token": token, "environment": environment, "ref": ref, "lang": lang,
        ]), status == 200, let answer = try? JSONDecoder().decode(Answer.self, from: data), !answer.handle.isEmpty, !answer.tag.isEmpty else { return nil }
        return (answer.handle, answer.tag)
    }

    func revoke(handle: String) async -> Bool {
        guard let (_, status) = await post("revoke", ["handle": handle]) else { return false }
        return status == 200 || (400..<500).contains(status) && status != 408 && status != 429
    }

    private func post(_ path: String, _ body: [String: String]) async -> (Data, Int)? {
        var request = URLRequest(url: base.appendingPathComponent("api/v1/push-relay/public/\(path)"))
        request.httpMethod = "POST"
        request.timeoutInterval = 20
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.httpBody = try? JSONEncoder().encode(body)
        guard let (data, response) = try? await session.data(for: request), let http = response as? HTTPURLResponse else { return nil }
        return (data, http.statusCode)
    }
}

/// The handles of this device's accounts, and the ones to end at the relay once it can be reached.
@MainActor
final class PushRelay {
    /// What to register with a server (PUSH_NOTIFICATIONS.md §3).
    enum Registration: Equatable {
        /// It pushes itself: the APNs token.
        case token
        case handle(PushRelayHandle)
        /// It names a relay this app was not built with: it gets nothing (§4.2, R10).
        case nothing
        /// The relay could not be asked: again at the next session start.
        case later
    }

    static let handlesKey = "pushRelay.handles"
    static let endingKey = "pushRelay.ending"

    /// Info.plist `TaylisPushRelayURL`: https only; empty or anything else = this build uses no relay.
    nonisolated static func relayURL(_ value: Any?) -> URL? { AppleRevocation.relayURL(value) }
    nonisolated static var bundleURL: URL? { relayURL(Bundle.main.object(forInfoDictionaryKey: "TaylisPushRelayURL")) }

    private let base: URL?
    private let calls: PushRelayCalls?
    private let defaults: UserDefaults
    private let now: () -> Date
    private var handles: [String: PushRelayHandle]
    private var ending: [String]
    private var flushing = false

    init(defaults: UserDefaults, base: URL? = PushRelay.bundleURL, calls: PushRelayCalls? = nil, now: @escaping () -> Date = Date.init) {
        self.base = base
        self.calls = calls ?? base.map { PushRelayClient(base: $0) }
        self.defaults = defaults
        self.now = now
        handles = defaults.data(forKey: Self.handlesKey).flatMap { try? JSONDecoder().decode([String: PushRelayHandle].self, from: $0) } ?? [:]
        ending = defaults.stringArray(forKey: Self.endingKey) ?? []
    }

    func ref(account: String) -> String? { handles[account]?.ref }

    func registration(account: String, info: PushRelayInfo?, token: String, environment: String, lang: String) async -> Registration {
        guard let info else { return .token }
        guard let base, let calls, Workspaces.sameServer(info.url, base.absoluteString) else { return .nothing }
        let known = handles[account]
        if let known, known.serves(serverKey: info.serverKey, token: token, environment: environment, lang: lang, now: now()) { return .handle(known) }
        let ref = known?.ref ?? Self.newRef()
        let madeAt = now()
        guard let made = await calls.makeHandle(serverKey: info.serverKey, token: token, environment: environment, ref: ref, lang: lang) else { return .later }
        let handle = PushRelayHandle(handle: made.handle, tag: made.tag, ref: ref, serverKey: info.serverKey, token: token,
                                     environment: environment, lang: lang, madeAt: madeAt)
        handles[account] = handle
        saveHandles()
        return .handle(handle)
    }

    /// The account left this device (§4.5): its server may go on sending, so the relay is told, now or when it can be reached.
    func end(account: String) {
        guard let handle = handles.removeValue(forKey: account) else { return }
        saveHandles()
        end(handle)
    }

    /// A handle nobody holds any more (the account left while it was being made).
    func end(_ handle: PushRelayHandle) {
        if handles.contains(where: { $0.value.handle == handle.handle }) {
            handles = handles.filter { $0.value.handle != handle.handle }
            saveHandles()
        }
        if !ending.contains(handle.handle) { ending.append(handle.handle) }
        defaults.set(ending, forKey: Self.endingKey)
        Task { await flush() }
    }

    /// Ends what is still to be ended (after a sign-out, and at every session start).
    func flush() async {
        guard !flushing, let calls else { return }
        flushing = true
        defer { flushing = false }
        while let handle = ending.first {
            guard await calls.revoke(handle: handle) else { return }
            ending.removeAll { $0 == handle }
            defaults.set(ending, forKey: Self.endingKey)
        }
    }

    private func saveHandles() {
        defaults.set(try? JSONEncoder().encode(handles), forKey: Self.handlesKey)
    }

    /// 128 random bits, base64url: a push with a name this app did not make is no workspace's.
    static func newRef() -> String {
        var generator = SystemRandomNumberGenerator()
        let bytes = (0..<16).map { _ in UInt8.random(in: .min ... .max, using: &generator) }
        return Data(bytes).base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }
}
