import AuthenticationServices
import SwiftUI
import UIKit
import XCTest
@testable import ChikuwaChat

/// Apple's sheet answering at once: the requests it got, and a canned credential (or error).
@MainActor
final class FakeAppleAuthorizer: AppleAuthorizer {
    var requests: [(nonce: String?, scopes: [ASAuthorization.Scope])] = []
    var answer: () throws -> AppleCredential

    init(answer: @escaping () throws -> AppleCredential) { self.answer = answer }

    func authorize(nonce: String?, scopes: [ASAuthorization.Scope]) async throws -> AppleCredential {
        requests.append((nonce, scopes))
        return try answer()
    }
}

/// The relay, answering what the test says; the codes it got.
final class FakeAppleRevoker: AppleRevoker {
    var outcome: AppleRevocation.Outcome
    var codes: [String] = []
    init(_ outcome: AppleRevocation.Outcome) { self.outcome = outcome }
    func revoke(authorizationCode: String) async -> AppleRevocation.Outcome {
        codes.append(authorizationCode)
        return outcome
    }
}

struct FakeCredentialChecker: AppleCredentialChecker {
    var states: [String: ASAuthorizationAppleIDProvider.CredentialState]
    func state(forUserID user: String) async -> ASAuthorizationAppleIDProvider.CredentialState? { states[user] }
}

/// What the stub server got.
final class Requests {
    var seen: [(method: String, path: String, query: String?, body: [String: Any]?)] = []
    func record(_ request: URLRequest) -> [String: Any]? {
        let data = request.httpBodyStream.map { stream -> Data in
            stream.open(); defer { stream.close() }
            var data = Data(); var buffer = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable { let n = stream.read(&buffer, maxLength: buffer.count); if n <= 0 { break }; data.append(buffer, count: n) }
            return data
        } ?? request.httpBody ?? Data()
        let body = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        seen.append((request.httpMethod ?? "GET", request.url?.path ?? "", request.url?.query, body))
        return body
    }
    func paths() -> [String] { seen.map { "\($0.method) \($0.path)" } }
    func body(_ path: String) -> [String: Any]? { seen.last { $0.path == path }?.body }
}

private func json(_ text: String) -> Data { Data(text.utf8) }
private func error(_ code: String) -> Data { json(#"{"error":{"code":""# + code + #"","message":"x","details":{}}}"#) }

/// M216 (docs/SIGN_IN.md §5.3, §5.5〜§5.7, §6, §8, §9): Sign in with Apple, the claims, re-authentication, the last
/// sign-in method, and the deletion's revocation.
@MainActor
final class SignInAppleTests: XCTestCase {
    private let server = "https://chat.example.ac.jp"

    override func tearDown() {
        URLProtocol.unregisterClass(StubProtocol.self)
        StubProtocol.handler = nil
        super.tearDown()
    }

    private func stubbedClient(_ base: String = "https://chat.example.ac.jp") -> ApiClient {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubProtocol.self]
        return ApiClient(baseUrl: URL(string: base)!, session: URLSession(configuration: configuration))
    }

    nonisolated private func nonceAnswer(iss: String = "https://chat.example.ac.jp") -> Data {
        json(#"{"request_id":"req-1","nonce":"n0nce-1","iss":""# + iss + #"","expires_in":600}"#)
    }

    // MARK: the nonce bound to the server (§5.3)

    func testTheRequestNonceIsTheHexSha256OfPrefixIssuerAndNonce() {
        // The server's nonce_for_apple: hashlib.sha256(b"taylis-apple-v1|https://chat.example.ac.jp|n0nce-1").hexdigest()
        XCTAssertEqual(AppleSignIn.requestNonce(issuer: "https://chat.example.ac.jp", nonce: "n0nce-1"),
                       "5cd79205dc4d7b08227021734fe81733c9d785bbdad43d49475dda538ac2ff6b")
        XCTAssertEqual(AppleSignIn.requestNonce(issuer: "http://127.0.0.1:8000", nonce: "abc"),
                       "8680dc58d27f197d165e50416f9df2e367793273ec15e721caf574a33a2cf104")
        // Another server's URL gives another nonce (a token got for one never verifies on the other).
        XCTAssertNotEqual(AppleSignIn.requestNonce(issuer: "https://evil.example", nonce: "n0nce-1"),
                          AppleSignIn.requestNonce(issuer: "https://chat.example.ac.jp", nonce: "n0nce-1"))
    }

    func testScopeAndPurposeOfEachUse() {
        XCTAssertEqual(AppleSignIn.Use.login.scopes, [])
        XCTAssertEqual(AppleSignIn.Use.login.purpose, .login)
        XCTAssertEqual(AppleSignIn.Use.claim.scopes, [.fullName, .email])
        XCTAssertEqual(AppleSignIn.Use.claim.purpose, .claim)
        XCTAssertEqual(AppleSignIn.Use.reauth.scopes, [])
        XCTAssertEqual(AppleSignIn.Use.reauth.purpose, .claim)
    }

    func testTheFullNameIsFormattedAndCut() {
        XCTAssertNil(AppleSignIn.fullName(nil))
        XCTAssertNil(AppleSignIn.fullName(PersonNameComponents()))
        var name = PersonNameComponents()
        name.givenName = "Taro"
        name.familyName = "Yamada"
        XCTAssertNotNil(AppleSignIn.fullName(name)?.range(of: "Taro"))
        name.givenName = String(repeating: "a", count: 120)
        XCTAssertEqual(AppleSignIn.fullName(name)?.count, 80)
    }

    func testTheFlowSendsAppleTheBoundNonceAndTheTokenBackToTheSameServer() async throws {
        let requests = Requests()
        StubProtocol.handler = { [self] request in
            let body = requests.record(request)
            switch request.url?.path {
            case "/api/v1/auth/sso/apple/nonce":
                XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"))
                XCTAssertEqual(body?["platform"] as? String, "ios")
                return (200, nonceAnswer())
            case "/api/v1/auth/sso/apple/verify":
                return (200, json(#"{"ticket":"claim-1"}"#))
            default:
                return (404, Data())
            }
        }
        var name = PersonNameComponents()
        name.givenName = "太郎"
        name.familyName = "山田"
        let apple = FakeAppleAuthorizer { AppleCredential(user: "001.apple", identityToken: "id.token.x", authorizationCode: "code", fullName: name) }
        let outcome = await AppleSignIn.run(api: stubbedClient(), server: URL(string: server)!, use: .claim, authorizer: apple)
        guard case .ticket(let ticket, let verifier, let user) = outcome else { return XCTFail("\(outcome)") }
        XCTAssertEqual(ticket, "claim-1")
        XCTAssertEqual(user, "001.apple")
        XCTAssertEqual(requests.body("/api/v1/auth/sso/apple/nonce")?["challenge"] as? String, Sso.challenge(for: verifier))
        XCTAssertEqual(requests.body("/api/v1/auth/sso/apple/nonce")?["purpose"] as? String, "claim")
        XCTAssertEqual(apple.requests.first?.nonce, AppleSignIn.requestNonce(issuer: server, nonce: "n0nce-1"))
        XCTAssertEqual(apple.requests.first?.scopes, [.fullName, .email])
        let verify = try XCTUnwrap(requests.body("/api/v1/auth/sso/apple/verify"))
        XCTAssertEqual(verify["request_id"] as? String, "req-1")
        XCTAssertEqual(verify["identity_token"] as? String, "id.token.x")
        XCTAssertNotNil((verify["full_name"] as? String)?.range(of: "太郎"))
        XCTAssertNil(verify["verifier"]) // the verifier stays here until the ticket is used
    }

    func testANonceFromAnotherServerIsRefusedBeforeApple() async {
        for iss in ["https://evil.example", "http://chat.example.ac.jp", "https://chat.example.ac.jp/other"] {
            let requests = Requests()
            StubProtocol.handler = { [self] request in
                _ = requests.record(request)
                return request.url?.path == "/api/v1/auth/sso/apple/nonce" ? (200, nonceAnswer(iss: iss)) : (200, json(#"{"ticket":"t"}"#))
            }
            let apple = FakeAppleAuthorizer { AppleCredential(user: "u", identityToken: "t") }
            let outcome = await AppleSignIn.run(api: stubbedClient(), server: URL(string: server)!, use: .login, authorizer: apple)
            XCTAssertEqual(outcome, .failed(Sso.otherServerText), iss)
            XCTAssertTrue(apple.requests.isEmpty, iss)
            XCTAssertEqual(requests.paths(), ["POST /api/v1/auth/sso/apple/nonce"], iss)
        }
        // The same server spelled differently is it (normalized), and the hash uses `iss` as the server sent it.
        StubProtocol.handler = { [self] request in
            request.url?.path == "/api/v1/auth/sso/apple/nonce" ? (200, nonceAnswer(iss: "https://Chat.Example.ac.jp")) : (200, json(#"{"ticket":"t"}"#))
        }
        let apple = FakeAppleAuthorizer { AppleCredential(user: "u", identityToken: "t") }
        guard case .ticket = await AppleSignIn.run(api: stubbedClient(), server: URL(string: server + "/")!, use: .login, authorizer: apple) else {
            return XCTFail("refused its own server")
        }
        XCTAssertEqual(apple.requests.first?.nonce, AppleSignIn.requestNonce(issuer: "https://Chat.Example.ac.jp", nonce: "n0nce-1"))
        XCTAssertEqual(apple.requests.first?.scopes, [])
    }

    func testClosedSheetNoTokenAndRefusalsEndTheFlow() async {
        let requests = Requests()
        StubProtocol.handler = { [self] request in
            _ = requests.record(request)
            if request.url?.path == "/api/v1/auth/sso/apple/nonce" { return (200, nonceAnswer()) }
            return (401, error("identity_not_linked"))
        }
        let closed = FakeAppleAuthorizer { throw AppleAuthorizationError.cancelled }
        let cancelled = await AppleSignIn.run(api: stubbedClient(), server: URL(string: server)!, use: .login, authorizer: closed)
        XCTAssertEqual(cancelled, .cancelled)
        let broken = FakeAppleAuthorizer { throw AppleAuthorizationError.failed }
        let failed = await AppleSignIn.run(api: stubbedClient(), server: URL(string: server)!, use: .login, authorizer: broken)
        XCTAssertEqual(failed, .failed(AppleSignIn.failedText))
        let tokenless = FakeAppleAuthorizer { AppleCredential(user: "u") }
        let noToken = await AppleSignIn.run(api: stubbedClient(), server: URL(string: server)!, use: .login, authorizer: tokenless)
        XCTAssertEqual(noToken, .failed(AppleSignIn.failedText))
        XCTAssertFalse(requests.paths().contains("POST /api/v1/auth/sso/apple/verify"))
        let unlinked = FakeAppleAuthorizer { AppleCredential(user: "u", identityToken: "t") }
        let refused = await AppleSignIn.run(api: stubbedClient(), server: URL(string: server)!, use: .login, authorizer: unlinked)
        XCTAssertEqual(refused, .failed(ErrorMessages.byCode["identity_not_linked"]!))
        // Apple off on this server.
        StubProtocol.handler = { _ in (404, error("apple_sign_in_disabled")) }
        let off = await AppleSignIn.run(api: stubbedClient(), server: URL(string: server)!, use: .login, authorizer: unlinked)
        XCTAssertEqual(off, .failed("このサーバでは Apple でのサインインを使えません"))
    }

    /// The login: the ticket from Apple's verify is exchanged at the same server, with the verifier of the nonce request.
    func testControllerSignsInWithAppleAtTheServerTheFormNames() async throws {
        URLProtocol.registerClass(StubProtocol.self)
        let requests = Requests()
        StubProtocol.handler = { [self] request in
            _ = requests.record(request)
            switch request.url?.path {
            case "/api/v1/auth/sso/apple/nonce": return (200, nonceAnswer())
            case "/api/v1/auth/sso/apple/verify": return (200, json(#"{"ticket":"login-1"}"#))
            case "/api/v1/auth/sso/exchange": return (401, error("invalid_ticket"))
            default: return (404, json(#"{"detail":"Not Found"}"#))
            }
        }
        let controller = AppController(defaults: UserDefaults(suiteName: "apple-login-\(UUID().uuidString)")!)
        let apple = FakeAppleAuthorizer { AppleCredential(user: "001.apple", identityToken: "id.token") }
        controller.appleAuthorizer = apple
        let outcome = await controller.signInWithApple(server: "Chat.Example.ac.jp/")
        XCTAssertEqual(outcome, .failed(ErrorMessages.byCode["invalid_ticket"]!))
        XCTAssertEqual(requests.paths().filter { $0.contains("/auth/") },
                       ["POST /api/v1/auth/sso/apple/nonce", "POST /api/v1/auth/sso/apple/verify", "POST /api/v1/auth/sso/exchange"])
        let exchange = try XCTUnwrap(requests.body("/api/v1/auth/sso/exchange"))
        XCTAssertEqual(exchange["ticket"] as? String, "login-1")
        XCTAssertEqual(requests.body("/api/v1/auth/sso/apple/nonce")?["challenge"] as? String,
                       (exchange["verifier"] as? String).map(Sso.challenge(for:)))
        XCTAssertEqual((exchange["device"] as? [String: Any])?["platform"] as? String, "ios")
        XCTAssertEqual(requests.body("/api/v1/auth/sso/apple/nonce")?["purpose"] as? String, "login")
        XCTAssertEqual(apple.requests.first?.scopes, [])

        // A closed sheet says nothing.
        controller.appleAuthorizer = FakeAppleAuthorizer { throw AppleAuthorizationError.cancelled }
        let closed = await controller.signInWithApple(server: server)
        XCTAssertNil(closed)
    }

    // MARK: Google: apple_shown and the claim (§5.2, §8)

    func testGoogleStartCarriesPurposeAndAppleShown() throws {
        let base = URL(string: "https://chat.example.ac.jp/")!
        XCTAssertEqual(Sso.startURL(server: base, challenge: "abc")?.absoluteString,
                       "https://chat.example.ac.jp/api/v1/auth/sso/google/start?platform=ios&challenge=abc")
        XCTAssertEqual(Sso.startURL(server: base, challenge: "abc", appleShown: true)?.absoluteString,
                       "https://chat.example.ac.jp/api/v1/auth/sso/google/start?platform=ios&challenge=abc&apple_shown=1")
        XCTAssertEqual(Sso.startURL(server: base, challenge: "abc", purpose: .claim, appleShown: true)?.absoluteString,
                       "https://chat.example.ac.jp/api/v1/auth/sso/google/start?platform=ios&challenge=abc&purpose=claim&apple_shown=1")
    }

    /// Without `apple_shown=1` the server refuses a personal Google account from the iOS app (app_update_required): the
    /// login form sends it whenever it shows Apple.
    func testTheLoginFormsGoogleSaysAppleIsShown() async throws {
        URLProtocol.registerClass(StubProtocol.self)
        StubProtocol.handler = { _ in (404, json(#"{"detail":"Not Found"}"#)) }
        let controller = AppController(defaults: UserDefaults(suiteName: "apple-shown-\(UUID().uuidString)")!)
        let sheet = FakeWebAuthenticator { _ in throw WebAuthenticationError.cancelled }
        _ = await controller.signInWithGoogle(server: server, appleShown: true, authenticator: sheet)
        _ = await controller.signInWithGoogle(server: server, authenticator: sheet)
        let urls = sheet.opened.map(\.url)
        XCTAssertEqual(urls.count, 2)
        XCTAssertEqual(URLComponents(url: urls[0], resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "apple_shown" }?.value, "1")
        XCTAssertNil(URLComponents(url: urls[1], resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "apple_shown" })
        // An old server's app_update_required reads as such.
        XCTAssertEqual(Sso.errorText("app_update_required"), "このアカウントでログインするには、アプリを最新の版に更新してください")
    }

    func testClaimsCarryTheirProviderAndTheAppleUser() async throws {
        URLProtocol.registerClass(StubProtocol.self)
        StubProtocol.handler = { [self] request in
            switch request.url?.path {
            case "/api/v1/auth/sso/apple/nonce": return (200, nonceAnswer())
            case "/api/v1/auth/sso/apple/verify": return (200, json(#"{"ticket":"claim-a"}"#))
            default: return (404, Data())
            }
        }
        let controller = AppController(defaults: UserDefaults(suiteName: "claims-\(UUID().uuidString)")!)
        controller.appleAuthorizer = FakeAppleAuthorizer { AppleCredential(user: "001.apple", identityToken: "t") }
        guard case .claim(let apple) = await controller.claim(.apple, server: URL(string: server)!, appleShown: true) else { return XCTFail() }
        XCTAssertEqual(apple.provider, .apple)
        XCTAssertEqual(apple.ticket, "claim-a")
        XCTAssertEqual(apple.appleUser, "001.apple")
        XCTAssertEqual(apple.json, .object(["ticket": .string("claim-a"), "verifier": .string(apple.verifier)]))

        let google = FakeWebAuthenticator { _ in URL(string: "chikuwachat://sso?ticket=claim-g&iss=https%3A%2F%2Fchat.example.ac.jp")! }
        controller.webAuthenticator = google
        guard case .claim(let claim) = await controller.claim(.google, server: URL(string: server)!, appleShown: true) else { return XCTFail() }
        XCTAssertEqual(claim.provider, .google)
        XCTAssertEqual(claim.ticket, "claim-g")
        XCTAssertNil(claim.appleUser)
        let opened = try XCTUnwrap(google.opened.first?.url)
        let items = URLComponents(url: opened, resolvingAgainstBaseURL: false)?.queryItems ?? []
        XCTAssertEqual(items.first { $0.name == "purpose" }?.value, "claim")
        XCTAssertEqual(items.first { $0.name == "apple_shown" }?.value, "1")
        XCTAssertEqual(items.first { $0.name == "challenge" }?.value, Sso.challenge(for: claim.verifier))
    }

    // MARK: the login screen's methods (§9.1)

    func testMethodsDecideTheAppleAndGoogleButtons() throws {
        func decode(_ text: String) throws -> AuthMethodsOut { try JSON.snakeDecoder.decode(AuthMethodsOut.self, from: json(text)) }
        // M214 server, personal accounts: Apple and 「Google でログイン」 with the G.
        let personal = try decode(#"{"password":true,"google":{"enabled":true,"domains":["example.ac.jp"],"label":null,"personal":"invite"},"apple":{"enabled":true}}"#)
        XCTAssertEqual(personal.loginMethods.apple, true)
        XCTAssertEqual(personal.loginMethods.google, GoogleButtonText(title: "Google でログイン", subtitle: "組織のアカウント、または連携した Google アカウント", organization: false))
        let noDomain = try decode(#"{"google":{"enabled":true,"domains":[],"personal":"invite"},"apple":{"enabled":true}}"#)
        XCTAssertEqual(noDomain.loginMethods.google, GoogleButtonText(title: "Google でログイン", subtitle: nil, organization: false))
        // The organisation's only (as before M214): the building, no Apple.
        let org = try decode(#"{"google":{"enabled":true,"domains":["example.ac.jp"],"label":null,"personal":"off"},"apple":{"enabled":false}}"#)
        XCTAssertFalse(org.loginMethods.apple)
        XCTAssertEqual(org.loginMethods.google?.organization, true)
        // A server before M214: no `personal`, no `apple`.
        let old = try decode(#"{"password":true,"google":{"enabled":true,"domains":["example.ac.jp"],"label":"例示大学"}}"#)
        XCTAssertFalse(old.appleEnabled)
        XCTAssertFalse(old.personalGoogle)
        XCTAssertEqual(old.loginMethods.google?.title, "例示大学 のアカウントでログイン")
        // Apple alone (SSO_APPLE=on).
        let appleOnly = try decode(#"{"google":{"enabled":false,"domains":[]},"apple":{"enabled":true}}"#)
        XCTAssertEqual(appleOnly.loginMethods, LoginMethods(google: nil, apple: true))
        XCTAssertFalse(appleOnly.loginMethods.isEmpty)
    }

    // MARK: invites (§5.6, §9.2)

    func testInvitePreviewKindsAndMethods() throws {
        let join = try JSON.snakeDecoder.decode(InvitePreviewOut.self, from: json("""
        {"invited_by":"加納","role":"member","channels":["general"],"expires_at":"2026-12-10T00:00:00Z","password_min_length":8,
         "kind":"join","account":null,"methods":{"password":true,"google":true,"apple":true}}
        """))
        XCTAssertFalse(join.isRecovery)
        XCTAssertEqual(join.methods, InviteMethodsOut(password: true, google: true, apple: true))
        let recover = try JSON.snakeDecoder.decode(InvitePreviewOut.self, from: json("""
        {"invited_by":"加納","role":"member","channels":[],"expires_at":"2026-12-10T00:00:00Z","password_min_length":10,
         "kind":"recover","account":{"username":"taro","display_name":"山田 太郎"},"methods":{"password":true,"google":true,"apple":false}}
        """))
        XCTAssertTrue(recover.isRecovery)
        XCTAssertEqual(recover.account, InviteAccountOut(username: "taro", displayName: "山田 太郎"))
        // A server before M214: a join link with the password only.
        let old = try JSON.snakeDecoder.decode(InvitePreviewOut.self, from: json(#"{"invited_by":"a","role":"member","channels":[],"expires_at":"","password_min_length":8}"#))
        XCTAssertFalse(old.isRecovery)
        XCTAssertNil(old.methods)
    }

    func testInviteGoogleButtonWords() {
        XCTAssertEqual(GoogleButtonText.invite(nil), GoogleButtonText(title: "Google で続ける", subtitle: nil, organization: false))
        let personal = AuthMethodsOut(google: .init(enabled: true, domains: ["example.ac.jp"], personal: "invite"), apple: .init(enabled: true))
        XCTAssertEqual(GoogleButtonText.invite(personal).title, "Google で続ける")
        XCTAssertFalse(GoogleButtonText.invite(personal).organization)
        let org = AuthMethodsOut(google: .init(enabled: true, domains: ["example.ac.jp"], label: "例示大学", personal: "off"))
        XCTAssertEqual(GoogleButtonText.invite(org), GoogleButtonText(title: "例示大学 のアカウントで参加", subtitle: "組織の Google Workspace アカウント", organization: true))
    }

    func testAcceptAndRecoverSendExactlyOneMethod() async throws {
        let requests = Requests()
        let tokens = json("""
        {"access_token":"a","refresh_token":"r","token_type":"bearer","expires_in":900,"session_id":"s",
         "device":{"id":"d","platform":"ios","device_name":null,"app_version":null,"enabled":true,"disabled_reason":null,"last_seen_at":null,"created_at":"","updated_at":""},
         "user":{"id":"u","username":"taro","display_name":"山田 太郎","role":"member","deactivated_at":null,"created_at":"","updated_at":"","email":null,"must_change_password":false,"has_password":false}}
        """)
        StubProtocol.handler = { request in
            _ = requests.record(request)
            XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"))
            return (request.url?.path.hasSuffix("/accept") == true ? 201 : 200, tokens)
        }
        let client = stubbedClient()
        let device = DeviceInfo(platform: "ios", deviceName: "iPhone", appVersion: "1")
        let claim = ExternalClaim(provider: .apple, ticket: "tk", verifier: String(repeating: "v", count: 43), appleUser: "001")
        _ = try await client.acceptInvite(token: "invite-token-123456789", username: "taro", displayName: "山田 太郎", password: nil, sso: claim, device: device)
        var body = try XCTUnwrap(requests.body("/api/v1/invites/invite-token-123456789/accept"))
        XCTAssertNil(body["password"])
        XCTAssertEqual(body["sso"] as? [String: String], ["ticket": "tk", "verifier": claim.verifier])
        XCTAssertEqual((body["device"] as? [String: Any])?["platform"] as? String, "ios")
        XCTAssertEqual(body["username"] as? String, "taro")
        _ = try await client.acceptInvite(token: "invite-token-123456789", username: "taro", displayName: "山田 太郎", password: "secret-pw", device: device)
        body = try XCTUnwrap(requests.body("/api/v1/invites/invite-token-123456789/accept"))
        XCTAssertEqual(body["password"] as? String, "secret-pw")
        XCTAssertNil(body["sso"])

        _ = try await client.recoverInvite(token: "recover-token-12345678", password: nil, sso: claim, device: device)
        body = try XCTUnwrap(requests.body("/api/v1/invites/recover-token-12345678/recover"))
        XCTAssertEqual(Set(body.keys), ["sso", "device"])
        let recovered = try await client.recoverInvite(token: "recover-token-12345678", password: "new-password", sso: nil, device: device)
        body = try XCTUnwrap(requests.body("/api/v1/invites/recover-token-12345678/recover"))
        XCTAssertEqual(Set(body.keys), ["password", "device"])
        XCTAssertEqual(recovered.user.username, "taro")
        XCTAssertEqual(client.refreshToken, "r")
    }

    func testTicketInfoReadsWhoseAccountTheClaimProves() async throws {
        let requests = Requests()
        StubProtocol.handler = { request in
            _ = requests.record(request)
            return (200, json(#"{"provider":"apple","kind":"personal","email":"x7y@privaterelay.appleid.com","is_private_email":true,"name":"山田 太郎"}"#))
        }
        let claim = ExternalClaim(provider: .apple, ticket: "tk", verifier: "v")
        let info = try await stubbedClient().ticketInfo(claim)
        XCTAssertEqual(requests.body("/api/v1/auth/sso/ticket-info") as? [String: String], ["ticket": "tk", "verifier": "v"])
        XCTAssertEqual(SignInRules.account(provider: info.provider, email: info.email, isPrivateEmail: info.isPrivateEmail), "Apple（非公開のアドレス）")
        XCTAssertEqual(SignInRules.account(provider: "google", email: "taro@gmail.com", isPrivateEmail: false), "Google（taro@gmail.com）")
        XCTAssertEqual(SignInRules.account(provider: "google", email: nil, isPrivateEmail: false), "Google")
        XCTAssertEqual(info.name, "山田 太郎")
    }

    // MARK: re-authentication and the last sign-in method (§5.7)

    func testReauthBodiesAndReauthRequiredDetails() async throws {
        let requests = Requests()
        StubProtocol.handler = { request in
            _ = requests.record(request)
            switch request.url?.path {
            case "/api/v1/auth/reauth": return (200, json(#"{"reauth_until":"2026-12-03T05:10:00Z"}"#))
            case "/api/v1/users/me/identities":
                return (403, json(#"{"error":{"code":"reauth_required","message":"x","details":{"methods":["password","apple"]}}}"#))
            default: return (409, error("last_sign_in_method"))
            }
        }
        let client = stubbedClient()
        client.accessToken = "access"
        _ = try await client.reauth(password: "pw", totpCode: "123456")
        XCTAssertEqual(requests.body("/api/v1/auth/reauth") as? [String: String], ["password": "pw", "totp_code": "123456"])
        _ = try await client.reauth(password: "pw", totpCode: nil)
        XCTAssertEqual(requests.body("/api/v1/auth/reauth") as? [String: String], ["password": "pw"])
        let claim = ExternalClaim(provider: .google, ticket: "tk", verifier: "v")
        _ = try await client.reauth(claim: claim)
        XCTAssertEqual(requests.body("/api/v1/auth/reauth")?["sso"] as? [String: String], ["ticket": "tk", "verifier": "v"])
        do {
            _ = try await client.linkIdentity(claim)
            XCTFail("expected reauth_required")
        } catch let required as ReauthRequired {
            XCTAssertEqual(required.methods, ["password", "apple"])
            XCTAssertEqual(ErrorMessages.text(for: required), ErrorMessages.byCode["reauth_required"])
        }
        do {
            try await client.unlinkIdentity(id: "id-1")
            XCTFail("expected last_sign_in_method")
        } catch {
            XCTAssertEqual(ErrorMessages.text(for: error), "これを外すとログインできなくなります。ほかのログイン方法を追加してから外してください")
        }
        XCTAssertTrue(requests.paths().contains("DELETE /api/v1/users/me/identities/id-1"))
        XCTAssertNotNil(client.accessToken, "a Bearer endpoint's refusal keeps the session")
    }

    private func identity(_ id: String, _ provider: String, _ kind: String = "personal", usable: Bool = true, subject: String? = nil) -> IdentityOut {
        IdentityOut(id: id, provider: provider, kind: kind, email: "\(id)@example.com", isPrivateEmail: false, subject: subject, createdAt: "", usable: usable)
    }

    func testTheLastSignInMethodCannotGo() {
        let appleOnly = SignInMethodsOut(password: .init(set: false, totp: false), identities: [identity("a", "apple")])
        XCTAssertFalse(SignInRules.canRemove(appleOnly.identities[0], in: appleOnly))
        XCTAssertFalse(SignInRules.canRemovePassword(appleOnly))
        let withPassword = SignInMethodsOut(password: .init(set: true, totp: true), identities: [identity("a", "apple")])
        XCTAssertTrue(SignInRules.canRemove(withPassword.identities[0], in: withPassword))
        XCTAssertTrue(SignInRules.canRemovePassword(withPassword))
        // An unusable account (a domain no longer allowed) does not count.
        let lapsed = SignInMethodsOut(password: .init(set: false, totp: false),
                                      identities: [identity("g", "google", "organization", usable: false), identity("a", "apple")])
        XCTAssertFalse(SignInRules.canRemove(lapsed.identities[1], in: lapsed))
        XCTAssertTrue(SignInRules.canRemove(lapsed.identities[0], in: lapsed))
        let passwordOnly = SignInMethodsOut(password: .init(set: true, totp: false), identities: [])
        XCTAssertFalse(SignInRules.canRemovePassword(passwordOnly))
    }

    func testOrganizationOnlyReauthMethodsWindowAndLinks() {
        let org = SignInMethodsOut(password: .init(set: false, totp: false), identities: [identity("g", "google", "organization")])
        XCTAssertTrue(SignInRules.organizationOnly(org))
        XCTAssertEqual(SignInRules.reauthMethods(org), ["google"])
        let mixed = SignInMethodsOut(password: .init(set: true, totp: false),
                                     identities: [identity("g", "google", "organization"), identity("a", "apple", usable: false)])
        XCTAssertFalse(SignInRules.organizationOnly(mixed))
        XCTAssertEqual(SignInRules.reauthMethods(mixed), ["password", "google"])
        let now = Date(timeIntervalSince1970: 1_764_738_000) // 2025-12-03T05:00:00Z
        XCTAssertFalse(SignInRules.withinWindow(org, now: now))
        var open = org
        open.reauthUntil = "2025-12-03T05:10:00Z"
        XCTAssertTrue(SignInRules.withinWindow(open, now: now))
        XCTAssertFalse(SignInRules.withinWindow(open, now: now.addingTimeInterval(601)))
        XCTAssertEqual(SignInRules.title(identity("g", "google", "organization")), "Google（組織）")
        XCTAssertEqual(SignInRules.title(identity("p", "google")), "Google（個人）")
        var hidden = identity("a", "apple")
        hidden.isPrivateEmail = true
        XCTAssertEqual(SignInRules.address(hidden), "非公開のアドレス")
        let personal = AuthMethodsOut(google: .init(enabled: true, domains: [], personal: "invite"), apple: .init(enabled: true))
        XCTAssertTrue(SignInRules.canLinkGoogle(personal))
        XCTAssertTrue(SignInRules.canLinkApple(personal))
        let orgOnly = AuthMethodsOut(google: .init(enabled: true, domains: ["example.ac.jp"], personal: "off"))
        XCTAssertTrue(SignInRules.canLinkGoogle(orgOnly))
        XCTAssertFalse(SignInRules.canLinkApple(orgOnly))
        XCTAssertFalse(SignInRules.canLinkGoogle(nil))
    }

    func testSignInMethodsDecode() throws {
        let methods = try JSON.snakeDecoder.decode(SignInMethodsOut.self, from: json("""
        {"password":{"set":true,"totp":false},"identities":[
          {"id":"i1","provider":"google","kind":"organization","email":"taro@example.ac.jp","created_at":"2026-12-01T00:00:00Z","last_login_at":"2026-12-02T00:00:00Z","usable":true},
          {"id":"i2","provider":"apple","kind":"personal","email":"x7y@privaterelay.appleid.com","is_private_email":true,"subject":"001234.ab","created_at":"2026-12-01T00:00:00Z","last_login_at":null,"usable":true}],
         "reauth_until":null}
        """))
        XCTAssertEqual(methods.identities.map(\.provider), ["google", "apple"])
        XCTAssertEqual(methods.identities[1].subject, "001234.ab")
        XCTAssertNil(methods.reauthUntil)
    }

    // MARK: the deletion's revocation (§6.2, §6.4, §9.4)

    private struct Deletion {
        let controller: AppController
        let requests: Requests
        let apple: FakeAppleAuthorizer
        let revoker: FakeAppleRevoker
    }

    /// `methodsStatus`: what GET /users/me/sign-in-methods answers when not the list (503, -1: no answer at all).
    private func deletion(identities: String?, credential: @escaping () throws -> AppleCredential, relay: AppleRevocation.Outcome,
                          deleteStatus: Int = 204, methodsStatus: Int = 200) -> Deletion {
        let requests = Requests()
        StubProtocol.handler = { request in
            _ = requests.record(request)
            switch request.url?.path {
            case "/api/v1/users/me/sign-in-methods":
                if methodsStatus != 200 { return (methodsStatus, methodsStatus < 0 ? Data() : error("service_unavailable")) }
                guard let identities else { return (404, json(#"{"detail":"Not Found"}"#)) }
                return (200, json(#"{"password":{"set":true,"totp":false},"identities":"# + identities + #","reauth_until":null}"#))
            case "/api/v1/users/me/delete-account":
                return deleteStatus == 204 ? (204, Data()) : (deleteStatus, error("invalid_password"))
            default:
                return (404, json(#"{"detail":"Not Found"}"#))
            }
        }
        let defaults = UserDefaults(suiteName: "apple-delete-\(UUID().uuidString)")!
        let url = "https://delete-\(UUID().uuidString.prefix(8)).example.ac.jp"
        Workspaces.save(Workspaces.Saved(list: [Workspace(serverUrl: url, username: "taro")], active: url), to: defaults)
        let controller = AppController(defaults: defaults)
        controller.loadWorkspacesForTesting()
        let client = stubbedClient(url)
        client.accessToken = "access"
        controller.api = client
        controller.noticeDelay = 0
        let apple = FakeAppleAuthorizer(answer: credential)
        let revoker = FakeAppleRevoker(relay)
        controller.appleAuthorizer = apple
        controller.appleRevoker = revoker
        return Deletion(controller: controller, requests: requests, apple: apple, revoker: revoker)
    }

    private let appleIdentity = #"[{"id":"i2","provider":"apple","kind":"personal","email":null,"is_private_email":true,"subject":"001.apple","created_at":"","last_login_at":null,"usable":true}]"#

    func testDeletionRevokesWhenAppleConfirmsTheLinkedAppleID() async {
        let run = deletion(identities: appleIdentity, credential: { AppleCredential(user: "001.apple", identityToken: "t", authorizationCode: "code-1") },
                           relay: .revoked)
        let failure = await run.controller.deleteAccount(secret: "pw")
        XCTAssertNil(failure)
        XCTAssertEqual(run.apple.requests.count, 1)
        XCTAssertEqual(run.apple.requests.first?.scopes, [])
        XCTAssertEqual(run.revoker.codes, ["code-1"])
        XCTAssertEqual(run.requests.paths().filter { $0.contains("/users/me/") },
                       ["GET /api/v1/users/me/sign-in-methods", "POST /api/v1/users/me/delete-account"])
        XCTAssertNil(run.controller.signInNotice, "revoked: nothing to stop by hand")
        XCTAssertTrue(run.controller.workspaces.isEmpty, "signed out here")
    }

    func testDeletionStillHappensAndGuidesWhenTheRelayFails() async {
        for outcome in [AppleRevocation.Outcome.failed, .invalidCode, .rateLimited, .noRelay] {
            let run = deletion(identities: appleIdentity, credential: { AppleCredential(user: "001.apple", authorizationCode: "code-1") }, relay: outcome)
            let failure = await run.controller.deleteAccount(secret: "pw")
            XCTAssertNil(failure)
            XCTAssertEqual(run.revoker.codes, ["code-1"])
            XCTAssertTrue(run.requests.paths().contains("POST /api/v1/users/me/delete-account"))
            XCTAssertEqual(run.controller.signInNotice?.title, "Apple との連携を止めてください", "\(outcome)")
            XCTAssertNotNil(run.controller.signInNotice?.message.range(of: "Appleでサインインの使用を停止"))
        }
    }

    func testAnotherAppleIDOrAClosedSheetNeverReachesTheRelay() async {
        let cases: [() throws -> AppleCredential] = [
            { AppleCredential(user: "999.other", authorizationCode: "code-x") },   // another Apple ID on this device
            { throw AppleAuthorizationError.cancelled },                          // closed
            { AppleCredential(user: "001.apple", authorizationCode: nil) },        // no code
        ]
        for credential in cases {
            let run = deletion(identities: appleIdentity, credential: credential, relay: .revoked)
            let failure = await run.controller.deleteAccount(secret: "pw")
            XCTAssertNil(failure)
            XCTAssertTrue(run.revoker.codes.isEmpty)
            XCTAssertTrue(run.requests.paths().contains("POST /api/v1/users/me/delete-account"), "deleted all the same")
            XCTAssertEqual(run.controller.signInNotice?.title, "Apple との連携を止めてください")
        }
    }

    func testNoAppleNoSheetAndAFailedDeletionNoRevocation() async {
        // No Apple identity, and a server before M214: Apple is never asked.
        for identities in [#"[]"#, nil] as [String?] {
            let run = deletion(identities: identities, credential: { AppleCredential(user: "u", authorizationCode: "c") }, relay: .revoked)
            let failure = await run.controller.deleteAccount(secret: "pw")
            XCTAssertNil(failure)
            XCTAssertTrue(run.apple.requests.isEmpty)
            XCTAssertTrue(run.revoker.codes.isEmpty)
            XCTAssertNil(run.controller.signInNotice)
        }
        // The deletion refused (a wrong password): the code is never sent, the account stays signed in here.
        let refused = deletion(identities: appleIdentity, credential: { AppleCredential(user: "001.apple", authorizationCode: "code-1") },
                               relay: .revoked, deleteStatus: 422)
        let failure = await refused.controller.deleteAccount(secret: "wrong")
        XCTAssertEqual(failure, "現在のパスワードが違います")
        XCTAssertTrue(refused.revoker.codes.isEmpty)
        XCTAssertNil(refused.controller.signInNotice)
        XCTAssertEqual(refused.controller.workspaces.count, 1)
    }

    // MARK: review v0.1.105-main #2 #3 (SIGN_IN.md §15.6)

    /// #2: the list of sign-in methods not read (503, no answer) is not "no Apple": Apple is not asked (no subject to
    /// match), the deletion happens, and the guidance follows it. A list without Apple and a server without the list (404)
    /// stay quiet.
    func testReviewV0105_2AListThatCouldNotBeReadStillGuides() async {
        for status in [503, -1] {
            let run = deletion(identities: appleIdentity, credential: { AppleCredential(user: "001.apple", authorizationCode: "code-1") },
                               relay: .revoked, methodsStatus: status)
            let failure = await run.controller.deleteAccount(secret: "pw")
            XCTAssertNil(failure, "\(status)")
            XCTAssertTrue(run.apple.requests.isEmpty, "\(status): no Apple ID to match")
            XCTAssertTrue(run.revoker.codes.isEmpty)
            XCTAssertTrue(run.requests.paths().contains("POST /api/v1/users/me/delete-account"), "deleted all the same")
            XCTAssertEqual(run.controller.signInNotice?.title, "Apple との連携を確かめてください", "\(status)")
            XCTAssertNotNil(run.controller.signInNotice?.message.range(of: "確かめられなかった"))
            XCTAssertNotNil(run.controller.signInNotice?.message.range(of: "Appleでサインインの使用を停止"))
            XCTAssertTrue(run.controller.workspaces.isEmpty, "signed out here")
        }
        for identities in [#"[]"#, nil] as [String?] {
            let run = deletion(identities: identities, credential: { AppleCredential(user: "u", authorizationCode: "c") }, relay: .revoked)
            let failure = await run.controller.deleteAccount(secret: "pw")
            XCTAssertNil(failure)
            XCTAssertTrue(run.apple.requests.isEmpty)
            XCTAssertNil(run.controller.signInNotice, identities ?? "404")
        }
        // The list not read and the deletion refused: nothing shown, still signed in.
        let refused = deletion(identities: appleIdentity, credential: { AppleCredential(user: "001.apple", authorizationCode: "code-1") },
                               relay: .revoked, deleteStatus: 422, methodsStatus: 503)
        let failure = await refused.controller.deleteAccount(secret: "wrong")
        XCTAssertEqual(failure, "現在のパスワードが違います")
        XCTAssertNil(refused.controller.signInNotice)
    }

    private let twoAppleIdentities = #"[{"id":"i2","provider":"apple","kind":"personal","email":null,"is_private_email":true,"subject":"001.apple","created_at":"","last_login_at":null,"usable":true},{"id":"i3","provider":"apple","kind":"personal","email":null,"is_private_email":true,"subject":"002.apple","created_at":"","last_login_at":null,"usable":true}]"#

    /// #3: two Apple IDs linked and the device's is the second: its code reaches the relay; the first stays linked, so
    /// the guidance says so. The first one on the device works the same; an Apple ID linked to neither still never
    /// reaches the relay.
    func testReviewV0105_3TheSecondLinkedAppleIDIsRevokedAndTheOtherGuided() async {
        for (user, code) in [("002.apple", "code-2"), ("001.apple", "code-1")] {
            let run = deletion(identities: twoAppleIdentities, credential: { AppleCredential(user: user, authorizationCode: code) }, relay: .revoked)
            let failure = await run.controller.deleteAccount(secret: "pw")
            XCTAssertNil(failure, user)
            XCTAssertEqual(run.apple.requests.count, 1)
            XCTAssertEqual(run.revoker.codes, [code], user)
            XCTAssertEqual(run.controller.signInNotice?.title, "Apple との連携を止めてください", user)
            XCTAssertNotNil(run.controller.signInNotice?.message.range(of: "ほかに連携していた Apple ID"), user)
            XCTAssertNotNil(run.controller.signInNotice?.message.range(of: "Appleでサインインの使用を停止"))
        }
        // The relay failed: the general guidance (nothing was revoked).
        let failed = deletion(identities: twoAppleIdentities, credential: { AppleCredential(user: "002.apple", authorizationCode: "code-2") }, relay: .failed)
        _ = await failed.controller.deleteAccount(secret: "pw")
        XCTAssertEqual(failed.revoker.codes, ["code-2"])
        XCTAssertNotNil(failed.controller.signInNotice?.message.range(of: "自動では解除できませんでした"))
        XCTAssertNil(failed.controller.signInNotice?.message.range(of: "ほかに連携していた"))
        // Another Apple ID: never sent.
        let other = deletion(identities: twoAppleIdentities, credential: { AppleCredential(user: "999.other", authorizationCode: "code-x") }, relay: .revoked)
        _ = await other.controller.deleteAccount(secret: "pw")
        XCTAssertTrue(other.revoker.codes.isEmpty)
        XCTAssertEqual(other.controller.signInNotice?.title, "Apple との連携を止めてください")
    }

    func testAppleDeletionNoticeForEachStep() {
        XCTAssertNil(AppController.appleDeletionNotice(.none, revoked: false))
        XCTAssertNil(AppController.appleDeletionNotice(.code("c", othersLinked: false), revoked: true))
        XCTAssertNotNil(AppController.appleDeletionNotice(.code("c", othersLinked: true), revoked: true))
        XCTAssertNotNil(AppController.appleDeletionNotice(.code("c", othersLinked: false), revoked: false))
        XCTAssertNotNil(AppController.appleDeletionNotice(.unconfirmed, revoked: false))
        XCTAssertEqual(AppController.appleDeletionNotice(.unknown, revoked: false)?.title, "Apple との連携を確かめてください")
    }

    func testTheRelayCallAndItsAnswers() async throws {
        let requests = Requests()
        var answer: (Int, Data) = (200, json(#"{"outcome":"revoked"}"#))
        StubProtocol.handler = { request in
            _ = requests.record(request)
            return answer
        }
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubProtocol.self]
        let relay = RelayAppleRevoker(url: URL(string: "https://relay.example.com/api/v1/apple/revoke")!, clientId: "jp.chikuwachat.ios",
                                      session: URLSession(configuration: configuration))
        let revoked = await relay.revoke(authorizationCode: "code-1")
        XCTAssertEqual(revoked, .revoked)
        XCTAssertEqual(requests.seen.first?.method, "POST")
        XCTAssertEqual(requests.seen.first?.path, "/api/v1/apple/revoke")
        XCTAssertEqual(requests.seen.first?.body as? [String: String], ["client_id": "jp.chikuwachat.ios", "authorization_code": "code-1"])
        answer = (400, json(#"{"outcome":"invalid_code"}"#))
        let invalid = await relay.revoke(authorizationCode: "c")
        XCTAssertEqual(invalid, .invalidCode)
        answer = (502, json(#"{"outcome":"failed"}"#))
        let failed = await relay.revoke(authorizationCode: "c")
        XCTAssertEqual(failed, .failed)
        answer = (429, json(#"{"outcome":"rate_limited"}"#))
        let limited = await relay.revoke(authorizationCode: "c")
        XCTAssertEqual(limited, .rateLimited)
        answer = (404, json(#"{"detail":"Not Found"}"#)) // a relay that is off
        let off = await relay.revoke(authorizationCode: "c")
        XCTAssertEqual(off, .failed)
        answer = (200, json(#"{"outcome":"something"}"#))
        let odd = await relay.revoke(authorizationCode: "c")
        XCTAssertEqual(odd, .failed)
        answer = (-1, Data())
        let unreachable = await relay.revoke(authorizationCode: "c")
        XCTAssertEqual(unreachable, .failed)
        let none = await RelayAppleRevoker(url: nil).revoke(authorizationCode: "c")
        XCTAssertEqual(none, .noRelay)
    }

    func testTheRelayAddressIsHttpsOnly() {
        XCTAssertEqual(AppleRevocation.relayURL("https://relay.example.com/api/v1/apple/revoke")?.host, "relay.example.com")
        XCTAssertNil(AppleRevocation.relayURL(""))
        XCTAssertNil(AppleRevocation.relayURL("   "))
        XCTAssertNil(AppleRevocation.relayURL("http://relay.example.com/api/v1/apple/revoke"))
        XCTAssertNil(AppleRevocation.relayURL(nil))
        XCTAssertNil(AppleRevocation.relayURL(42))
        // The app's own Info.plist names the developer's relay.
        XCTAssertNotNil(AppleRevocation.bundleRelayURL)
        XCTAssertEqual(AppleRevocation.bundleRelayURL?.path, "/api/v1/apple/revoke")
    }

    // MARK: a revoked Apple ID signs its sessions out (§6.5)

    func testARevokedAppleIDSignsOutOnlyTheSessionsAppleOpened() async {
        let appleServer = "https://apple-\(UUID().uuidString.prefix(8)).example.ac.jp"
        let passwordServer = "https://pw-\(UUID().uuidString.prefix(8)).example.ac.jp"
        let defaults = UserDefaults(suiteName: "apple-revoked-\(UUID().uuidString)")!
        let list = [Workspace(serverUrl: appleServer, name: "Apple Lab", username: "taro"), Workspace(serverUrl: passwordServer, username: "taro")]
        Workspaces.save(Workspaces.Saved(list: list, active: passwordServer), to: defaults)
        let controller = AppController(defaults: defaults)
        controller.loadWorkspacesForTesting()
        controller.noticeDelay = 0
        AppleSessions.set(account: list[0].account, user: "001.apple")
        defer { AppleSessions.forget(account: list[0].account) }
        XCTAssertEqual(AppleSessions.user(account: list[0].account), "001.apple")

        // Another Apple ID on the device, or still authorized: nothing.
        for state in [ASAuthorizationAppleIDProvider.CredentialState.notFound, .authorized] {
            controller.appleCredentialChecker = FakeCredentialChecker(states: ["001.apple": state])
            await controller.checkAppleCredentials()
            XCTAssertTrue(controller.workspaces.allSatisfy(\.isSignedIn))
            XCTAssertNil(controller.signInNotice)
        }
        controller.appleCredentialChecker = FakeCredentialChecker(states: ["001.apple": .revoked])
        await controller.checkAppleCredentials()
        XCTAssertEqual(controller.workspaces.first { $0.serverUrl == appleServer }?.isSignedIn, false, "kept to sign back in")
        XCTAssertEqual(controller.workspaces.first { $0.serverUrl == passwordServer }?.isSignedIn, true, "a password session stays")
        XCTAssertEqual(controller.signInNotice?.title, "Apple でのサインインが取り消されました")
        XCTAssertNotNil(controller.signInNotice?.message.range(of: "Apple Lab"))
        XCTAssertNil(AppleSessions.user(account: list[0].account), "forgotten with the session")
        // Once signed out, it is not asked again.
        controller.signInNotice = nil
        await controller.checkAppleCredentials()
        XCTAssertNil(controller.signInNotice)
    }

    func testAppleSessionsKeepOnlyTheAppleUserThatOpenedTheSession() {
        let account = "https://keychain-\(UUID().uuidString.prefix(8)).example.ac.jp|taro"
        defer { AppleSessions.forget(account: account) }
        XCTAssertNil(AppleSessions.user(account: account))
        AppleSessions.set(account: account, user: "001.apple")
        XCTAssertEqual(AppleSessions.user(account: account), "001.apple")
        AppleSessions.set(account: account, user: nil) // signed in again with a password
        XCTAssertNil(AppleSessions.user(account: account))
    }

    // MARK: screens (SNAPSHOT_DIR=… writes them out)

    private func render<V: View>(_ view: V, size: CGSize, name: String, wait: TimeInterval = 1.0) throws {
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(origin: .zero, size: size))
        window.frame = CGRect(origin: .zero, size: size)
        let host = UIHostingController(rootView: view)
        host.view.backgroundColor = .systemBackground
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.frame = window.bounds
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(wait))
        let image = UIGraphicsImageRenderer(bounds: window.bounds).image { context in
            if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) { window.layer.render(in: context.cgContext) }
        }
        window.isHidden = true
        if let dir = ProcessInfo.processInfo.environment["SNAPSHOT_DIR"], let data = image.pngData() {
            let url = URL(fileURLWithPath: dir).appendingPathComponent(name)
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try data.write(to: url)
        }
    }

    func testLoginScreenOffersAppleAboveGoogle() throws {
        let defaults = UserDefaults(suiteName: "apple-snapshot-\(UUID().uuidString)")!
        defaults.set(server, forKey: Workspaces.legacyServerKey)
        let controller = AppController(defaults: defaults)
        let methods = LoginMethods(google: GoogleButtonText(domains: ["example.ac.jp"], label: nil, personal: true), apple: true)
        try render(LoginView(controller: controller, offersMethods: { _ in methods }), size: CGSize(width: 393, height: 852), name: "M216-login-apple-ios.png")
    }

    func testInviteScreens() throws {
        let controller = AppController(defaults: UserDefaults(suiteName: "invite-snapshot-\(UUID().uuidString)")!)
        let methods = AuthMethodsOut(google: .init(enabled: true, domains: ["example.ac.jp"], personal: "invite"), apple: .init(enabled: true))
        let join = InvitePreviewOut(invitedBy: "加納", role: "member", channels: ["general", "研究"], expiresAt: "", kind: "join",
                                    methods: InviteMethodsOut(password: true, google: true, apple: true))
        try render(NavigationStack { InviteView(controller: controller, server: URL(string: server)!, token: "t", preview: join, authMethods: methods) },
                   size: CGSize(width: 393, height: 852), name: "M216-invite-join-ios.png")
        let recover = InvitePreviewOut(invitedBy: "加納", role: "member", channels: [], expiresAt: "", kind: "recover",
                                       account: InviteAccountOut(username: "taro", displayName: "山田 太郎"),
                                       methods: InviteMethodsOut(password: true, google: true, apple: true))
        let claim = ExternalClaim(provider: .apple, ticket: "t", verifier: "v", appleUser: "001")
        let info = TicketInfoOut(provider: "apple", kind: "personal", email: "x7y@privaterelay.appleid.com", isPrivateEmail: true, name: nil)
        try render(NavigationStack { InviteView(controller: controller, server: URL(string: server)!, token: "t", preview: recover, authMethods: methods,
                                                way: .external(claim, info)) },
                   size: CGSize(width: 393, height: 852), name: "M216-invite-recover-ios.png")
        let joined = TicketInfoOut(provider: "google", kind: "personal", email: "taro@gmail.com", isPrivateEmail: false, name: "山田 太郎")
        try render(NavigationStack { InviteView(controller: controller, server: URL(string: server)!, token: "t", preview: join, authMethods: methods,
                                                way: .external(ExternalClaim(provider: .google, ticket: "t", verifier: "v"), joined)) },
                   size: CGSize(width: 393, height: 852), name: "M216-invite-google-ios.png")
    }

    func testSignInMethodsScreen() throws {
        StubProtocol.handler = { request in
            switch request.url?.path {
            case "/api/v1/users/me/sign-in-methods":
                return (200, json("""
                {"password":{"set":false,"totp":false},"identities":[
                  {"id":"i1","provider":"google","kind":"organization","email":"taro@example.ac.jp","created_at":"2026-12-01T00:00:00Z","last_login_at":"2026-12-02T05:00:00Z","usable":true},
                  {"id":"i2","provider":"apple","kind":"personal","email":"x7y@privaterelay.appleid.com","is_private_email":true,"subject":"001","created_at":"2026-12-01T00:00:00Z","last_login_at":null,"usable":true}],
                 "reauth_until":null}
                """))
            case "/api/v1/auth/methods":
                return (200, json(#"{"password":true,"google":{"enabled":true,"domains":["example.ac.jp"],"label":null,"personal":"invite"},"apple":{"enabled":true}}"#))
            default:
                return (404, Data())
            }
        }
        let controller = AppController(defaults: UserDefaults(suiteName: "methods-snapshot-\(UUID().uuidString)")!)
        let client = stubbedClient()
        client.accessToken = "access"
        controller.api = client
        controller.me = UserMe(id: "u", username: "taro", displayName: "山田 太郎", role: "member", deactivatedAt: nil, createdAt: "", updatedAt: "",
                               email: nil, mustChangePassword: false, hasPassword: false)
        try render(NavigationStack { SignInMethodsView(controller: controller) }, size: CGSize(width: 393, height: 900),
                   name: "M216-sign-in-methods-ios.png", wait: 1.5)
    }
}
