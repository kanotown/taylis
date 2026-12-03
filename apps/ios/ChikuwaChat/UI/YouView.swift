import PhotosUI
import SwiftUI
import UserNotifications

/// The screens under the 自分 tab (M40, MOBILE_UI.md §6.5).
enum YouRoute: Hashable {
    case status, pause, quietHours, notifications, appearance, language, profile, account, password, workspaces, admin
}

/// M40: the 自分 tab as one list of rows that open screens — who I am, my status, the pause and the quiet hours at the
/// top, then 通知 / 表示 / プロフィールを編集 / アカウント / ワークスペース, and ログアウト at the end. The same screens
/// in a sheet (with 閉じる) where the settings are not a tab.
struct YouView: View {
    @Bindable var controller: AppController
    @Binding var path: [YouRoute]
    /// A sheet's 閉じる; nil on the tab.
    var onClose: (() -> Void)? = nil
    /// The 在室状況 pill's 「在室状況を開く」 (PRESENCE.md §9.1); nil: no pill.
    var onOpenAttendance: (() -> Void)? = nil
    @AppStorage(AppTheme.storageKey) private var theme: AppTheme = .system
    @State private var confirmLogout = false
    @State private var reportingProblem = false
    /// PRESENCE.md §11.7: the quick status menu from my picture at the top.
    @State private var myStatusShown = false

    private var me: UserMe? { controller.store.me ?? controller.me }
    private var mePublic: UserPublic? { me.map { controller.store.users[$0.id] ?? $0.asPublic } }
    /// 「ダーク · 藍」: the look and the palette of the workspace on screen.
    private var appearanceValue: String {
        "\(theme.label) · \(ThemeSettings.shared.choices.resolve(controller.activeServerUrl).label)"
    }
    private var logoutTitle: String {
        controller.workspaces.count > 1 ? tr("\(controller.workspaceName) からログアウト") : tr("ログアウト")
    }

    var body: some View {
        NavigationStack(path: $path) {
            List {
                if let me {
                    Section {
                        header(me)
                        NavigationLink(value: YouRoute.status) { statusRow }
                    }
                }
                Section {
                    NavigationLink(value: YouRoute.pause) {
                        YouRow(title: tr("通知を一時停止"), symbol: "bell.slash", value: DND.pauseSummary(mePublic?.dndUntil))
                    }
                    NavigationLink(value: YouRoute.quietHours) {
                        YouRow(title: tr("おやすみ時間"), symbol: "moon", value: DND.quietSummary(mePublic?.quietHours))
                    }
                }
                Section {
                    NavigationLink(value: YouRoute.notifications) { YouRow(title: tr("通知"), symbol: "bell") }
                    NavigationLink(value: YouRoute.appearance) { YouRow(title: tr("表示"), symbol: "circle.lefthalf.filled", value: appearanceValue) }
                    NavigationLink(value: YouRoute.profile) { YouRow(title: tr("プロフィールを編集"), symbol: "person.crop.circle") }
                    NavigationLink(value: YouRoute.account) { YouRow(title: tr("アカウント"), symbol: "lock") }
                    NavigationLink(value: YouRoute.workspaces) { YouRow(title: tr("ワークスペース"), symbol: "square.stack", value: controller.workspaceName) }
                    // M142: managers (「運営」) have a part of 管理 too (docs/ROLES.md §8).
                    if controller.store.me?.role == "admin" || controller.store.me?.role == "manager" {
                        NavigationLink(value: YouRoute.admin) { YouRow(title: tr("管理"), symbol: "shield") }
                    }
                }
                // M119 (MODERATION.md §3.1): always here, guests included (Google Play's child safety standards).
                Section {
                    Button { reportingProblem = true } label: {
                        YouRow(title: tr("問題を報告・ご意見"), symbol: "exclamationmark.bubble").foregroundStyle(Color.primary)
                    }
                }
                Section {
                    Button(logoutTitle, role: .destructive) { confirmLogout = true }
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            .navigationTitle(onClose == nil ? "自分" : "設定")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if let onClose { ToolbarItem(placement: .confirmationAction) { Button("閉じる", action: onClose) } }
                // PRESENCE.md §9.1: my 在室状況 pill at the top (while the board is on for me).
                if let onOpenAttendance,
                   AttendanceRules.pillVisible(board: controller.store.attendance, role: controller.store.me?.role ?? controller.me?.role) {
                    if #available(iOS 26.0, *) {
                        ToolbarItem(placement: onClose == nil ? .topBarTrailing : .topBarLeading) {
                            AttendancePill(controller: controller, onOpenBoard: onOpenAttendance)
                        }
                        .sharedBackgroundVisibility(.hidden)
                    } else {
                        ToolbarItem(placement: onClose == nil ? .topBarTrailing : .topBarLeading) {
                            AttendancePill(controller: controller, onOpenBoard: onOpenAttendance)
                        }
                    }
                }
            }
            .navigationDestination(for: YouRoute.self) { route in destination(route) }
            .sheet(isPresented: $reportingProblem) { ReportProblemSheet(controller: controller) }
            .myStatusSheet(isPresented: $myStatusShown, controller: controller, showsSettings: false, showsAttendanceBoard: onOpenAttendance != nil) { destination in
                switch destination {
                case .setStatus: path = [.status]
                case .editProfile: path = [.profile]
                case .settings: path = []
                case .attendanceBoard: onOpenAttendance?()
                }
            }
            .alert("ログアウトしますか？", isPresented: $confirmLogout) {
                Button("キャンセル", role: .cancel) {}
                Button("ログアウト", role: .destructive) { Task { await controller.logout() } }
            } message: {
                Text("この端末に保存した \(controller.workspaceName) のメッセージと下書きを消します。サーバ上のデータは消えません。")
            }
        }
    }

    private func header(_ me: UserMe) -> some View {
        let user = mePublic
        // The roster label is the title too (LAB.md 「肩書と名簿」).
        let title = Roster.displayTitle(user?.title ?? me.title, controller.store.roster[me.id])
        let subtitle = "@\(user?.username ?? me.username)" + (title.map { " · \($0)" } ?? "")
        let current = controller.store.currentMe ?? me
        return HStack(spacing: 14) {
            // PRESENCE.md §11.7: my picture opens the quick status menu.
            Button { myStatusShown = true } label: {
                AvatarView(id: me.id, name: me.displayName, size: 64, presence: controller.store.presenceOf(me.id), showOffline: true)
            }
            .buttonStyle(.borderless)
            .accessibilityLabel(tr("自分のステータスを変える（\(PresenceRules.myLine(current))）"))
            VStack(alignment: .leading, spacing: 3) {
                Text(me.displayName).font(.title3.bold()).lineLimit(2)
                Text(subtitle).font(.subheadline).foregroundStyle(.secondary).lineLimit(2)
                Text(PresenceRules.myLine(current)).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
            }
            .accessibilityElement(children: .combine)
            Spacer(minLength: 0)
        }
        .padding(.vertical, 4)
    }

    /// 「ステータスを更新」, showing the status I have.
    private var statusRow: some View {
        let status = activeStatus(mePublic)
        return HStack(spacing: 12) {
            if let status, !status.emoji.isEmpty {
                StatusGlyph(controller: controller, emoji: status.emoji, size: 24).font(.title3).frame(width: 28)
            } else {
                Image(systemName: "face.smiling").font(.title3).foregroundStyle(Color.accentColor).frame(width: 28)
            }
            VStack(alignment: .leading, spacing: 2) {
                if let status, !status.text.isEmpty {
                    Text(status.text)
                    if let label = expiryLabel(mePublic?.statusExpiresAt) { Text(label).font(.caption).foregroundStyle(.secondary) }
                } else {
                    Text("ステータスを更新").foregroundStyle(status == nil ? .secondary : .primary)
                }
            }
        }
        .accessibilityLabel(status.map { "ステータス：\($0.emoji) \($0.text)" } ?? "ステータスを更新")
    }

    @ViewBuilder
    private func destination(_ route: YouRoute) -> some View {
        switch route {
        case .status: StatusEditorView(controller: controller, pushed: true)
        case .pause: PauseNotificationsView(controller: controller)
        case .quietHours: QuietHoursView(controller: controller)
        case .notifications: NotificationSettingsView(controller: controller)
        case .appearance: AppearanceView(controller: controller)
        case .language: LanguageSettingsView(controller: controller)
        case .profile: ProfileEditView(controller: controller)
        case .account: AccountView(controller: controller)
        case .password: PasswordChangeView(controller: controller)
        case .workspaces:
            WorkspaceListView(controller: controller) { onClose?() }
                .navigationTitle("ワークスペース")
                .navigationBarTitleDisplayMode(.inline)
        case .admin:
            AdminInfoView(serverUrl: controller.activeServerUrl)
        }
    }
}

/// A row of the 自分 list: icon, title, and the current value on the right.
struct YouRow: View {
    let title: String
    let symbol: String
    var value: String? = nil

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: symbol).foregroundStyle(Color.accentColor).frame(width: 28)
            Text(title)
            Spacer(minLength: 8)
            if let value { Text(value).foregroundStyle(.secondary).lineLimit(1) }
        }
    }
}

// MARK: - 通知を一時停止

/// 30 分 / 1 時間 / 2 時間 / 明日 8:00 / 日時を指定, and 再開 while paused (`dnd_until`). A choice applies at once.
struct PauseNotificationsView: View {
    @Bindable var controller: AppController
    @Environment(\.dismiss) private var dismiss
    @State private var busy = false
    @State private var picking = false
    @State private var custom = Date().addingTimeInterval(3600)

    private var dndUntil: String? {
        guard let me = controller.store.me else { return nil }
        return (controller.store.users[me.id] ?? me.asPublic).dndUntil
    }
    private var paused: Bool { DND.paused(dndUntil) }

    var body: some View {
        Form {
            Section {
                LabeledContent("今の状態", value: !paused ? tr("オフ")
                    : PresenceRules.isIndefinite(dndUntil) ? tr("解除するまで止めています") : tr("\(DND.pauseSummary(dndUntil))止めています"))
            } footer: {
                Text("止めている間はプッシュ通知が届きません。メッセージと未読はそのまま届きます。")
            }
            Section("止める時間") {
                ForEach(DND.Pause.allCases) { pause in
                    Button(pause.label) { apply(.preset(pause)) }.disabled(busy)
                }
                Button("日時を指定") { withAnimation { picking.toggle() } }.disabled(busy)
                if picking {
                    DatePicker("終わり", selection: $custom, in: Date()..., displayedComponents: [.date, .hourAndMinute])
                    Button("この日時まで止める") { apply(.custom(custom)) }.disabled(busy || custom <= Date())
                }
            }
            if paused {
                Section {
                    Button("通知を再開") { apply(.resume) }.disabled(busy)
                }
            }
        }
        .navigationTitle("通知を一時停止")
        .navigationBarTitleDisplayMode(.inline)
    }

    private func apply(_ choice: DND.PauseChoice) {
        Task {
            busy = true
            if await controller.updateProfile(dndUntil: .some(DND.dndUntil(choice))) { dismiss() }
            busy = false
        }
    }
}

// MARK: - おやすみ時間

/// The daily quiet hours (M12c): on or off, start, end, days, in this device's time zone; saved with 保存.
struct QuietHoursView: View {
    @Bindable var controller: AppController
    @Environment(\.dismiss) private var dismiss
    @State private var on = false
    @State private var start = Date()
    @State private var end = Date()
    @State private var days: Set<Int> = Set(0..<7)
    @State private var loaded = false
    @State private var busy = false

    private var existing: QuietHours? {
        guard let me = controller.store.me else { return nil }
        return (controller.store.users[me.id] ?? me.asPublic).quietHours
    }
    private var draft: QuietHours? {
        guard on else { return nil }
        let calendar = Calendar.current
        let from = calendar.component(.hour, from: start) * 60 + calendar.component(.minute, from: start)
        let to = calendar.component(.hour, from: end) * 60 + calendar.component(.minute, from: end)
        return QuietHours(start: DND.hhmm(from), end: DND.hhmm(to), days: days.sorted(), tz: TimeZone.current.identifier)
    }
    private var changed: Bool {
        if on != (existing != nil) { return true }
        guard let draft, let existing else { return false }
        return draft.start != existing.start || draft.end != existing.end || Set(draft.days) != Set(existing.days) || draft.tz != existing.tz
    }

    var body: some View {
        Form {
            Section {
                Toggle("おやすみ時間", isOn: $on)
            } footer: {
                Text("毎日この時間帯は通知を止めます。日付をまたぐ時間帯は、始まる日の曜日で数えます。")
            }
            if on {
                Section {
                    DatePicker("開始", selection: $start, displayedComponents: .hourAndMinute)
                    DatePicker("終了", selection: $end, displayedComponents: .hourAndMinute)
                }
                Section {
                    HStack(spacing: 6) {
                        ForEach(0..<7, id: \.self) { day in
                            Button(DND.dayLabels[day]) {
                                if days.contains(day) { days.remove(day) } else { days.insert(day) }
                            }
                            .buttonStyle(.bordered).controlSize(.small)
                            .tint(days.contains(day) ? .accentColor : .secondary)
                            .accessibilityAddTraits(days.contains(day) ? .isSelected : [])
                        }
                    }
                } header: {
                    Text("曜日")
                } footer: {
                    Text("タイムゾーン：\(TimeZone.current.identifier)")
                }
            }
        }
        .navigationTitle("おやすみ時間")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button("保存") {
                    Task {
                        busy = true
                        if await controller.updateProfile(quietHours: .some(draft)) { dismiss() }
                        busy = false
                    }
                }
                .disabled(busy || !changed || (on && days.isEmpty))
            }
        }
        .onAppear(perform: load)
    }

    private func load() {
        guard !loaded else { return }
        loaded = true
        let calendar = Calendar.current
        func time(_ minutes: Int) -> Date { calendar.date(bySettingHour: minutes / 60, minute: minutes % 60, second: 0, of: Date()) ?? Date() }
        if let hours = existing {
            on = true
            start = time(DND.minutes(hours.start))
            end = time(DND.minutes(hours.end))
            days = Set(hours.days.isEmpty ? Array(0..<7) : hours.days)
        } else {
            start = time(22 * 60)
            end = time(7 * 60)
        }
    }
}

// MARK: - 通知

/// What notifies me (M35), reaction banners (M39), keywords (M12g), and whether iOS lets this app notify at all.
struct NotificationSettingsView: View {
    @Bindable var controller: AppController
    @Environment(\.scenePhase) private var scenePhase
    @State private var keywords = ""
    @State private var saved = false
    @State private var busy = false
    @State private var permission: UNAuthorizationStatus?

    private var me: UserMe? { controller.store.me ?? controller.me }
    private var parsedKeywords: [String] {
        Array(keywords.split(whereSeparator: { $0 == "," || $0 == "、" || $0 == "\n" }).map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }.prefix(20))  // i18n-ignore
    }
    private var keywordsChanged: Bool { parsedKeywords != (me?.notifyKeywords ?? []) }

    var body: some View {
        Form {
            // M35: what conversations without a level of their own notify me of (pushes only, not unread).
            Section {
                Picker("通知するもの", selection: Binding(get: { me?.overallNotification ?? "mentions" }, set: { value in
                    Task { _ = await controller.updateProfile(notificationDefault: value) }
                })) {
                    Text(NotificationRules.overallLabel("all")).tag("all")
                    Text(NotificationRules.overallLabel("mentions")).tag("mentions")
                    Text(NotificationRules.overallLabel("none")).tag("none")
                }
            } footer: {
                Text("チャンネルごとの設定が優先されます。DM は「なし」以外なら常に通知されます。")
            }
            // 2026-10-30 (PUSH_NOTIFICATIONS.md §4): someone else's times without a level of its own notifies of every
            // post, and counts as unread (SYNC_PROTOCOL.md §10.5); a server without the setting leaves it out.
            if let timesDefault = me?.timesNotificationDefault {
                Section {
                    Toggle("他の人の Times もすべて通知", isOn: Binding(get: { timesDefault == "all" }, set: { on in
                        Task { _ = await controller.updateProfile(timesNotificationDefault: on ? "all" : "mentions") }
                    }))
                } footer: {
                    Text("他の人の Times も、新しい投稿ごとに通知する（オフのときはメンションだけ）。未読も太字で数える。Times ごとに決めた通知が優先される。古いアプリ（Desktop v0.1.83・iOS ビルド 136・Android 1.0.32 まで）には効かないため、各端末のアプリを更新する。")
                }
            }
            // M39: reactions to my messages as banners; a server before M39 has no such setting.
            if let notifyReactions = me?.notifyReactions {
                Section {
                    Toggle("リアクションのバナー", isOn: Binding(get: { notifyReactions }, set: { on in
                        Task { _ = await controller.updateProfile(notifyReactions: on) }
                    }))
                } footer: {
                    Text("オフでもアクティビティに表示されます")
                }
            }
            // M56 (TASKS.md §5): task assignments and due dates; a server before M55 has no tasks.
            if let notifyTasks = me?.notifyTasks {
                Section {
                    Toggle("タスク（割り当て・期限）", isOn: Binding(get: { notifyTasks }, set: { on in
                        Task { _ = await controller.updateProfile(notifyTasks: on) }
                    }))
                } footer: {
                    Text("担当に加えられたときと、担当のタスクの期限の日の朝 8 時に通知します")
                }
            }
            // M192 (PUSH_NOTIFICATIONS.md §18): one push summing up the mentions and DMs that quiet hours or a pause held
            // back, once it is over; a server before M192 has no such setting.
            if let notifyDigest = me?.notifyDigest {
                Section {
                    Toggle("止めていた間のメンションをまとめて通知", isOn: Binding(get: { notifyDigest }, set: { on in
                        Task { _ = await controller.updateProfile(notifyDigest: on) }
                    }))
                } footer: {
                    Text("おやすみ時間・一時停止のあとに 1 件にまとめて届きます")
                }
            }
            // M12g: words that notify me like a mention, edited as a comma-separated line.
            Section {
                TextField("例：リリース, 締切", text: $keywords, axis: .vertical)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                    .onChange(of: keywords) { _, _ in saved = false }
                HStack {
                    Button("キーワードを保存") {
                        Task {
                            busy = true
                            saved = await controller.updateProfile(notifyKeywords: parsedKeywords)
                            busy = false
                        }
                    }
                    .disabled(busy || !keywordsChanged)
                    if saved { Spacer(); Text("保存しました").font(.footnote).foregroundStyle(.secondary) }
                }
            } header: {
                Text("通知キーワード")
            } footer: {
                Text("コンマ区切りで 20 個まで。含むメッセージはメンションと同じように通知されます。")
            }
            Section {
                LabeledContent("この端末の通知", value: permissionLabel)
                if permission == .notDetermined {
                    Button("通知を許可する") {
                        PushCenter.shared.requestAuthorizationAndRegister()
                        Task { try? await Task.sleep(for: .seconds(1)); await refreshPermission() }
                    }
                } else {
                    Button("設定アプリで変更") {
                        if let url = URL(string: UIApplication.openNotificationSettingsURLString) { UIApplication.shared.open(url) }
                    }
                }
            } header: {
                Text("端末")
            } footer: {
                if permission == .denied {
                    Text("この端末では通知がオフになっています。届くようにするには、設定アプリで通知を許可してください。")
                }
            }
            // PUSH_NOTIFICATIONS.md §15: does a notification reach this phone and my other devices?
            TestNotificationSection(controller: controller, permissionDenied: permission == .denied)
        }
        .navigationTitle("通知")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { keywords = (me?.notifyKeywords ?? []).joined(separator: ", ") }
        .task { await refreshPermission() }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { Task { await refreshPermission() } } // back from the Settings app
        }
    }

    private var permissionLabel: String {
        guard let permission else { return tr("確認中…") }
        switch permission {
        case .authorized: return tr("許可されています")
        case .provisional: return tr("目立たない形で許可されています")
        case .ephemeral: return tr("一時的に許可されています")
        case .denied: return tr("オフになっています")
        case .notDetermined: return tr("まだ選んでいません")
        @unknown default: return tr("不明")
        }
    }

    private func refreshPermission() async {
        permission = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
    }
}

// MARK: - 表示

/// The 「テーマの色」 swatches: a circle of each palette's fill with a check on the chosen one, its name under the row.
struct PaletteSwatches: View {
    let selected: AppPalette
    let choose: (AppPalette) -> Void

    var body: some View {
        VStack(spacing: 8) {
            HStack(spacing: 0) {
                ForEach(AppPalette.allCases) { palette in
                    Button { choose(palette) } label: {
                        Circle()
                            .fill(palette.accentSolid)
                            .frame(width: 34, height: 34)
                            .overlay {
                                if palette == selected {
                                    Image(systemName: "checkmark").font(.footnote.weight(.bold)).foregroundStyle(.white)
                                }
                            }
                            .padding(3)
                            .overlay(Circle().strokeBorder(palette == selected ? palette.accent : Color.clear, lineWidth: 2))
                            .frame(maxWidth: .infinity)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(palette.label)
                    .accessibilityAddTraits(palette == selected ? .isSelected : [])
                }
            }
            Text(selected.label).font(.subheadline).foregroundStyle(.secondary)
                .frame(maxWidth: .infinity)
                .accessibilityHidden(true)
        }
        .padding(.vertical, 4)
    }
}

/// 端末に合わせる / ライト / ダーク, on this device only; the whole app follows it (RootView). M50: the long-press quick
/// reactions, for all my devices.
struct AppearanceView: View {
    @Bindable var controller: AppController
    @AppStorage(AppTheme.storageKey) private var theme: AppTheme = .system
    @Bindable private var themeSettings = ThemeSettings.shared
    @AppStorage(Timeline.groupingKey) private var grouping = false
    @AppStorage(SwipeNav.settingKey) private var swipeNavigation = true
    @AppStorage(EmojiUsage.recentKey) private var recentRaw = ""
    /// M153a / M153b (docs/WIKI.md §30.4, §30.6): the bundled 見たまま editor for Docs pages, on by default.
    @AppStorage(MobileEditorSettings.enabledKey) private var docsWysiwyg = MobileEditorSettings.enabledByDefault
    /// The slot whose emoji the picker is choosing.
    @State private var slot: Int?

    private var me: UserMe? { controller.store.me ?? controller.me }
    /// What the long-press sheet shows now: my choice, or the recent-first rule's six; a custom emoji deleted since it
    /// was chosen is skipped there and here (a slot changed then saves the row without it).
    private var quickRow: [String] {
        let store = controller.store
        return QuickReactions.shown(QuickReactions.row(chosen: me?.quickReactions.chosen, recent: recentRaw)) { store.customEmoji[$0] != nil }
    }

    var body: some View {
        Form {
            Section {
                NavigationLink(value: YouRoute.language) {
                    LabeledContent("言語", value: UILanguage.shared.choice?.nativeName ?? tr("端末に合わせる"))
                }
            }
            // M50: a server before M50 leaves `quick_reactions` out of UserMe; it could not keep the choice, so no section.
            themeAndMessages
            // M111: a server before M111 has no `nav_items`: no such row (the tiles stay the defaults).
            if me?.navItems.isSupported == true {
                Section {
                    NavigationLink("ホームのタイル") { HomeTilesSettingsView(controller: controller) }
                } footer: {
                    Text("ホームに並べるタイルとその順番。すべての端末で同じです。")
                }
            }
            if let setting = me?.quickReactions, setting.isSupported { quickReactionsSection(setting) }
        }
        .navigationTitle("表示")
        .navigationBarTitleDisplayMode(.inline)
        .sheet(isPresented: Binding(get: { slot != nil }, set: { if !$0 { slot = nil } })) {
            // As the reaction picker (custom emoji too since 2026-10-13, sent as `:name:`), but choosing is not using.
            let store = controller.store
            EmojiPickerView(custom: Array(store.customEmoji.values), images: store.emojiImages, animations: store.emojiAnimations,
                            onNeedImage: { controller.loadEmojiImage($0) }, packs: store.sortedEmojiPacks,
                            packTabs: store.packTabImages, onNeedPackTab: { controller.loadPackTab($0) }) { glyph in
                guard let index = slot else { return }
                let row = QuickReactions.replacing(quickRow, slot: index, with: glyph)
                Task { _ = await controller.setQuickReactions(row) }
            }
        }
    }

    private func quickReactionsSection(_ setting: QuickReactionsSetting) -> some View {
        let row = quickRow
        return Section {
            QuickReactionSlots(controller: controller, row: row) { slot = $0 }
                .padding(.vertical, 4)
            Button("元に戻す") { Task { _ = await controller.setQuickReactions(nil) } }
                .disabled(setting == .unset)
        } header: {
            Text("リアクションの候補")
        } footer: {
            Text(tr("長押しのメニューに並ぶ絵文字です。すべての端末で同じになります。") + (setting == .unset ? tr("選ぶまでは最近使った絵文字が先に並びます。") : ""))
        }
    }

    /// 「テーマの色」 (MOBILE_UI.md §27.2): the six palettes as swatches; with two or more workspaces, for this
    /// workspace only or for every workspace (the desktop's scope; this workspace's own choice wins over the common one).
    private var paletteSection: some View {
        let workspace = controller.activeServerUrl
        let choices = themeSettings.choices
        let current = choices.resolve(workspace)
        let scoped = controller.workspaces.count > 1 && workspace != nil
        return Section {
            if scoped {
                Picker("適用先", selection: Binding(get: { choices.scope(workspace) }, set: { scope in
                    // The colour on screen stays; it becomes this workspace's own, or every workspace's.
                    themeSettings.choose(current, scope: scope, workspace: workspace)
                })) {
                    ForEach(ThemeScope.allCases) { Text($0.label).tag($0) }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
            }
            PaletteSwatches(selected: current) { palette in
                themeSettings.choose(palette, scope: scoped ? choices.scope(workspace) : .all, workspace: workspace)
            }
        } header: {
            Text("テーマの色")
        } footer: {
            if scoped {
                Text(choices.scope(workspace) == .workspace
                     ? tr("\(controller.workspaceName) だけの色です。ワークスペースを切り替えると、それぞれの色になります。この端末だけの設定です。")
                     : tr("すべてのワークスペースで同じ色です（それぞれの色は消えます）。この端末だけの設定です。"))
            } else {
                Text("リンク・ボタン・選択中のタブなどの色です。この端末だけの設定です。")
            }
        }
    }

    @ViewBuilder
    private var themeAndMessages: some View {
        Section {
            Picker("テーマ", selection: $theme) {
                ForEach(AppTheme.allCases) { Text($0.label).tag($0) }
            }
            .pickerStyle(.inline)
            .labelsHidden()
            // MOBILE_UI.md §27.2: OLED black wherever dark is shown (the device's dark under 端末に合わせる too).
            Toggle("ダークを真っ黒にする", isOn: $themeSettings.black)
                .disabled(theme == .light)
        } header: {
            Text("テーマ")
        } footer: {
            Text("ダークのとき、シートや iPad の列の背景も黒にします（有機 EL の画面向け）。この端末だけの設定です。")
        }
        paletteSection
        // M47: this device only, off by default; open conversations and threads follow at once (they read it too).
        Section {
            Toggle("連続した投稿をまとめる", isOn: $grouping)
        } header: {
            Text("メッセージ")
        } footer: {
            Text("オフ：投稿ごとにアイコンと名前を表示します。オン：同じ人の続けての投稿をまとめます（チャンネル・DM・スレッド）。この端末だけの設定です。")
        }
        // Issue #1 (MOBILE_UI.md §5.1): the swipe from anywhere between a conversation and the list (the edge stays).
        Section {
            Toggle("スワイプで戻る・進む", isOn: $swipeNavigation)
        } header: {
            Text("操作")
        } footer: {
            Text("会話で右へスワイプすると一覧へ戻り、一覧で左へスワイプすると最後に開いていた会話へ進みます。この端末だけの設定です。")
        }
        // M153a / M153b (WIKI.md §30.4, §30.6): the 見たまま editor on the phone (on by default); a build without the bundle has no row.
        if MobileEditorBundle.isAvailable {
            Section {
                Toggle("ドキュメントの見たまま編集", isOn: $docsWysiwyg)
                    .accessibilityIdentifier("docs-wysiwyg-toggle")
            } header: {
                Text("ドキュメント")
            } footer: {
                Text("ページを Desktop / Web と同じ見たままの形で編集します。オフにすると Markdown で編集します（編集中の「見たまま | Markdown」でも切り替えられます）。この端末だけの設定です。")
            }
        }
    }
}

// MARK: - 言語

/// 端末に合わせる / 日本語 / English / 简体中文: the app's texts and what the server sends me (notifications, system
/// messages, error texts), the same on all my devices (`UserMe.locale`; AppController.setLanguage). The iOS Settings'
/// per-app language is the same setting (UILanguage).
struct LanguageSettingsView: View {
    @Bindable var controller: AppController
    private var language = UILanguage.shared

    init(controller: AppController) { self.controller = controller }

    var body: some View {
        Form {
            Section {
                Picker("言語", selection: Binding(get: { language.choice }, set: { controller.setLanguage($0) })) {
                    Text("端末に合わせる（\(language.deviceLanguage.nativeName)）").tag(AppLanguage?.none)
                    ForEach(AppLanguage.allCases) { Text(verbatim: $0.nativeName).tag(AppLanguage?.some($0)) }
                }
                .pickerStyle(.inline)
                .labelsHidden()
            } footer: {
                Text(controller.store.me?.locale.isSupported == true
                     ? "アプリの表示と、通知などサーバから届く文の言語です。すべての端末で同じになります。"
                     : "アプリの表示の言語です。この端末だけの設定です。")
            }
            Section {
                Button("iOS の設定で変更") {
                    if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
                }
            } footer: {
                Text("iOS の「設定」→「Taylis」→「言語」でも選べます。")
            }
        }
        .navigationTitle("言語")
        .navigationBarTitleDisplayMode(.inline)
    }
}

// MARK: - プロフィールを編集

/// Photo (M14a / M16g), username (M96, its own screen), display name, title, my own roster fields (M23), and hiding
/// my presence (L4).
struct ProfileEditView: View {
    @Bindable var controller: AppController
    @State private var displayName = ""
    @State private var title = ""
    // M23: my research topic and reading, when an administrator has put me on the lab roster (the rest of the line is
    // theirs). Trimmed and empty-as-nil, as the server stores them.
    @State private var topic = ""
    @State private var reading = ""
    @State private var saved = false
    @State private var busy = false
    @State private var avatarItem: PhotosPickerItem?
    // M16g: a picked photo loads (large ones take a moment), then its square is chosen in the crop screen.
    @State private var loadingPhoto = false
    @State private var cropping: PickedPhoto?
    /// The field being typed in: 保存 clears it, so the keyboard goes down with the save.
    @FocusState private var focus: Field?
    enum Field: Hashable { case displayName, title, topic, reading }

    private var me: UserMe? { controller.store.me ?? controller.me }
    private var rosterLine: LabProfileOut? { me.flatMap { controller.store.roster[$0.id] } }
    private static func cleaned(_ text: String) -> String? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }
    private var lineChanged: Bool {
        guard let line = rosterLine else { return false }
        return Self.cleaned(topic) != line.researchTopic || Self.cleaned(reading) != line.reading
    }
    private var trimmedName: String { displayName.trimmingCharacters(in: .whitespaces) }
    private var newTitle: String? { Self.cleaned(title) }
    private var changed: Bool {
        guard let me else { return false }
        return trimmedName != me.displayName || newTitle != me.title || lineChanged
    }

    var body: some View {
        Form {
            if let me {
                Section {
                    HStack {
                        Spacer()
                        AvatarView(id: me.id, name: me.displayName, size: 88)
                        Spacer()
                    }
                    .listRowBackground(Color.clear)
                    .accessibilityHidden(true)
                }
                Section {
                    PhotosPicker(selection: $avatarItem, matching: .images) {
                        if loadingPhoto {
                            HStack(spacing: 8) { ProgressView(); Text("写真を読み込んでいます…") }
                        } else {
                            Label("写真を選ぶ", systemImage: "photo")
                        }
                    }
                    .disabled(loadingPhoto)
                    if me.avatarUpdatedAt != nil {
                        Button("写真を削除", systemImage: "trash", role: .destructive) { Task { _ = await controller.deleteAvatar() } }
                    }
                }
                // M96: the username has its own screen (one request with its own refusals and the daily limit).
                Section {
                    NavigationLink {
                        UsernameEditView(controller: controller)
                    } label: {
                        LabeledContent("ユーザー名", value: "@\(controller.store.users[me.id]?.username ?? me.username)")
                    }
                } footer: {
                    Text("メンションの @名前 と、パスワードでのログインに使います。")
                }
                Section {
                    LabeledContent("表示名") {
                        TextField("必須", text: $displayName).multilineTextAlignment(.trailing)
                            .focused($focus, equals: .displayName)
                            .onChange(of: displayName) { _, _ in saved = false }
                    }
                    LabeledContent("肩書") {
                        TextField("例：研究室長 / TA（学年・職位は自動）", text: $title).multilineTextAlignment(.trailing)
                            .focused($focus, equals: .title)
                            .onChange(of: title) { _, _ in saved = false }
                    }
                    if rosterLine != nil {
                        // Labelled: a filled よみ alone ("たなか") would not say what it is. The server's limits
                        // (MyLabProfileUpdate): 200 and 80 characters.
                        LabeledContent("研究テーマ") {
                            TextField("任意", text: $topic).multilineTextAlignment(.trailing)
                                .focused($focus, equals: .topic)
                                .onChange(of: topic) { _, value in saved = false; if value.count > 200 { topic = String(value.prefix(200)) } }
                        }
                        LabeledContent("よみ") {
                            TextField("任意、名簿の並び順に使います", text: $reading).multilineTextAlignment(.trailing)
                                .focused($focus, equals: .reading)
                                .onChange(of: reading) { _, value in saved = false; if value.count > 80 { reading = String(value.prefix(80)) } }
                        }
                    }
                } footer: {
                    if saved { Text("保存しました") }
                }
                // L4 (M31): nobody else sees whether I am here.
                Section {
                    Toggle("在席を隠す", isOn: Binding(get: { controller.store.me?.presenceHidden ?? false }, set: { on in
                        Task { _ = await controller.updateProfile(presenceHidden: on) }
                    }))
                } footer: {
                    Text("ほかの人からは常にオフラインに見えます。")
                }
            }
        }
        .navigationTitle("プロフィールを編集")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button("保存") {
                    focus = nil // the keyboard goes down with the save
                    Task { await save() }
                }
                .disabled(busy || trimmedName.isEmpty || !changed)
            }
        }
        .onChange(of: avatarItem) { _, item in
            guard let item else { return }
            loadingPhoto = true
            Task {
                // Any photo the library holds (HEIC included), decoded small and upright for the crop screen;
                // what gets uploaded is the chosen square as a 512 px JPEG.
                let data = try? await item.loadTransferable(type: Data.self)
                let image = await Task.detached(priority: .userInitiated) { data.flatMap { ImageUpload.downsampled($0) } }.value
                if let image {
                    cropping = PickedPhoto(image: image)
                } else {
                    controller.error = ErrorMessages.byCode["avatar_not_image"] ?? ErrorMessages.unknown
                }
                loadingPhoto = false
                avatarItem = nil
            }
        }
        .fullScreenCover(item: $cropping) { photo in
            AvatarCropView(image: photo.image, onCancel: { cropping = nil }) { jpeg in
                cropping = nil
                Task { _ = await controller.uploadAvatar(data: jpeg, contentType: "image/jpeg") }
            }
        }
        .onAppear {
            displayName = me?.displayName ?? ""; title = me?.title ?? ""
            topic = rosterLine?.researchTopic ?? ""; reading = rosterLine?.reading ?? ""
        }
        .onChange(of: rosterLine) { old, new in
            // The line came with a later bootstrap or changed on another device: a field not edited here follows it,
            // so saving the rest of the profile never writes an old value back.
            if Self.cleaned(topic) == old?.researchTopic { topic = new?.researchTopic ?? "" }
            if Self.cleaned(reading) == old?.reading { reading = new?.reading ?? "" }
        }
    }

    private func save() async {
        guard let me else { return }
        busy = true
        var ok = true
        if trimmedName != me.displayName { ok = await controller.updateDisplayName(trimmedName) }
        if ok, newTitle != me.title { ok = await controller.updateProfile(title: .some(newTitle)) }
        if ok, lineChanged { ok = await controller.updateMyRosterLine(researchTopic: Self.cleaned(topic), reading: Self.cleaned(reading)) }
        saved = ok
        busy = false
    }
}

// MARK: - ユーザー名 (M96)

/// My username: typed lowercase, checked as typed (UsernameRules), sent with 「変更」; the server's refusal (taken,
/// reserved, 3 times in 24 hours) stays under the field. Done, it goes back to the profile.
struct UsernameEditView: View {
    @Bindable var controller: AppController
    @Environment(\.dismiss) private var dismiss
    @State private var value = ""
    @State private var serverError: String?
    @State private var busy = false
    @FocusState private var focused: Bool

    private var me: UserMe? { controller.store.me ?? controller.me }
    private var current: String { me.map { controller.store.users[$0.id]?.username ?? $0.username } ?? "" }
    private var name: String { UsernameRules.normalize(value) }
    private var changed: Bool { !current.isEmpty && name != current }
    private var problem: String? { changed ? UsernameRules.problem(value) : nil }
    private var message: String? { problem ?? serverError }

    var body: some View {
        Form {
            Section {
                HStack(spacing: 2) {
                    Text("@").foregroundStyle(.secondary)
                    TextField("ユーザー名", text: $value)
                        .textContentType(.username).textInputAutocapitalization(.never).autocorrectionDisabled()
                        .focused($focused)
                        .submitLabel(.done)
                        .onSubmit { Task { await save() } }
                        .onChange(of: value) { _, typed in
                            serverError = nil
                            let lower = typed.lowercased()
                            if lower != typed { value = lower }
                        }
                        .accessibilityIdentifier("username-field")
                }
            } header: {
                Text("3〜32 文字、a-z 0-9 . _ -")
            } footer: {
                VStack(alignment: .leading, spacing: 6) {
                    if let message {
                        Text(message).foregroundStyle(.red).accessibilityIdentifier("username-error")
                    }
                    Text(UsernameRules.hint(hasPassword: me?.passwordSet ?? true)
                         + (me?.role == "admin" ? "" : " " + UsernameRules.limitNote))
                }
            }
        }
        .navigationTitle("ユーザー名")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                if busy { ProgressView() } else {
                    Button("変更") { Task { await save() } }.disabled(!changed || problem != nil)
                }
            }
        }
        .onAppear { if value.isEmpty { value = current }; focused = true }
    }

    private func save() async {
        guard changed, problem == nil, !busy else { return }
        busy = true
        let error = await controller.renameMe(name)
        busy = false
        serverError = error
        if error == nil { dismiss() }
    }
}

// MARK: - アカウント

/// Password, two-factor authentication (M12i) and the devices signed in to my account (GET / DELETE /auth/sessions).
struct AccountView: View {
    @Environment(\.themeColors) private var themeColors
    @Bindable var controller: AppController
    @State private var totp: TotpStatusOut?
    @State private var totpSheet: TotpSheet?
    @State private var sessions: [SessionOut]?
    @State private var sessionsError: String?
    @State private var ending: SessionOut?
    @State private var deletingAccount = false

    /// M48: an account made by Google sign-in has no password, so neither its change nor 2FA (SSO.md §4).
    private var hasPassword: Bool { controller.me?.passwordSet ?? true }

    var body: some View {
        Form {
            if hasPassword { passwordSections }
            sessionsSection
            BlockedUsersSection(controller: controller)  // M104
            // M104 (MODERATION.md §2): deleting my account from inside the app (App Store 5.1.1(v), Google Play).
            Section {
                Button("アカウントを削除", systemImage: "person.crop.circle.badge.xmark", role: .destructive) { deletingAccount = true }
            } footer: {
                Text("すべての端末からログアウトし、プロフィールとログイン情報を消去します。投稿したメッセージは「退会したユーザー」として残ります。")
            }
        }
        .sheet(isPresented: $deletingAccount) { DeleteAccountView(controller: controller) }
        .navigationTitle("アカウント")
        .navigationBarTitleDisplayMode(.inline)
        .sheet(item: $totpSheet) { sheet in
            switch sheet {
            case .setup: TotpSetupView(controller: controller) { totpSheet = nil; Task { totp = await controller.totpStatus() } }
            case .disable: TotpDisableView(controller: controller) { totpSheet = nil; Task { totp = await controller.totpStatus() } }
            }
        }
        .alert(ending.map { "「\(SessionList.name($0))」をログアウトしますか？" } ?? "",
               isPresented: Binding(get: { ending != nil }, set: { if !$0 { ending = nil } }),
               presenting: ending) { session in
            Button("キャンセル", role: .cancel) {}
            Button("ログアウト", role: .destructive) {
                Task { if await controller.revokeSession(session.id) { await loadSessions() } }
            }
        } message: { _ in
            Text("その端末では、もう一度ログインするまでメッセージを読めず、通知も届かなくなります。")
        }
        .task {
            if hasPassword { totp = await controller.totpStatus() }
            await loadSessions()
        }
        .refreshable { await loadSessions() }
    }

    @ViewBuilder
    private var passwordSections: some View {
        Section {
            NavigationLink(value: YouRoute.password) { Label("パスワードを変更", systemImage: "key") }
        }
        Section("2 要素認証") {
            if let totp {
                HStack {
                    Image(systemName: totp.enabled ? "checkmark.shield.fill" : "shield").foregroundStyle(totp.enabled ? Color.green : Color.secondary)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(totp.enabled ? "有効" : "無効").font(.body)
                        Text(totp.enabled ? "ログイン時に認証アプリのコードが必要です · 回復コード残り \(totp.recoveryCodesLeft)" : "パスワードだけでログインできます").font(.footnote).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button(totp.enabled ? "無効にする" : "有効にする") { totpSheet = totp.enabled ? .disable : .setup }
                        .buttonStyle(.borderless)
                }
            } else {
                Text("確認中…").foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder
    private var sessionsSection: some View {
        Section {
            if let sessions {
                ForEach(sessions) { session in sessionRow(session) }
            } else if let sessionsError {
                VStack(alignment: .leading, spacing: 6) {
                    Text(sessionsError).font(.footnote).foregroundStyle(.secondary)
                    Button("再試行") { Task { await loadSessions() } }.buttonStyle(.borderless)
                }
            } else {
                HStack(spacing: 8) { ProgressView(); Text("読み込んでいます…").foregroundStyle(.secondary) }
            }
        } header: {
            Text(sessions.map { "ログイン中の端末（\($0.count)）" } ?? "ログイン中の端末")
        } footer: {
            Text("心当たりのない端末はログアウトさせてください。この端末からのログアウトは「自分」の一番下から行います。")
        }
    }

    private func sessionRow(_ session: SessionOut) -> some View {
        HStack(spacing: 12) {
            HStack(spacing: 12) {
                Image(systemName: SessionList.symbol(session.device.platform)).foregroundStyle(.secondary).frame(width: 24)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text(SessionList.name(session)).lineLimit(1)
                        if session.current {
                            Text("この端末").font(.caption2.bold()).foregroundStyle(.white)
                                .padding(.horizontal, 6).padding(.vertical, 2)
                                .background(themeColors.solid, in: Capsule())
                        }
                    }
                    Text(SessionList.lastUsed(session.lastUsedAt) + (session.device.appVersion.map { " · \($0)" } ?? ""))
                        .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            .accessibilityElement(children: .combine)
            Spacer(minLength: 8)
            if !session.current {
                // Its own element (not combined with the row), so VoiceOver reaches it.
                Button("ログアウト", role: .destructive) { ending = session }
                    .buttonStyle(.borderless)
                    .font(.subheadline)
                    .accessibilityLabel("\(SessionList.name(session)) をログアウト")
            }
        }
    }

    private func loadSessions() async {
        do {
            sessions = try await controller.loadSessions()
            sessionsError = nil
        } catch {
            if sessions == nil { sessionsError = controller.describe(error) } else { controller.error = controller.describe(error) }
        }
    }
}

/// Changing my password while signed in (the forced change at login is ChangePasswordView).
struct PasswordChangeView: View {
    @Bindable var controller: AppController
    @State private var current = ""
    @State private var next = ""
    @State private var repeated = ""
    @State private var message: String?
    @State private var busy = false

    var body: some View {
        Form {
            Section {
                SecureField("現在のパスワード", text: $current).textContentType(.password)
                SecureField("新しいパスワード（8 文字以上）", text: $next).textContentType(.newPassword)
                SecureField("新しいパスワード（確認）", text: $repeated).textContentType(.newPassword)
            } footer: {
                if let message {
                    Text(message).foregroundStyle(message == tr("パスワードを変更しました") ? Color.secondary : Color.red)
                }
            }
            Section {
                Button("変更する") {
                    guard next == repeated else { message = tr("新しいパスワードが一致しません"); return }
                    Task {
                        busy = true
                        let error = await controller.changePasswordInSession(current: current, new: next)
                        busy = false
                        message = error ?? tr("パスワードを変更しました")
                        if error == nil { current = ""; next = ""; repeated = "" }
                    }
                }
                .disabled(busy || current.isEmpty || next.count < 8)
            }
        }
        .navigationTitle("パスワードを変更")
        .navigationBarTitleDisplayMode(.inline)
    }
}

/// 「管理」 (admins, M40): the administration (users, roster, groups, invites, webhooks, channels, emoji) is the web and
/// desktop clients' 管理 dialog; the iPhone app has none of its own, so this opens the web client, as on Android.
private struct AdminInfoView: View {
    let serverUrl: String?

    var body: some View {
        Form {
            Section {
                Text("ユーザー・名簿・グループ・招待・Webhook・チャンネル・絵文字の管理は、Web 版とデスクトップ版の「管理」で行います。")
                if let serverUrl, let url = URL(string: serverUrl) {
                    Link("ブラウザで開く", destination: url)
                }
            }
        }
        .navigationTitle("管理")
        .navigationBarTitleDisplayMode(.inline)
    }
}

/// 「リアクションの候補」's six slots, spread across the row; a text emoji's slot as wide as its pill (2026-10-14: it
/// spilled over the next ones), and the slots wrap onto a second line when they no longer fit.
struct QuickReactionSlots: View {
    let controller: AppController
    let row: [String]
    let onPick: (Int) -> Void

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 4) {
                ForEach(0..<QuickReactions.count, id: \.self) { index in slot(index).frame(maxWidth: .infinity) }
            }
            ChipsLayout(spacing: 10) {
                ForEach(0..<QuickReactions.count, id: \.self) { index in slot(index) }
            }
        }
    }

    private func slot(_ index: Int) -> some View {
        let glyph = index < row.count ? row[index] : nil
        return Button { onPick(index) } label: {
            QuickReactionFace(wide: glyph.map { QuickReactions.isWide($0, store: controller.store) } ?? false, fill: Color(.tertiarySystemFill)) {
                if let glyph { QuickReactionGlyph(controller: controller, emoji: glyph) } else { Image(systemName: "plus").font(.system(size: 18)).foregroundStyle(.secondary) }
            }
        }
        .buttonStyle(.plain)
        .accessibilityLabel(glyph.map { "候補 \(index + 1)：\($0)" } ?? "候補 \(index + 1)：空き")
        .accessibilityHint("タップして絵文字を選びます")
    }
}
