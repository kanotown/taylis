import SwiftUI

/// Joining with an invite link (M12h): paste the link, see who invites, choose a name and a password. M216
/// (docs/SIGN_IN.md §9.2): 「参加のしかた」 — Apple, Google or a password of one's own; Google and Apple prove the
/// account first (a claim ticket), then the name is chosen and the account made with it. A recovery link (an
/// administrator's, for someone who lost every way to sign in) sets a sign-in method of the account it names instead.
struct InviteView: View {
    @Bindable var controller: AppController
    @State private var link = ""
    @State private var target: (server: URL, token: String)?
    @State private var preview: InvitePreviewOut?
    /// GET /auth/methods of the invite's server: the Google button's words.
    @State private var authMethods: AuthMethodsOut?
    @State private var way: Way = .choose
    @State private var username = ""
    @State private var displayName = ""
    @State private var password = ""
    @State private var repeatPassword = ""
    @State private var error: String?
    @State private var busy = false
    @State private var externalBusy: ExternalProvider?
    /// M190: a link to a server on the internet over plain HTTP is confirmed before the server is first asked.
    @State private var insecure = InsecureServerPrompt()

    init(controller: AppController) {
        self.controller = controller
    }

    /// Tests: a link already looked up (its server, token, preview and the server's methods), at `way`.
    init(controller: AppController, server: URL, token: String, preview: InvitePreviewOut, authMethods: AuthMethodsOut?, way: Way = .choose) {
        self.controller = controller
        _target = State(initialValue: (server, token))
        _preview = State(initialValue: preview)
        _authMethods = State(initialValue: authMethods)
        _way = State(initialValue: way)
    }

    /// How the person joins (or recovers).
    enum Way: Equatable {
        /// 「参加のしかた」: the buttons.
        case choose
        case password
        /// Google / Apple proved this account (the ticket is spent by the next accept or recover).
        case external(ExternalClaim, TicketInfoOut)
    }

    private var minLength: Int { preview?.passwordMinLength ?? 8 }
    private var mismatch: Bool { !repeatPassword.isEmpty && password != repeatPassword }
    private var recovery: Bool { preview?.isRecovery == true }
    private var offersApple: Bool { preview?.methods?.apple == true }
    private var offersGoogle: Bool { preview?.methods?.google == true }
    /// A server before M214, or one with neither Google nor Apple: the password form at once.
    private var externalOffered: Bool { offersApple || offersGoogle }

    private var nameReady: Bool { recovery || (username.count >= 3 && !displayName.trimmingCharacters(in: .whitespaces).isEmpty) }
    private var canSubmitPassword: Bool { !busy && !mismatch && nameReady && password.count >= minLength && repeatPassword == password }

    var body: some View {
        Form {
            if let target, let preview {
                headerSection(target, preview)
                switch way {
                case .choose:
                    chooseSection
                case .password:
                    if !recovery { nameSection }
                    passwordSection
                case .external(let claim, let info):
                    if !recovery { nameSection }
                    externalSection(claim, info)
                }
                if mismatch, way == .password { Section { Text("パスワードが一致しません").foregroundStyle(.red) } }
                if let error { Section { Text(error).foregroundStyle(.red) } }
                Section {
                    if way != .choose, externalOffered {
                        Button("ほかの方法を選ぶ") { choose() }
                    }
                    Button("別のリンクを使う") { reset() }
                }
            } else {
                Section("招待リンク") {
                    TextField(String("https://chat.example.com/invite/…"), text: $link)  // a String: no blue link (as LoginView)
                        .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                }
                Section { Text("管理者から受け取ったリンクを貼り付けると、ユーザー名とログインのしかたを自分で決めて参加できます。").font(.footnote) }
                if let error { Section { Text(error).foregroundStyle(.red) } }
                Section {
                    Button {
                        check()
                    } label: {
                        if busy { ProgressView() } else { Text("リンクを確認") }
                    }
                    .disabled(busy || link.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
        .navigationTitle(recovery ? "ログイン方法を設定" : "招待リンクで参加")
        .navigationBarTitleDisplayMode(.inline)
        .insecureServerAlert(insecure)
    }

    // MARK: sections

    @ViewBuilder
    private func headerSection(_ target: (server: URL, token: String), _ preview: InvitePreviewOut) -> some View {
        Section {
            if recovery, let account = preview.account {
                Text("@\(account.username)（\(account.displayName)）のログイン方法を設定します").font(.headline)
                Text("管理者が発行した復帰リンクです。新しいパスワードを決めるか、Google・Apple のアカウントを結び付けてログインします。").font(.footnote)
            } else {
                Text("\(preview.invitedBy) さんから招待されています").font(.headline)
                if preview.role == "admin" { Text("管理者として参加します").font(.footnote) }
                if preview.role == "manager" { Text("運営として参加します").font(.footnote) } // M142
                if let lab = preview.lab { Text(Invite.labLine(lab)).font(.footnote) }  // L7
                if !preview.channels.isEmpty {
                    Text(tr("参加するチャンネル：") + preview.channels.map { "#\($0)" }.joined(separator: " ")).font(.footnote).foregroundStyle(.secondary)
                }
            }
            Text("サーバ \(target.server.absoluteString)").font(.footnote).foregroundStyle(.secondary)
        }
    }

    /// 「参加のしかた」: Apple above Google, the same size (guideline 4.8, Human Interface Guidelines), then the password.
    private var chooseSection: some View {
        Section {
            if offersApple {
                AppleSignInButton(kind: .continue) { Task { await prove(.apple) } }
                    .disabled(busy || externalBusy != nil)
            }
            if offersGoogle {
                GoogleSignInButton(text: GoogleButtonText.invite(authMethods), busy: externalBusy == .google) { Task { await prove(.google) } }
                    .disabled(busy || externalBusy != nil)
            }
            Button {
                error = nil
                way = .password
            } label: {
                Label(recovery ? tr("新しいパスワードを決める") : tr("パスワードを決めて参加"), systemImage: "key")
                    .frame(maxWidth: .infinity, minHeight: 34)
            }
            .buttonStyle(.bordered)
            .controlSize(.large)
            .disabled(busy || externalBusy != nil)
        } header: {
            Text(recovery ? tr("ログインのしかた") : tr("参加のしかた"))
        } footer: {
            if offersApple || offersGoogle {
                Text(recovery ? tr("Google・Apple を選ぶと、そのアカウントでこのアカウントにログインできるようになります。")
                              : tr("Google・Apple を選ぶと、そのアカウントでログインします（パスワードは要りません）。"))
            }
        }
        .listRowInsets(EdgeInsets(top: 8, leading: 16, bottom: 8, trailing: 16))
    }

    private var nameSection: some View {
        Section("アカウント") {
            TextField("ユーザー名（3〜32 文字、a-z 0-9 . _ -）", text: $username)
                .textContentType(.username).textInputAutocapitalization(.never).autocorrectionDisabled()
                .onChange(of: username) { _, value in username = value.lowercased() }
            TextField("表示名", text: $displayName)
        }
    }

    private var passwordSection: some View {
        Section {
            SecureField("パスワード（\(minLength) 文字以上）", text: $password).textContentType(.newPassword)
            SecureField("パスワード（確認）", text: $repeatPassword).textContentType(.newPassword)
            Button {
                Task { await submit(sso: nil) }
            } label: {
                if busy { ProgressView() } else { Text(recovery ? "パスワードを設定してログイン" : "参加する") }
            }
            .disabled(!canSubmitPassword)
        } header: {
            Text(recovery ? "新しいパスワード" : "パスワード")
        }
    }

    private func externalSection(_ claim: ExternalClaim, _ info: TicketInfoOut) -> some View {
        let account = SignInRules.account(provider: info.provider, email: info.email, isPrivateEmail: info.isPrivateEmail)
        return Section {
            HStack(spacing: 10) {
                if claim.provider == .apple { Image(systemName: "apple.logo") } else if info.kind == "organization" {
                    Image(systemName: "building.2").foregroundStyle(.secondary)
                } else { GoogleMark() }
                Text(recovery ? tr("\(account) でログインできるようにします") : tr("\(account) で参加します"))
                Spacer(minLength: 4)
                Button("変更") { choose() }.buttonStyle(.borderless)
            }
            Button {
                Task { await submit(sso: claim) }
            } label: {
                if busy { ProgressView() } else { Text(recovery ? "結び付けてログイン" : "参加する") }
            }
            .disabled(busy || !nameReady)
        } footer: {
            if !recovery { Text("このサーバでは、ユーザー名と表示名はほかの人にも見えます。") }
        }
    }

    // MARK: actions

    private func check() {
        guard let parsed = Invite.parse(link) else {
            error = tr("招待リンクの形式が正しくありません（https://サーバ/invite/… の形です）")
            return
        }
        error = nil
        let typed = parsed.server.absoluteString
        insecure.check(typed) { server in
            guard server != typed, let secure = URL(string: server) else {
                Task { await lookUp((parsed.server, parsed.token)) }
                return
            }
            // 「https で接続」: the link in the field says https too.
            link = link.trimmingCharacters(in: .whitespacesAndNewlines).replacingOccurrences(of: "^http:", with: "https:", options: [.regularExpression, .caseInsensitive])
            Task { await lookUp((secure, parsed.token)) }
        }
    }

    private func lookUp(_ parsed: (server: URL, token: String)) async {
        busy = true
        error = nil
        do {
            let found = try await controller.previewInvite(server: parsed.server, token: parsed.token)
            authMethods = found.methods?.google == true ? await controller.authMethods(server: parsed.server) : nil
            preview = found
            target = parsed
            way = (found.methods?.google == true || found.methods?.apple == true) ? .choose : .password
        } catch {
            self.error = Invite.errorText(error) ?? controller.describe(error)
        }
        busy = false
    }

    /// Google's or Apple's sheet against the invite's server (a claim), then whose account it is.
    private func prove(_ provider: ExternalProvider) async {
        guard let target else { return }
        error = nil
        externalBusy = provider
        defer { externalBusy = nil }
        switch await controller.claim(provider, server: target.server, appleShown: offersApple) {
        case .claim(let claim):
            do {
                let info = try await controller.ticketInfo(server: target.server, claim: claim)
                if !recovery, displayName.trimmingCharacters(in: .whitespaces).isEmpty, let name = info.name { displayName = name }
                way = .external(claim, info)
            } catch {
                self.error = controller.describe(error)
            }
        case .cancelled:
            break
        case .failed(let text):
            error = text
        }
    }

    /// Joins (or recovers) with the password typed, or the claim. A claim is spent by this call whatever it answers, so
    /// a failure goes back to the choice (the name typed stays).
    private func submit(sso: ExternalClaim?) async {
        guard let target else { return }
        busy = true
        error = nil
        let failure: String?
        if recovery {
            failure = await controller.recoverWithInvite(server: target.server, token: target.token, password: sso == nil ? password : nil, sso: sso)
        } else {
            failure = await controller.acceptInvite(server: target.server, token: target.token, username: username,
                                                    displayName: displayName.trimmingCharacters(in: .whitespaces),
                                                    password: sso == nil ? password : nil, sso: sso)
        }
        busy = false
        guard let failure else { return }
        error = failure
        if sso != nil { way = .choose }
    }

    private func choose() {
        error = nil
        way = externalOffered ? .choose : .password
    }

    private func reset() {
        target = nil
        preview = nil
        authMethods = nil
        way = .choose
        error = nil
    }
}
