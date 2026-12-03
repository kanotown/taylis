import SwiftUI

/// An alert to read after the screen changed under it (M216): Apple's grant ended (§6.5), or the deletion could not
/// revoke Apple's (§6.4). RootView shows it.
struct SignInNotice: Identifiable, Equatable {
    let id = UUID()
    let title: String
    let message: String
}

/// M216 (docs/SIGN_IN.md §2, §5.7, §9.3): the rules of 「ログイン方法」, kept apart from the screen for the tests.
enum SignInRules {
    /// 「Google（組織）」 / 「Google（個人）」 / 「Apple」.
    static func title(_ identity: IdentityOut) -> String {
        switch (identity.provider, identity.kind) {
        case ("google", "organization"): return tr("Google（組織）")
        case ("google", _): return tr("Google（個人）")
        case ("apple", _): return "Apple"
        default: return identity.provider
        }
    }

    /// The address; Apple's 「メールを非公開」 one reads 「非公開のアドレス」.
    static func address(_ identity: IdentityOut) -> String {
        if identity.isPrivateEmail == true { return tr("非公開のアドレス") }
        return identity.email ?? ""
    }

    /// 「Google（taro@gmail.com）」 / 「Apple（非公開のアドレス）」 / 「Apple」, for the invite screen and the confirmations.
    static func account(provider: String, email: String?, isPrivateEmail: Bool) -> String {
        let name = ExternalProvider(rawValue: provider)?.name ?? provider
        let address = isPrivateEmail ? tr("非公開のアドレス") : (email ?? "")
        return address.isEmpty ? name : tr("\(name)（\(address)）")
    }

    /// The ways this account can sign in now (§2): the password, the usable external accounts.
    static func usableCount(_ methods: SignInMethodsOut, withoutPassword: Bool = false, withoutIdentity: String? = nil) -> Int {
        (methods.password.set && !withoutPassword ? 1 : 0) + methods.identities.filter { $0.usable && $0.id != withoutIdentity }.count
    }

    /// Never the last way to sign in (the server answers 409 last_sign_in_method).
    static func canRemove(_ identity: IdentityOut, in methods: SignInMethodsOut) -> Bool {
        usableCount(methods, withoutIdentity: identity.id) > 0
    }

    static func canRemovePassword(_ methods: SignInMethodsOut) -> Bool {
        methods.password.set && usableCount(methods, withoutPassword: true) > 0
    }

    /// Only organisations' Google accounts sign in (lost at graduation): 「個人の Google・Apple・パスワードも…」.
    static func organizationOnly(_ methods: SignInMethodsOut) -> Bool {
        let usable = methods.identities.filter(\.usable)
        return !methods.password.set && !usable.isEmpty && usable.allSatisfy { $0.provider == "google" && $0.kind == "organization" }
    }

    /// How this account can prove who it is (the server's `reauth_required` details say the same).
    static func reauthMethods(_ methods: SignInMethodsOut) -> [String] {
        var found = methods.password.set ? ["password"] : []
        for provider in ["google", "apple"] where methods.identities.contains(where: { $0.provider == provider && $0.usable }) {
            found.append(provider)
        }
        return found
    }

    /// Linking and unlinking go without another re-authentication until `reauth_until`.
    static func withinWindow(_ methods: SignInMethodsOut, now: Date = Date()) -> Bool {
        guard let until = methods.reauthUntil.flatMap(parseIsoDate) else { return false }
        return until > now
    }

    /// 「Google アカウントを連携」: Google is on, for personal accounts or the organisation's domains.
    static func canLinkGoogle(_ methods: AuthMethodsOut?) -> Bool {
        guard let methods, methods.googleEnabled else { return false }
        return methods.personalGoogle || !(methods.google?.domains ?? []).isEmpty
    }

    static func canLinkApple(_ methods: AuthMethodsOut?) -> Bool { methods?.appleEnabled == true }
}

/// 自分 → アカウント → 「ログイン方法」 (§9.3): the password with two-factor authentication, the linked Google and
/// Apple accounts, and linking more. A server before M214 has no list: the password change and 2FA as before.
struct SignInMethodsView: View {
    @Bindable var controller: AppController
    @State private var overview: SignInMethodsOut?
    @State private var authMethods: AuthMethodsOut?
    /// A server before M214 (no GET /users/me/sign-in-methods).
    @State private var legacy = false
    @State private var loadError: String?
    @State private var totp: TotpStatusOut?
    @State private var totpSheet: TotpSheet?
    @State private var reauth: ReauthPrompt?
    @State private var unlinking: IdentityOut?
    @State private var settingPassword = false
    @State private var removingPassword = false
    @State private var appleUnlinked = false
    @State private var error: String?
    @State private var busy = false

    /// What waits for the re-authentication.
    enum Pending: Equatable {
        case link(ExternalProvider)
        case unlink(IdentityOut)
        case setPassword
    }

    struct ReauthPrompt: Identifiable {
        let id = UUID()
        let methods: [String]
        let pending: Pending
    }

    private var hasPassword: Bool { overview?.password.set ?? (controller.me?.passwordSet ?? true) }

    var body: some View {
        Form {
            if legacy {
                legacyPassword
            } else if let overview {
                passwordSection(overview)
                if overview.password.set { totpSection }
                identitiesSection(overview)
                addSection
            } else if let loadError {
                Section {
                    Text(loadError).foregroundStyle(.secondary)
                    Button("再試行") { Task { await load() } }
                }
            } else {
                Section { HStack(spacing: 8) { ProgressView(); Text("読み込んでいます…").foregroundStyle(.secondary) } }
            }
            if let error { Section { Text(error).foregroundStyle(.red) } }
        }
        .disabled(busy)
        .navigationTitle("ログイン方法")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .refreshable { await load() }
        .sheet(item: $totpSheet) { sheet in
            switch sheet {
            case .setup: TotpSetupView(controller: controller) { totpSheet = nil; Task { await load() } }
            case .disable: TotpDisableView(controller: controller) { totpSheet = nil; Task { await load() } }
            }
        }
        .sheet(item: $reauth) { prompt in
            ReauthView(controller: controller, methods: prompt.methods, totp: overview?.password.totp ?? false,
                       appleShown: SignInRules.canLinkApple(authMethods)) {
                reauth = nil
                Task {
                    await load()
                    // The sheet is still going away: the next sheet (Apple's, Google's, the password's) waits for it.
                    try? await Task.sleep(nanoseconds: 500_000_000)
                    await run(prompt.pending)
                }
            }
        }
        .sheet(isPresented: $settingPassword) {
            SetPasswordView(controller: controller) { settingPassword = false; Task { await load() } }
        }
        .sheet(isPresented: $removingPassword) {
            RemovePasswordView(controller: controller, totp: overview?.password.totp ?? false) {
                removingPassword = false
                Task { await load() }
            }
        }
        .alert(unlinking.map { tr("\(SignInRules.account(provider: $0.provider, email: $0.email, isPrivateEmail: $0.isPrivateEmail == true)) の連携を解除しますか？") } ?? "",
               isPresented: Binding(get: { unlinking != nil }, set: { if !$0 { unlinking = nil } }), presenting: unlinking) { identity in
            Button("キャンセル", role: .cancel) {}
            Button("連携を解除", role: .destructive) { start(.unlink(identity)) }
        } message: { identity in
            Text(identity.provider == "apple" ? tr("このサーバでは、この Apple ID でログインできなくなります（どの端末からも）。")
                                              : tr("このサーバでは、この Google アカウントでログインできなくなります。"))
        }
        .alert("Apple の連携を解除しました", isPresented: $appleUnlinked) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(tr("Apple 側の記録は iPhone の設定から止められます。") + "\n" + AppleSignIn.manualStopSteps)
        }
    }

    // MARK: sections

    @ViewBuilder
    private func passwordSection(_ overview: SignInMethodsOut) -> some View {
        Section {
            HStack {
                Label("パスワード", systemImage: "key")
                Spacer()
                Text(overview.password.set ? tr("設定済み") : tr("未設定")).foregroundStyle(.secondary)
            }
            if overview.password.set {
                NavigationLink(value: YouRoute.password) { Text("パスワードを変更") }
                Button("パスワードを削除", role: .destructive) { removingPassword = true }
                    .disabled(!SignInRules.canRemovePassword(overview))
            } else {
                Button("パスワードを設定") { start(.setPassword) }
            }
        } footer: {
            if overview.password.set && !SignInRules.canRemovePassword(overview) {
                Text("ほかのログイン方法を追加してから外せます。")
            } else if !overview.password.set {
                Text("パスワードを決めておくと、Google・Apple を使えない端末やブラウザからもログインできます。")
            }
        }
    }

    @ViewBuilder
    private var totpSection: some View {
        Section {
            if let totp {
                HStack {
                    Image(systemName: totp.enabled ? "checkmark.shield.fill" : "shield").foregroundStyle(totp.enabled ? Color.green : Color.secondary)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(totp.enabled ? "有効" : "無効").font(.body)
                        Text(totp.enabled ? "ログイン時に認証アプリのコードが必要です · 回復コード残り \(totp.recoveryCodesLeft)" : "パスワードだけでログインできます")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button(totp.enabled ? "無効にする" : "有効にする") { totpSheet = totp.enabled ? .disable : .setup }
                        .buttonStyle(.borderless)
                }
            } else {
                Text("確認中…").foregroundStyle(.secondary)
            }
        } header: {
            Text("2 要素認証")
        } footer: {
            Text("パスワードでのログインにだけ効きます。Google・Apple はそれぞれの 2 段階認証で守ってください。")
        }
    }

    @ViewBuilder
    private func identitiesSection(_ overview: SignInMethodsOut) -> some View {
        if !overview.identities.isEmpty {
            Section {
                ForEach(overview.identities) { identity in identityRow(identity, in: overview) }
            } header: {
                Text("Google・Apple")
            } footer: {
                VStack(alignment: .leading, spacing: 6) {
                    if overview.identities.contains(where: { !SignInRules.canRemove($0, in: overview) }) {
                        Text("ほかのログイン方法を追加してから外せます。")
                    }
                    if SignInRules.organizationOnly(overview) {
                        Text("大学のアカウントは卒業すると使えなくなります。個人の Google・Apple・パスワードも追加しておくと安心です。")
                    }
                }
            }
        }
    }

    private func identityRow(_ identity: IdentityOut, in overview: SignInMethodsOut) -> some View {
        HStack(spacing: 12) {
            HStack(spacing: 12) {
                Group {
                    if identity.provider == "apple" {
                        Image(systemName: "apple.logo").font(.title3)
                    } else if identity.kind == "organization" {
                        Image(systemName: "building.2").foregroundStyle(.secondary)
                    } else {
                        GoogleMark(size: 20)
                    }
                }
                .frame(width: 24)
                VStack(alignment: .leading, spacing: 2) {
                    Text(SignInRules.title(identity))
                    let address = SignInRules.address(identity)
                    if !address.isEmpty { Text(address).font(.footnote).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle) }
                    Text(identity.lastLoginAt.map { SessionList.lastUsed($0) } ?? tr("まだログインに使っていません"))
                        .font(.caption).foregroundStyle(.secondary)
                    if !identity.usable {
                        Text("このサーバでは今は使えません").font(.caption).foregroundStyle(.orange)
                    }
                }
            }
            .accessibilityElement(children: .combine)
            Spacer(minLength: 8)
            Button("連携を解除", role: .destructive) { unlinking = identity }
                .buttonStyle(.borderless)
                .font(.subheadline)
                .disabled(!SignInRules.canRemove(identity, in: overview))
        }
    }

    @ViewBuilder
    private var addSection: some View {
        let apple = SignInRules.canLinkApple(authMethods)
        let google = SignInRules.canLinkGoogle(authMethods)
        if apple || google {
            Section {
                // Apple above Google, the same size (App Store guideline 4.8, Human Interface Guidelines).
                if apple {
                    AppleSignInButton(kind: .continue) { start(.link(.apple)) }
                        .listRowInsets(EdgeInsets(top: 8, leading: 16, bottom: 8, trailing: 16))
                }
                if google {
                    GoogleSignInButton(text: GoogleButtonText(title: tr("Google アカウントを連携"), subtitle: nil, organization: false)) {
                        start(.link(.google))
                    }
                    .listRowInsets(EdgeInsets(top: 8, leading: 16, bottom: 8, trailing: 16))
                }
            } header: {
                Text(apple ? tr("Apple・Google を連携") : tr("Google を連携"))
            } footer: {
                Text("連携すると、そのアカウントでもこのサーバにログインできます。")
            }
        }
    }

    /// Before M214: the password's rows as they were (an account without one has none).
    @ViewBuilder
    private var legacyPassword: some View {
        if controller.me?.passwordSet ?? true {
            Section { NavigationLink(value: YouRoute.password) { Label("パスワードを変更", systemImage: "key") } }
            totpSection
        } else {
            Section { Text("このサーバでは、ログイン方法を変えられません。").foregroundStyle(.secondary) }
        }
    }

    // MARK: actions

    private func load() async {
        async let methods = controller.sessionAuthMethods()
        do {
            overview = try await controller.signInMethods()
            legacy = false
            loadError = nil
        } catch ApiError.api(let status, _, _) where status == 404 {
            legacy = true
        } catch {
            if overview == nil { loadError = controller.describe(error) } else { self.error = controller.describe(error) }
        }
        authMethods = await methods
        if hasPassword { totp = await controller.totpStatus() }
    }

    /// Linking, unlinking and setting a password: the re-authentication first when this session's window is over.
    private func start(_ pending: Pending) {
        error = nil
        guard let overview else { return }
        if SignInRules.withinWindow(overview) {
            Task { await run(pending) }
        } else {
            reauth = ReauthPrompt(methods: SignInRules.reauthMethods(overview), pending: pending)
        }
    }

    private func run(_ pending: Pending) async {
        if case .setPassword = pending {
            settingPassword = true
            return
        }
        busy = true
        defer { busy = false }
        do {
            switch pending {
            case .link(let provider):
                switch await controller.sessionClaim(provider, use: .claim, appleShown: SignInRules.canLinkApple(authMethods)) {
                case .claim(let claim):
                    overview = try await controller.linkIdentity(claim)
                    controller.notice = tr("ログイン方法を追加しました")
                case .cancelled:
                    return
                case .failed(let text):
                    error = text
                    return
                }
            case .unlink(let identity):
                try await controller.unlinkIdentity(identity)
                await load()
                if identity.provider == "apple" { appleUnlinked = true }
            case .setPassword:
                break
            }
        } catch let required as ReauthRequired {
            reauth = ReauthPrompt(methods: required.methods, pending: pending)
        } catch {
            self.error = controller.describe(error)
        }
    }
}

/// 「本人の確認」 (POST /auth/reauth): the password (and code), or one of my own Google / Apple accounts. Linking and
/// unlinking are then open for 10 minutes.
struct ReauthView: View {
    @Bindable var controller: AppController
    let methods: [String]
    let totp: Bool
    /// The screen offers Apple: Google's start says so (`apple_shown`).
    let appleShown: Bool
    var onDone: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var password = ""
    @State private var code = ""
    @State private var needsCode = false
    @State private var error: String?
    @State private var busy = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text("ログイン方法を変えるには、本人であることをもう一度確かめます。").font(.footnote)
                }
                if methods.contains("apple") || methods.contains("google") {
                    Section {
                        if methods.contains("apple") {
                            AppleSignInButton(kind: .continue) { Task { await external(.apple) } }
                        }
                        if methods.contains("google") {
                            GoogleSignInButton(text: GoogleButtonText(title: tr("Google で続ける"), subtitle: nil, organization: false)) {
                                Task { await external(.google) }
                            }
                        }
                    }
                    .listRowInsets(EdgeInsets(top: 8, leading: 16, bottom: 8, trailing: 16))
                }
                if methods.contains("password") {
                    Section("パスワード") {
                        SecureField("パスワード", text: $password).textContentType(.password)
                        if needsCode || totp {
                            TextField("認証アプリの 6 桁のコード（または回復コード）", text: $code)
                                .keyboardType(.asciiCapable).textContentType(.oneTimeCode).textInputAutocapitalization(.never).autocorrectionDisabled()
                        }
                        Button("確認") { Task { await withPassword() } }
                            .disabled(password.isEmpty || busy)
                    }
                }
                if methods.isEmpty {
                    Section { Text("このアカウントで使える確かめ方がありません。管理者に連絡してください。") }
                }
                if let error { Section { Text(error).foregroundStyle(.red) } }
            }
            .disabled(busy)
            .navigationTitle("本人の確認")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("キャンセル") { dismiss() } } }
        }
    }

    private func withPassword() async {
        busy = true
        defer { busy = false }
        error = nil
        do {
            try await controller.reauthenticate(password: password, totpCode: needsCode || totp ? code : nil)
            onDone()
        } catch {
            if case ApiError.api(_, let code, _) = error, code == "totp_required" { needsCode = true }
            self.error = Totp.errorText(error) ?? controller.describe(error)
        }
    }

    private func external(_ provider: ExternalProvider) async {
        busy = true
        defer { busy = false }
        error = nil
        switch await controller.sessionClaim(provider, use: .reauth, appleShown: appleShown) {
        case .claim(let claim):
            do {
                try await controller.reauthenticate(claim: claim)
                onDone()
            } catch {
                self.error = controller.describe(error)
            }
        case .cancelled:
            break
        case .failed(let text):
            error = text
        }
    }
}

/// 「パスワードを設定」 for an account without one (inside the re-authentication window).
struct SetPasswordView: View {
    @Bindable var controller: AppController
    var onDone: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var password = ""
    @State private var repeated = ""
    @State private var error: String?
    @State private var busy = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    SecureField("新しいパスワード（8 文字以上）", text: $password).textContentType(.newPassword)
                    SecureField("新しいパスワード（確認）", text: $repeated).textContentType(.newPassword)
                } footer: {
                    Text("ユーザー名とこのパスワードで、どの端末からもログインできるようになります。")
                }
                if !repeated.isEmpty && password != repeated { Section { Text("パスワードが一致しません").foregroundStyle(.red) } }
                if let error { Section { Text(error).foregroundStyle(.red) } }
                Section {
                    Button("設定する") { Task { await save() } }
                        .disabled(busy || password.count < 8 || password != repeated)
                }
            }
            .disabled(busy)
            .navigationTitle("パスワードを設定")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("キャンセル") { dismiss() } } }
        }
    }

    private func save() async {
        busy = true
        defer { busy = false }
        do {
            try await controller.setPassword(password)
            controller.notice = tr("パスワードを設定しました")
            onDone()
        } catch {
            self.error = controller.describe(error)
        }
    }
}

/// 「パスワードを削除」: proved by the password (and code); two-factor authentication goes with it.
struct RemovePasswordView: View {
    @Bindable var controller: AppController
    let totp: Bool
    var onDone: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var password = ""
    @State private var code = ""
    @State private var error: String?
    @State private var busy = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    SecureField("現在のパスワード", text: $password).textContentType(.password)
                    if totp {
                        TextField("認証アプリの 6 桁のコード（または回復コード）", text: $code)
                            .keyboardType(.asciiCapable).textContentType(.oneTimeCode).textInputAutocapitalization(.never).autocorrectionDisabled()
                    }
                } footer: {
                    Text(totp ? tr("パスワードでのログインができなくなり、2 要素認証も外れます。Google・Apple でログインしてください。")
                              : tr("パスワードでのログインができなくなります。Google・Apple でログインしてください。"))
                }
                if let error { Section { Text(error).foregroundStyle(.red) } }
                Section {
                    Button("パスワードを削除", role: .destructive) { Task { await remove() } }
                        .disabled(busy || password.isEmpty || (totp && code.trimmingCharacters(in: .whitespaces).isEmpty))
                }
            }
            .disabled(busy)
            .navigationTitle("パスワードを削除")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("キャンセル") { dismiss() } } }
        }
    }

    private func remove() async {
        busy = true
        defer { busy = false }
        do {
            try await controller.removePassword(current: password, totpCode: totp ? code : nil)
            controller.notice = tr("パスワードを削除しました")
            onDone()
        } catch {
            self.error = Totp.errorText(error) ?? controller.describe(error)
        }
    }
}
