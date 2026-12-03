import AuthenticationServices
import CryptoKit
import Foundation
import SwiftUI
import UIKit

/// Sign in with Apple (M216, docs/SIGN_IN.md §5.3). The server gives a one-time nonce and its own URL (`iss`); the app
/// checks `iss` is the server it is connected to and hands Apple hex(SHA-256("taylis-apple-v1|" + iss + "|" + nonce)),
/// so an ID token got for one server never verifies on another (a hostile server that passes another server's nonce
/// on gets a token bound to its own URL). Apple's ID token goes back to the same server, which answers with a ticket:
/// a login ticket (exchanged as Google's) or a claim ticket (an invite, a recovery link, the settings, a
/// re-authentication). Nothing of Apple's is kept on the server or here, except the Apple user ID of a session that
/// Apple opened (`AppleSessions`, §6.5).
enum AppleSignIn {
    static let noncePrefix = "taylis-apple-v1"

    /// What a trip through Apple's sheet is for: the server request's purpose and the scope asked of Apple. Joining,
    /// recovering and linking ask for the name and the address (the display name's first value, the invite screen's
    /// 「Apple（…）で参加します」); signing in and re-authenticating ask for nothing (§5.3).
    enum Use: Equatable {
        case login, claim, reauth

        var purpose: SignInPurpose { self == .login ? .login : .claim }
        var scopes: [ASAuthorization.Scope] { self == .claim ? [.fullName, .email] : [] }
    }

    enum Outcome: Equatable {
        /// Use this ticket with the server the trip started on, with this verifier; `user` is the device's Apple user ID.
        case ticket(ticket: String, verifier: String, user: String)
        /// The person closed Apple's sheet: nothing to say.
        case cancelled
        case failed(String)
    }

    /// What Apple gets as the request's nonce (and its ID token carries back): lower-case hex of the SHA-256 of
    /// "taylis-apple-v1|<iss>|<nonce>", with `iss` exactly as the server sent it.
    static func requestNonce(issuer: String, nonce: String) -> String {
        SHA256.hash(data: Data("\(noncePrefix)|\(issuer)|\(nonce)".utf8)).map { String(format: "%02x", $0) }.joined()
    }

    /// The name Apple gave (only on the first consent), formatted for the locale; at most 80 characters.
    static func fullName(_ components: PersonNameComponents?) -> String? {
        guard let components else { return nil }
        let text = PersonNameComponentsFormatter().string(from: components).trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? nil : String(text.prefix(80))
    }

    static var failedText: String { tr("Apple でのサインインに失敗しました。もう一度お試しください") }

    /// The nonce from `api`'s server, Apple's sheet, then the ID token back to the same server. `server` is the address
    /// the app is connected to (or signing in to): the nonce's `iss` must be it.
    @MainActor
    static func run(api: ApiClient, server: URL, use: Use, authorizer: AppleAuthorizer) async -> Outcome {
        guard let verifier = Sso.newVerifier() else { return .failed(failedText) }
        let start: AppleNonceOut
        do {
            start = try await api.appleNonce(challenge: Sso.challenge(for: verifier), purpose: use.purpose)
        } catch {
            return .failed(ErrorMessages.text(for: error))
        }
        guard Sso.isFromServer(start.iss, server: server) else { return .failed(Sso.otherServerText) }
        let credential: AppleCredential
        do {
            credential = try await authorizer.authorize(nonce: requestNonce(issuer: start.iss, nonce: start.nonce), scopes: use.scopes)
        } catch AppleAuthorizationError.cancelled {
            return .cancelled
        } catch {
            return .failed(failedText)
        }
        guard let token = credential.identityToken, !token.isEmpty else { return .failed(failedText) }
        do {
            let answer = try await api.appleVerify(requestId: start.requestId, identityToken: token,
                                                   fullName: use == .claim ? fullName(credential.fullName) : nil)
            return .ticket(ticket: answer.ticket, verifier: verifier, user: credential.user)
        } catch {
            return .failed(ErrorMessages.text(for: error))
        }
    }

    /// §6.4 (TN3194's alternative): how to stop Sign in with Apple for Taylis by hand. The wording follows the iOS
    /// Settings (check it again when iOS renames them).
    static var manualStopSteps: String {
        tr("iPhone・iPad の「設定」→ 自分の名前 →「サインインとセキュリティ」→「Appleでサインイン」→ Taylis →「Appleでサインインの使用を停止」、または account.apple.com の「サインインとセキュリティ」から止められます。")
    }
}

/// What Apple's sheet gave back.
struct AppleCredential: Equatable {
    /// Apple's user ID for this app (the ID token's `sub`).
    let user: String
    var identityToken: String? = nil
    /// Five minutes, once: what the developer's relay exchanges to revoke (§6.2).
    var authorizationCode: String? = nil
    var fullName: PersonNameComponents? = nil
    var email: String? = nil
}

enum AppleAuthorizationError: Error, Equatable {
    /// The person closed the sheet.
    case cancelled
    case failed
}

/// Apple's sheet, behind a protocol so the flows can be tested with a fake.
@MainActor
protocol AppleAuthorizer {
    /// An Apple ID request with this nonce (nil: none) and scope.
    func authorize(nonce: String?, scopes: [ASAuthorization.Scope]) async throws -> AppleCredential
}

/// ASAuthorizationController over the key window. One request at a time.
@MainActor
final class SystemAppleAuthorizer: NSObject, AppleAuthorizer, ASAuthorizationControllerDelegate, ASAuthorizationControllerPresentationContextProviding {
    private var controller: ASAuthorizationController?
    private var continuation: CheckedContinuation<AppleCredential, Error>?

    func authorize(nonce: String?, scopes: [ASAuthorization.Scope]) async throws -> AppleCredential {
        guard continuation == nil else { throw AppleAuthorizationError.failed }
        let request = ASAuthorizationAppleIDProvider().createRequest()
        request.requestedScopes = scopes
        request.nonce = nonce
        return try await withCheckedThrowingContinuation { continuation in
            self.continuation = continuation
            let controller = ASAuthorizationController(authorizationRequests: [request])
            controller.delegate = self
            controller.presentationContextProvider = self
            self.controller = controller
            controller.performRequests()
        }
    }

    private func finish(_ result: Result<AppleCredential, Error>) {
        let continuation = continuation
        self.continuation = nil
        controller = nil
        continuation?.resume(with: result)
    }

    nonisolated func authorizationController(controller: ASAuthorizationController, didCompleteWithAuthorization authorization: ASAuthorization) {
        let credential = authorization.credential as? ASAuthorizationAppleIDCredential
        let answer = credential.map {
            AppleCredential(user: $0.user, identityToken: $0.identityToken.flatMap { String(data: $0, encoding: .utf8) },
                            authorizationCode: $0.authorizationCode.flatMap { String(data: $0, encoding: .utf8) },
                            fullName: $0.fullName, email: $0.email)
        }
        MainActor.assumeIsolated {
            if let answer { finish(.success(answer)) } else { finish(.failure(AppleAuthorizationError.failed)) }
        }
    }

    nonisolated func authorizationController(controller: ASAuthorizationController, didCompleteWithError error: Error) {
        let cancelled = (error as? ASAuthorizationError)?.code == .canceled
        MainActor.assumeIsolated { finish(.failure(cancelled ? AppleAuthorizationError.cancelled : AppleAuthorizationError.failed)) }
    }

    nonisolated func presentationAnchor(for controller: ASAuthorizationController) -> ASPresentationAnchor {
        MainActor.assumeIsolated {
            let windows = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.flatMap(\.windows)
            return windows.first(where: \.isKeyWindow) ?? windows.first ?? ASPresentationAnchor()
        }
    }
}

/// §6.5: whether the device's Apple ID still lets Taylis sign in (`getCredentialState`), behind a protocol for tests.
protocol AppleCredentialChecker {
    /// nil when it could not be told (no answer, an error): nothing is done then.
    func state(forUserID user: String) async -> ASAuthorizationAppleIDProvider.CredentialState?
}

struct SystemAppleCredentialChecker: AppleCredentialChecker {
    func state(forUserID user: String) async -> ASAuthorizationAppleIDProvider.CredentialState? {
        try? await ASAuthorizationAppleIDProvider().credentialState(forUserID: user)
    }
}

/// §6.5: the Apple user ID of each workspace session that Sign in with Apple opened, in the Keychain (the app's own
/// group: the extensions never sign in), keyed by the workspace's account ("server|username"). A session opened with a
/// password or Google has none, and is not signed out when Apple's grant ends.
enum AppleSessions {
    static let service = "jp.chikuwachat.ios.apple-user"

    static func user(account: String) -> String? { Keychain.get(account: account, service: service) }

    /// The session of `account` was opened with Apple as `user`; nil: with something else (forgets any).
    static func set(account: String, user: String?) {
        if let user, !user.isEmpty {
            Keychain.set(account: account, value: user, service: service, group: nil)
        } else {
            forget(account: account)
        }
    }

    static func forget(account: String) { Keychain.delete(account: account, service: service) }
}

/// §6.2 (M218 relay, PUSH_RELAY.md §6): the deletion's authorization code goes to the developer's relay, which revokes
/// Apple's grant with the developer's Sign in with Apple key. The relay keeps nothing.
enum AppleRevocation {
    enum Outcome: String, Equatable {
        case revoked
        case invalidCode = "invalid_code"
        case invalidClient = "invalid_client"
        case invalidRequest = "invalid_request"
        case rateLimited = "rate_limited"
        case failed
        /// The app has no relay (an own build with an empty `TaylisAppleRevokeURL`).
        case noRelay = "no_relay"
    }

    /// Info.plist `TaylisAppleRevokeURL`: https only; empty or anything else = no relay.
    static func relayURL(_ value: Any?) -> URL? {
        guard let text = (value as? String)?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty,
              let url = URL(string: text), url.scheme?.lowercased() == "https", url.host?.isEmpty == false else { return nil }
        return url
    }

    static var bundleRelayURL: URL? { relayURL(Bundle.main.object(forInfoDictionaryKey: "TaylisAppleRevokeURL")) }
    /// Sign in with Apple's client_id of a native app: its bundle ID.
    static var clientId: String { Bundle.main.bundleIdentifier ?? "jp.chikuwachat.ios" }
}

/// The relay call, behind a protocol for tests.
protocol AppleRevoker {
    func revoke(authorizationCode: String) async -> AppleRevocation.Outcome
}

struct RelayAppleRevoker: AppleRevoker {
    var url: URL? = AppleRevocation.bundleRelayURL
    var clientId: String = AppleRevocation.clientId
    var session: URLSession = .shared

    /// `POST {client_id, authorization_code}` → `{outcome}`. Anything but 200 "revoked" is not revoked.
    func revoke(authorizationCode: String) async -> AppleRevocation.Outcome {
        guard let url else { return .noRelay }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = 20
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.httpBody = try? JSON.plainEncoder.encode(JSONValue.object([
            "client_id": .string(clientId), "authorization_code": .string(authorizationCode),
        ]))
        guard let (data, response) = try? await session.data(for: request), let http = response as? HTTPURLResponse else { return .failed }
        struct Answer: Decodable { let outcome: String? }
        let outcome = (try? JSON.plainDecoder.decode(Answer.self, from: data))?.outcome.flatMap(AppleRevocation.Outcome.init(rawValue:))
        if http.statusCode == 200 { return outcome == .revoked ? .revoked : .failed }
        if http.statusCode == 429 { return .rateLimited }
        return outcome.flatMap { $0 == .revoked || $0 == .noRelay ? nil : $0 } ?? .failed
    }
}

/// Apple's own button (Human Interface Guidelines): 「Appleでサインイン」 / 「Appleで続ける」 in the system's words for
/// each language, black in light mode and white in dark mode. The tap is the app's: the nonce comes from the server
/// before Apple's sheet opens (SwiftUI's SignInWithAppleButton builds its request synchronously).
struct AppleSignInButton: View {
    enum Kind { case signIn, `continue` }

    let kind: Kind
    var height: CGFloat = 50
    let action: () -> Void
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.isEnabled) private var isEnabled

    /// The corners of the system's large bordered buttons beside it: a capsule on iOS 26, rounded before.
    private var corner: CGFloat {
        if #available(iOS 26.0, *) { return height / 2 }
        return 12
    }

    var body: some View {
        AppleIDButtonView(type: kind == .signIn ? .signIn : .continue, style: colorScheme == .dark ? .white : .black, cornerRadius: corner,
                          action: action)
            .id(colorScheme) // the style is fixed when the button is made
            .frame(height: height)
            .frame(maxWidth: .infinity)
            .opacity(isEnabled ? 1 : 0.5)
            .allowsHitTesting(isEnabled)
    }
}

private struct AppleIDButtonView: UIViewRepresentable {
    let type: ASAuthorizationAppleIDButton.ButtonType
    let style: ASAuthorizationAppleIDButton.Style
    let cornerRadius: CGFloat
    let action: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(action: action) }

    func makeUIView(context: Context) -> ASAuthorizationAppleIDButton {
        let button = ASAuthorizationAppleIDButton(authorizationButtonType: type, authorizationButtonStyle: style)
        button.cornerRadius = cornerRadius
        button.addTarget(context.coordinator, action: #selector(Coordinator.tapped), for: .touchUpInside)
        return button
    }

    func updateUIView(_ button: ASAuthorizationAppleIDButton, context: Context) {
        context.coordinator.action = action
        button.isEnabled = context.environment.isEnabled
    }

    final class Coordinator: NSObject {
        var action: () -> Void
        init(action: @escaping () -> Void) { self.action = action }
        @objc func tapped() { action() }
    }
}

/// Google's 「G」 (its sign-in button guidelines), for 「Google でログイン」 / 「Google で続ける」 only; the organisation's
/// own login keeps the neutral building (SSO.md §6).
struct GoogleMark: View {
    var size: CGFloat = 18

    var body: some View {
        Image("GoogleMark").resizable().scaledToFit().frame(width: size, height: size).accessibilityHidden(true)
    }
}

/// The Google button of the login, invite and settings screens: the 「G」 or the organisation's building, the words of
/// `text`, the same height as Apple's.
struct GoogleSignInButton: View {
    let text: GoogleButtonText
    var busy = false
    var minHeight: CGFloat = 50
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                if busy {
                    ProgressView()
                } else if text.organization {
                    Image(systemName: "building.2").accessibilityHidden(true)
                } else {
                    GoogleMark()
                }
                VStack(spacing: 2) {
                    Text(text.title).multilineTextAlignment(.center)
                    if let subtitle = text.subtitle {
                        Text(subtitle).font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center)
                    }
                }
            }
            .frame(maxWidth: .infinity, minHeight: minHeight - 16)
        }
        .accessibilityElement(children: .combine)
        .buttonStyle(.bordered)
        .controlSize(.large)
        // Google's own button is neutral (grey, dark text); the organisation's login keeps the app's colour.
        .tint(text.organization ? Color.accentColor : Color.primary)
    }
}
