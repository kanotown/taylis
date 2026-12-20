import SwiftUI

/// M111 (MOBILE_UI.md §14): which home tiles show and in what order, mine on every device (UserMe.nav_items). The
/// catalogue, the default orders and the rule are apps/shared/nav-items.json (NavItemsFixtureTests checks this copy).
enum NavItems {
    enum Platform: String { case desktop, mobile }

    struct Entry {
        let key: String
        let label: String
        var mobileLabel: String? = nil
        let visible: Bool
        let platforms: [Platform]
    }

    static var catalogue: [Entry] { [
        Entry(key: "threads", label: tr("スレッド"), visible: true, platforms: [.desktop, .mobile]),
        Entry(key: "activity", label: ActivityRules.title, visible: true, platforms: [.desktop]),
        Entry(key: "times-feed", label: "Times", visible: true, platforms: [.mobile]),
        Entry(key: "drafts", label: tr("下書き"), visible: true, platforms: [.desktop, .mobile]),
        Entry(key: "saved", label: tr("保存済み"), mobileLabel: tr("保存"), visible: true, platforms: [.desktop, .mobile]),
        Entry(key: "reminders", label: tr("リマインダー"), visible: true, platforms: [.desktop, .mobile]),
        Entry(key: "files", label: tr("ファイル"), visible: true, platforms: [.desktop, .mobile]),
        // M161 (docs/DRIVE.md §17.1); M166 (the phones' D7): the home tile too, after ファイル.
        Entry(key: "drive", label: tr("ドライブ"), visible: true, platforms: [.desktop, .mobile]),
        Entry(key: "canvases", label: tr("キャンバス"), visible: true, platforms: [.desktop, .mobile]),
        Entry(key: "docs", label: tr("ドキュメント"), visible: true, platforms: [.desktop, .mobile]),
        Entry(key: "calendar", label: tr("カレンダー"), visible: true, platforms: [.desktop, .mobile]),
        Entry(key: "tasks", label: tr("タスク"), visible: true, platforms: [.desktop, .mobile]),
        Entry(key: "deadlines", label: tr("締切"), visible: true, platforms: [.desktop, .mobile]),
        Entry(key: "reservations", label: tr("予約"), visible: true, platforms: [.desktop, .mobile]),
        // M170 / M171 (docs/LENDING.md §12.1): implemented only while the workspace has 備品 on (and never for a guest).
        Entry(key: "lending", label: tr("備品"), visible: true, platforms: [.desktop, .mobile]),
        // M140 (docs/PRESENCE.md §9): implemented only while the workspace has the board on (and never for a guest).
        Entry(key: "attendance", label: tr("在室状況"), visible: true, platforms: [.desktop, .mobile]),
        // M143 (docs/ACTIONS.md §9): implemented only while the buttons are on and I may press one (never for a guest).
        Entry(key: "actions", label: actionsTitle, visible: true, platforms: [.desktop, .mobile]),
    ] }

    static let order: [Platform: [String]] = [
        .desktop: ["threads", "activity", "drafts", "reminders", "files", "drive", "canvases", "docs", "calendar", "tasks", "deadlines", "reservations",
                   "lending", "saved", "times-feed", "attendance", "actions"],
        .mobile: ["threads", "times-feed", "drafts", "saved", "reminders", "calendar", "tasks", "deadlines", "reservations", "lending", "files", "drive",
                  "canvases", "docs", "activity", "attendance", "actions"],
    ]

    /// The tiles this app has (「予約」 joins when its page exists). アクティビティ is the phone's tab and the iPad
    /// sidebar's own row, never a tile, so it cannot be hidden here. 「在室状況」 (M140) only while the board is on,
    /// 「操作」 (M143) only while the buttons are on and I may press one.
    static var implemented: [String] { implemented(attendance: false) }

    /// M166: 「ドライブ」 only while the server has the drive (GET /drive/locations answered). M171: 「備品」 only while the
    /// workspace has it on for me.
    static func implemented(attendance: Bool, actions: Bool = false, drive: Bool = false, lending: Bool = false) -> [String] {
        HomeTile.Kind.allCases.filter {
            (attendance || $0 != .attendance) && (actions || $0 != .actions) && (drive || $0 != .drive) && (lending || $0 != .lending)
        }.map(\.navKey)
    }

    private static let byKey = Dictionary(uniqueKeysWithValues: catalogue.map { ($0.key, $0) })

    /// The tile's name (the phones' shorter one where it differs).
    static func label(_ key: String) -> String {
        guard let entry = byKey[key] else { return key }
        return entry.mobileLabel ?? entry.label
    }

    /// Everything I have, in my order: not customised (nil), the platform's default order and visibility; else my items
    /// (a repeated key counts once, unknown keys kept), then each catalogue item I never saved, in the default order,
    /// with its default visibility. What a change saves, so the desktop's and newer clients' items survive.
    static func full(_ stored: [NavItem]?, platform: Platform = .mobile) -> [NavItem] {
        let defaults = { (keys: [String]) in keys.map { NavItem(key: $0, visible: byKey[$0]?.visible ?? true) } }
        guard let stored else { return defaults(order[platform] ?? []) }
        var seen = Set<String>()
        var out: [NavItem] = []
        for item in stored where seen.insert(item.key).inserted { out.append(item) }
        return out + defaults((order[platform] ?? []).filter { !seen.contains($0) })
    }

    /// The items of `full` this app lists (in the catalogue, on the platform, implemented here), with their switch.
    static func shown(_ full: [NavItem], platform: Platform = .mobile, implemented: [String]? = nil) -> [NavItem] {
        let have = Set(implemented ?? Self.implemented)
        return full.filter { byKey[$0.key]?.platforms.contains(platform) == true && have.contains($0.key) }
    }

    /// The settings' new order of the shown items: they take the slots of `full` they had, in that order.
    static func reorder(_ full: [NavItem], order keys: [String], platform: Platform = .mobile, implemented: [String]? = nil) -> [NavItem] {
        let editable = Set(shown(full, platform: platform, implemented: implemented).map(\.key))
        let items = Dictionary(full.map { ($0.key, $0) }, uniquingKeysWith: { first, _ in first })
        var queue = keys.filter { editable.contains($0) }.makeIterator()
        return full.map { item in
            guard editable.contains(item.key), let next = queue.next(), let moved = items[next] else { return item }
            return moved
        }
    }

    static func setVisible(_ full: [NavItem], key: String, visible: Bool) -> [NavItem] {
        full.map { $0.key == key ? NavItem(key: key, visible: visible) : $0 }
    }

    /// The tiles to draw, in my order.
    static func tileKeys(_ stored: [NavItem]?, implemented: [String]? = nil) -> [String] {
        shown(full(stored), implemented: implemented).filter(\.visible).map(\.key)
    }
}

/// M111 「ホームのタイル」 (自分 → 表示): a switch per tile, 「編集」 to drag them into another order, 「元に戻す」 back to
/// the defaults. Every change saves at once (the whole list, the desktop's items included).
struct HomeTilesSettingsView: View {
    @Bindable var controller: AppController
    @State private var editMode: EditMode = .inactive

    private var setting: NavItemsSetting { (controller.store.me ?? controller.me)?.navItems ?? .unsupported }
    /// M140: 「在室状況」 has its switch only while the board is on for me; M143: 「操作」 while I may press a button.
    private var implemented: [String] {
        NavItems.implemented(attendance: controller.store.attendance != nil && !controller.isGuest,
                             actions: ActionRules.visible(controller.store.actions, role: (controller.store.me ?? controller.me)?.role),
                             drive: controller.drive?.available == true, lending: controller.lending?.enabled == true)
    }

    var body: some View {
        let full = NavItems.full(setting.chosen)
        let shown = NavItems.shown(full, implemented: implemented)
        List {
            Section {
                ForEach(shown, id: \.key) { item in
                    Toggle(isOn: Binding(get: { item.visible }, set: { on in save(NavItems.setVisible(full, key: item.key, visible: on)) })) {
                        Label {
                            Text(NavItems.label(item.key))
                        } icon: {
                            if let kind = HomeTile.Kind.allCases.first(where: { $0.navKey == item.key }) {
                                Image(systemName: HomeTile(kind: kind, count: nil, alert: false).icon)
                            }
                        }
                    }
                }
                .onMove { from, to in
                    var keys = shown.map(\.key)
                    keys.move(fromOffsets: from, toOffset: to)
                    save(NavItems.reorder(full, order: keys, implemented: implemented))
                }
            } footer: {
                Text("ホームの上に並ぶタイルです。「編集」でドラッグして並べ替えます。すべての端末で同じになり、パソコンのサイドバーにも同じ順と表示が使われます。「通知」は下のタブにいつもあります。")
            }
            Section {
                Button("元に戻す") { Task { _ = await controller.setNavItems(nil) } }
                    .disabled(setting == .unset)
            }
        }
        .environment(\.editMode, $editMode)
        .navigationTitle("ホームのタイル")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button(editMode.isEditing ? "完了" : "編集") {
                    withAnimation { editMode = editMode.isEditing ? .inactive : .active }
                }
            }
        }
    }

    private func save(_ list: [NavItem]) {
        Task { _ = await controller.setNavItems(list) }
    }
}
