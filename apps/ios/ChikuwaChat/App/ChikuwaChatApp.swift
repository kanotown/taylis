import SwiftUI

@main
struct ChikuwaChatApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @State private var controller = AppController()
    @Environment(\.scenePhase) private var scenePhase

    init() { KeyboardBehavior.watch() }

    var body: some Scene {
        WindowGroup {
            RootView(controller: controller)
                .task { await controller.boot() }
                // The 在室状況 widget's tap (chikuwachat://attendance?server=…, AppController+Widget.swift).
                .onOpenURL { url in controller.openWidgetLink(url) }
                .onChange(of: scenePhase) { _, phase in
                    if phase == .active { controller.didBecomeActive() }
                    if phase == .background { controller.didEnterBackground() }
                }
        }
        // A hardware keyboard's shortcuts (MOBILE_UI.md §13): held ⌘ lists them on an iPad; MainView acts on them.
        .commands {
            // ⌃⌘S shows / hides the split's sidebar (MOBILE_UI.md §13.3); without it iPadOS has no such shortcut.
            SidebarCommands()
            CommandMenu("移動") {
                Button("移動・検索") { KeyCommand.jump.post() }.keyboardShortcut("k", modifiers: .command)
                Button("新しいメッセージ") { KeyCommand.compose.post() }.keyboardShortcut("n", modifiers: .command)
                Button("メッセージを検索") { KeyCommand.search.post() }.keyboardShortcut("f", modifiers: [.command, .shift])
                Button("戻る") { KeyCommand.back.post() }.keyboardShortcut("[", modifiers: .command)
                Button("スレッドを閉じる") { KeyCommand.closeThread.post() }.keyboardShortcut("w", modifiers: .command)
            }
        }
    }
}

struct RootView: View {
    @Bindable var controller: AppController
    /// M40: 端末に合わせる / ライト / ダーク (自分 → 表示), for every screen of the app on this device.
    @AppStorage(AppTheme.storageKey) private var theme: AppTheme = .system
    /// The look in effect (the setting or the device's): text emoji pills are drawn for it (M100), while the scene is
    /// active (`AppController.appearanceChanged`: the app-switcher snapshot flips it in the background).
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.scenePhase) private var scenePhase

    /// The UI language (自分 → 表示 → 言語): a change rebuilds the screen in it.
    private var language = UILanguage.shared
    /// 「テーマの色」 and 「ダークを真っ黒にする」 (MOBILE_UI.md §27.2): the workspace on screen's palette, at once on a
    /// switch (the iPad's sidebar and the workspace switcher too).
    private var themeSettings = ThemeSettings.shared
    private var palette: AppPalette { themeSettings.choices.resolve(controller.activeServerUrl) }

    var body: some View {
        screen.preferredColorScheme(theme.colorScheme)
            // `.tint` for the controls, the accent colour for `Color.accentColor` (links, icons, marks): both the palette's.
            .tint(palette.accent)
            .accentColor(palette.accent)
            .environment(\.themeColors, ThemeColors(palette: palette))
            .background(WindowThemer(palette: palette, black: themeSettings.black))
            .environment(\.locale, language.locale)
            .id(language.effective)
            .onChange(of: colorScheme, initial: true) { reportAppearance() }
            .onChange(of: scenePhase) { reportAppearance() }
            // The server's `locale` (chosen on another of my devices) is adopted; a change made in the iOS Settings is
            // sent to it (AppController.syncLanguage).
            .onChange(of: controller.store.me?.locale, initial: true) { _, setting in controller.languageSettingChanged(setting) }
            // M216 (docs/SIGN_IN.md §6.4, §6.5): what to read after the screen changed under it.
            .alert(controller.signInNotice?.title ?? "", isPresented: Binding(get: { controller.signInNotice != nil },
                                                                          set: { if !$0 { controller.signInNotice = nil } }),
                   presenting: controller.signInNotice) { _ in
                Button("OK", role: .cancel) { controller.signInNotice = nil }
            } message: { notice in
                Text(notice.message)
            }
    }

    private func reportAppearance() {
        controller.appearanceChanged(dark: colorScheme == .dark, active: scenePhase == .active)
    }

    @ViewBuilder
    private var screen: some View {
        switch controller.screen {
        case .boot:
            ProgressView("起動中…")
        case .login:
            // A workspace whose session ended signs back in with its server and account filled in (M16c).
            LoginView(controller: controller, mode: controller.activeWorkspace.map { .relogin($0) } ?? .initial)
                .id(controller.activeServerUrl ?? "")
        case .changePassword:
            ChangePasswordView(controller: controller)
        case .main:
            // Keyed by workspace: switching starts from its own open conversation, sheets and drafts (M16c).
            MainView(controller: controller)
                .id(controller.activeServerUrl ?? "")
        }
    }
}
