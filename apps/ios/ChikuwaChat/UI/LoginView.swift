import SwiftUI

/// Signing in (WORKSPACES.md §5.1): the first workspace, another one (`add`: cancel returns to the one on screen),
/// or back into a workspace whose session ended (`relogin`, with the way to the others).
struct LoginView: View {
    /// The server field's example (a placeholder, never a value).
    static let serverExample = "https://chat.example.com"
    enum Mode {
        case initial
        case add
        case relogin(Workspace)
    }

    @Bindable var controller: AppController
    var mode: Mode = .initial
    /// add: close the sheet (cancelled, or signed in).
    var onClose: () -> Void = {}
    /// Tests: a server's Google button (nil: none), without asking it (else GET /auth/methods).
    var offersGoogle: ((String) async -> GoogleButtonText?)? = nil
    /// Tests (M216): a server's Apple and Google buttons, without asking it.
    var offersMethods: ((String) async -> LoginMethods?)? = nil

    @State private var server = ""
    /// M48 / M216: each server asked → its Apple and Google buttons (GET /auth/methods); a nil value: asked, and it
    /// offers neither (or did not answer).
    @State private var methodsByServer: [String: LoginMethods?] = [:]
    /// The Apple or Google sign-in under way.
    @State private var externalBusy: ExternalProvider?
    private var googleBusy: Bool { externalBusy != nil }
    @State private var username = ""
    @State private var password = ""
    @State private var totpCode = ""
    @State private var needsCode = false
    @State private var error: String?
    @State private var busy = false
    @State private var prepared = false
    @State private var adding = false
    @State private var forgetting = false
    /// M190: plain HTTP to a server on the internet is confirmed first.
    @State private var insecure = InsecureServerPrompt()

    private var relogin: Workspace? {
        if case .relogin(let workspace) = mode { return workspace }
        return nil
    }

    private var isAdding: Bool {
        if case .add = mode { return true }
        return false
    }

    private var title: String {
        switch mode {
        case .initial: return "Taylis"
        case .add: return tr("ワークスペースを追加")
        case .relogin(let workspace): return workspace.name
        }
    }

    /// The form's own message; before any attempt, what the app said (a failed restore at startup).
    private var message: String? { error ?? (isAdding ? nil : controller.error) }

    var body: some View {
        NavigationStack {
            Form {
                if let workspace = relogin {
                    Section {
                        HStack(spacing: 12) {
                            WorkspaceTile(workspace: workspace, size: 44)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(workspace.name).font(.headline)
                                Text(workspace.host).font(.footnote).foregroundStyle(.secondary)
                            }
                        }
                    } footer: {
                        if workspace.signedOut == true { Text("このワークスペースからサインアウトされました。もう一度ログインしてください。") }
                    }
                } else {
                    Section {
                        // A String, not a LocalizedStringKey: the key's Markdown drew the example as a blue link, which
                        // read as a filled-in address (App Review, 2026-11-21).
                        TextField(Self.serverExample, text: $server)
                            .keyboardType(.URL).textContentType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                    } header: {
                        Text("サーバ")
                    } footer: {
                        if isAdding {
                            Text("別の Taylis サーバにログインします。https:// は省略できます。")
                        } else {
                            Text("研究室の管理者から伝えられたサーバのアドレスを入力します。https:// は省略できます。")
                        }
                    }
                }
                // M216 (SIGN_IN.md §9.1): a server with Sign in with Apple (it takes personal Google accounts): Apple, then
                // Google, the same size, before the password.
                if let methods, methods.apple {
                    Section { externalSection(methods, divider: .below) }
                }
                Section("アカウント") {
                    TextField("ユーザー名", text: $username)
                        .textContentType(.username).textInputAutocapitalization(.never).autocorrectionDisabled()
                    SecureField("パスワード", text: $password).textContentType(.password)
                }
                if needsCode {
                    Section("2 要素認証") {
                        TextField("認証アプリの 6 桁のコード（または回復コード）", text: $totpCode)
                            .keyboardType(.asciiCapable).textContentType(.oneTimeCode).textInputAutocapitalization(.never).autocorrectionDisabled()
                    }
                }
                if let message {
                    Section { Text(message).foregroundStyle(.red) }
                }
                Section {
                    Button {
                        submit()
                    } label: {
                        if busy { ProgressView() } else { Text(needsCode ? "コードを確認してログイン" : "ログイン") }
                    }
                    .disabled(busy || googleBusy || (relogin == nil && server.trimmingCharacters(in: .whitespaces).isEmpty) || username.isEmpty || password.isEmpty
                              || (needsCode && totpCode.trimmingCharacters(in: .whitespaces).isEmpty))
                }
                if let methods, !methods.apple, methods.google != nil {
                    Section { externalSection(methods, divider: .above) }
                }
                if relogin == nil {
                    Section {
                        NavigationLink("招待リンクをお持ちの方はこちら") { InviteView(controller: controller) }
                            .font(.footnote)
                    }
                }
                if let workspace = relogin {
                    let others = controller.workspaces.filter { $0.serverUrl != workspace.serverUrl }
                    if !others.isEmpty {
                        Section("ほかのワークスペース") {
                            ForEach(others) { other in
                                Button { Task { await controller.switchTo(other.serverUrl) } } label: { WorkspaceRow(workspace: other, active: false) }
                                    .foregroundStyle(.primary)
                            }
                        }
                    }
                    Section {
                        Button("ワークスペースを追加", systemImage: "plus") { adding = true }
                        Button("このワークスペースを一覧から外す", systemImage: "minus.circle", role: .destructive) { forgetting = true }
                    }
                }
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(isAdding ? .inline : .automatic)
            .toolbar {
                if isAdding { ToolbarItem(placement: .cancellationAction) { Button("キャンセル") { onClose() } } }
            }
            .onAppear(perform: prepare)
            .task(id: methodsServer) { await loadMethods() }
            .sheet(isPresented: $adding) { LoginView(controller: controller, mode: .add) { adding = false } }
            .insecureServerAlert(insecure)
            .alert("このワークスペースを一覧から外しますか？", isPresented: $forgetting) {
                Button("一覧から外す", role: .destructive) {
                    if let workspace = relogin { Task { await controller.signOutWorkspace(workspace.serverUrl) } }
                }
                Button("キャンセル", role: .cancel) {}
            } message: {
                Text("この端末からこのワークスペースの記録を消します。サーバ上のデータは消えません。")
            }
        }
    }

    enum DividerPlace { case above, below }

    /// The external sign-ins with 「または」 between them and the password form (M48, SSO.md §6; M216, SIGN_IN.md §9.1):
    /// under the password for the organisation's Google only (「<domain> のアカウントでログイン」 with a neutral building
    /// mark, guideline 4.8's organisation login); above it, Apple over Google the same size, where Apple is offered.
    private func externalSection(_ methods: LoginMethods, divider: DividerPlace) -> some View {
        VStack(spacing: 14) {
            if divider == .above { orDivider }
            if methods.apple {
                AppleSignInButton(kind: .signIn) { signInWithApple() }
                    .disabled(busy || googleBusy || methodsServer.isEmpty)
            }
            if let google = methods.google {
                GoogleSignInButton(text: google, busy: externalBusy == .google) { signInWithGoogle() }
                    .disabled(busy || googleBusy || methodsServer.isEmpty)
            }
            if divider == .below { orDivider }
        }
        .listRowBackground(Color.clear)
        .listRowInsets(EdgeInsets())
    }

    private var orDivider: some View {
        HStack(spacing: 12) {
            VStack { Divider() }
            Text("または").font(.footnote).foregroundStyle(.secondary)
            VStack { Divider() }
        }
        .accessibilityHidden(true)
    }

    /// The server whose sign-in methods the form shows: the one signed back in to, else the one typed.
    private var methodsServer: String { relogin?.serverUrl ?? server.trimmingCharacters(in: .whitespaces) }

    private var methods: LoginMethods? {
        guard let found = methodsByServer[methodsServer] ?? nil, !found.isEmpty else { return nil }
        return found
    }

    /// GET /auth/methods of the server in the form, again when the address changes (after a pause in typing). A server
    /// without the endpoint (before M48), or no answer, leaves the buttons out.
    private func loadMethods() async {
        let target = methodsServer
        guard !target.isEmpty, methodsByServer[target] == nil else { return }
        if !methodsByServer.isEmpty { // typed after the first answer
            try? await Task.sleep(nanoseconds: 600_000_000)
            if Task.isCancelled { return }
        }
        let offered: LoginMethods?
        if let offersMethods {
            offered = await offersMethods(target)
        } else if let offersGoogle {
            offered = await offersGoogle(target).map { LoginMethods(google: $0) }
        } else {
            offered = await controller.loginMethods(server: target)
        }
        methodsByServer.updateValue(offered, forKey: target) // a nil answer is kept too (asked, none offered)
    }

    private func signInWithGoogle() {
        insecure.check(methodsServer) { target in Task { await signInWithExternal(.google, target) } }
    }

    /// M216: 「Appleでサインイン」.
    private func signInWithApple() {
        insecure.check(methodsServer) { target in Task { await signInWithExternal(.apple, target) } }
    }

    private func signInWithExternal(_ provider: ExternalProvider, _ target: String) async {
        let appleShown = methods?.apple == true // what the form shows now (before the https address replaces the typed one)
        show(target)
        externalBusy = provider
        defer { externalBusy = nil }
        let outcome = provider == .apple
            ? await controller.signInWithApple(server: target, adding: isAdding)
            : await controller.signInWithGoogle(server: target, adding: isAdding, appleShown: appleShown)
        switch outcome {
        case nil:
            break // the sheet was closed: nothing to say
        case .signedIn, .switched:
            error = nil
            onClose()
        case .needsCode:
            break // not asked after Google sign-in (SSO.md §4)
        case .failed(let text):
            error = text
        }
    }

    private func prepare() {
        guard !prepared else { return }
        prepared = true
        switch mode {
        case .initial:
            server = controller.loginServer
            username = controller.loginUsername
        case .add:
            break
        case .relogin(let workspace):
            username = workspace.signInName
        }
    }

    private func submit() {
        let typed = relogin?.serverUrl ?? server
        // M190: the code step of the same sign-in (the password went already) is not asked again.
        if needsCode {
            Task { await submit(typed) }
        } else {
            insecure.check(typed) { target in Task { await submit(target) } }
        }
    }

    /// 「https で接続」: the field shows the address signed in to.
    private func show(_ target: String) {
        if relogin == nil, target != server, target != methodsServer { server = target }
    }

    private func submit(_ target: String) async {
        show(target)
        busy = true
        defer { busy = false }
        let code = needsCode ? totpCode : nil
        let outcome = await controller.signIn(server: target, username: username.trimmingCharacters(in: .whitespaces),
                                              password: password, totpCode: code, adding: isAdding)
        switch outcome {
        case .signedIn, .switched:
            error = nil
            onClose()
        case .needsCode(let text):
            needsCode = true
            error = text
        case .failed(let text):
            error = text
        }
    }
}
