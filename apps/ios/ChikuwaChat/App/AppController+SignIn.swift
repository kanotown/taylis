import Foundation

/// M216 (docs/SIGN_IN.md §5.7, §9.3): 「ログイン方法」 — my password and my Google / Apple accounts, on the workspace on
/// screen. Linking, unlinking and setting a password need a re-authentication within the last 10 minutes (POST
/// /auth/reauth); the screen asks for it first, and again when the server answers `ReauthRequired`.
extension AppController {
    private func signedIn() throws -> ApiClient {
        guard let api else { throw ApiError.api(status: 0, code: "signed_out", message: tr("ログインしていません")) }
        return api
    }

    func signInMethods() async throws -> SignInMethodsOut { try await signedIn().signInMethods() }

    /// GET /auth/methods of the workspace on screen: which accounts can be linked here. nil on any failure.
    func sessionAuthMethods() async -> AuthMethodsOut? {
        guard let api else { return nil }
        return try? await api.authMethods()
    }

    /// A Google or Apple claim against the workspace on screen (its sheet, then the ticket).
    func sessionClaim(_ provider: ExternalProvider, use: AppleSignIn.Use, appleShown: Bool) async -> ClaimOutcome {
        guard let api else { return .failed(tr("ログインしていません")) }
        return await claim(provider, server: api.baseUrl, use: use, appleShown: appleShown)
    }

    /// POST /auth/reauth with my password (and the authenticator code).
    func reauthenticate(password: String, totpCode: String?) async throws {
        _ = try await signedIn().reauth(password: password, totpCode: totpCode.map(Totp.normalize))
    }

    /// POST /auth/reauth with the claim of one of my own Google / Apple accounts.
    func reauthenticate(claim: ExternalClaim) async throws {
        _ = try await signedIn().reauth(claim: claim)
    }

    func linkIdentity(_ claim: ExternalClaim) async throws -> SignInMethodsOut { try await signedIn().linkIdentity(claim) }

    /// Unlinks `identity`. An Apple account whose user opened this session stops signing it out (§6.5): the link is gone.
    func unlinkIdentity(_ identity: IdentityOut) async throws {
        try await signedIn().unlinkIdentity(id: identity.id)
        if identity.provider == ExternalProvider.apple.rawValue, let account = activeWorkspace?.account,
           let subject = identity.subject, AppleSessions.user(account: account) == subject {
            AppleSessions.forget(account: account)
        }
    }

    /// An account without a password gets one; `me.has_password` follows.
    func setPassword(_ password: String) async throws {
        try await signedIn().setPassword(password)
        await refreshMe()
    }

    /// The password (and two-factor authentication with it) goes; never the last way to sign in (409).
    func removePassword(current: String, totpCode: String?) async throws {
        try await signedIn().removePassword(current: current, totpCode: totpCode.map(Totp.normalize))
        await refreshMe()
    }

    private func refreshMe() async {
        guard let api, let fresh = try? await api.me() else { return }
        me = fresh
        if store.me != nil { store.setMe(fresh) }
    }
}
