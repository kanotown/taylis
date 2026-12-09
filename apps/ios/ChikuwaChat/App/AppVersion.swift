import Foundation

/// This app's version: the marketing version and the build (CFBundleShortVersionString, CFBundleVersion). The device
/// row's `app_version` is 「1.1.1 (159)」 — sent at sign-in and once per launch to each workspace, so 「ログイン中の端末」
/// shows what each phone runs after an update (PUSH_NOTIFICATIONS.md §3) — and the bottom of 自分 reads
/// 「Taylis 1.1.1（ビルド 159）」.
enum AppVersion {
    static func marketing(_ info: [String: Any]? = Bundle.main.infoDictionary) -> String {
        (info?["CFBundleShortVersionString"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "?"
    }

    static func build(_ info: [String: Any]? = Bundle.main.infoDictionary) -> String {
        (info?["CFBundleVersion"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "?"
    }

    /// The device's `app_version`: 「1.1.1 (159)」.
    static func device(_ info: [String: Any]? = Bundle.main.infoDictionary) -> String {
        "\(marketing(info)) (\(build(info)))"
    }

    /// The bottom of 自分: 「Taylis 1.1.1（ビルド 159）」.
    static func label(_ info: [String: Any]? = Bundle.main.infoDictionary) -> String {
        let marketing = marketing(info), build = build(info)
        return tr("Taylis \(marketing)（ビルド \(build)）")
    }
}
