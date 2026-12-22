import Foundation
import Observation
import UIKit
import UserNotifications

/// Owns the APNs token, the notification badge and the pending "open this conversation" request from a tap. Which
/// workspace a notification belongs to is the controller's business (WORKSPACES.md §7).
@MainActor
@Observable
final class PushCenter {
    static let shared = PushCenter()

    private(set) var token: String?
    /// A tapped notification's conversation in the workspace on screen; MainView opens it once the store knows it.
    var pendingChannelId: String?
    /// The tapped notification's thread, when it was a reply (M28d): opened with the channel.
    var pendingParentId: String?
    /// M52: a tapped calendar alarm (2026-10-28: a channel's too), or 「このチャンネルの予定」: MainView opens the calendar
    /// (the event and the channel are AppController.calendarOpen).
    var pendingCalendar = false
    /// M56: a tapped notification of my own task: MainView opens 「自分のタスク」 (the task is AppController.taskOpen).
    var pendingTasks = false
    /// M112: a tapped reservation notice: MainView opens 「予約」.
    var pendingReservations = false
    /// M171: a tapped equipment notice: MainView opens 「備品」 at the loan, the item or the overdue list.
    var pendingLending: LendingScreen?
    /// M192: the tapped summary of what a pause held back: MainView opens 「アクティビティ」.
    var pendingActivity = false
    /// M122: a tapped page notification: MainView opens the page (over 「ドキュメント」 on the home tab).
    var pendingPage: String?
    /// The 在室状況 widget was tapped: MainView opens 「在室状況」 (AppController.openWidgetLink).
    var pendingAttendance = false
    @ObservationIgnored private weak var controller: AppController?
    /// A tap that arrived before the app finished starting; routed after startup.
    @ObservationIgnored private var pendingTap: PushPayload?

    func bind(_ controller: AppController) {
        self.controller = controller
    }

    /// The workspace on screen (re)connected: register the token with it again (a new login has a new device row) and
    /// ask iOS for the token (PUSH_NOTIFICATIONS.md §3).
    func sessionConnected() {
        controller?.pushSessionStarted()
        requestAuthorizationAndRegister()
    }

    func requestAuthorizationAndRegister() {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { _, error in
            if let error { print("notification permission: \(error.localizedDescription)") }
            Task { @MainActor in UIApplication.shared.registerForRemoteNotifications() }
        }
    }

    /// A new or changed token goes to every signed-in workspace (WORKSPACES.md §8).
    func tokenReceived(_ hex: String) {
        token = hex
        Task { await controller?.uploadPushTokens() }
    }

    /// read.updated said the channel is fully read: drop its delivered notifications, of that workspace only
    /// (WORKSPACES.md §7: by the payload's channel and workspace, not the thread id another server's channel could share).
    func clearNotifications(channelId: String, workspaceId: String?) {
        let center = UNUserNotificationCenter.current()
        center.getDeliveredNotifications { delivered in
            let ids = delivered.filter { PushPayload(userInfo: $0.request.content.userInfo).isOf(channelId: channelId, workspaceId: workspaceId) }
                .map { $0.request.identifier }
            if !ids.isEmpty { center.removeDeliveredNotifications(withIdentifiers: ids) }
        }
    }

    /// One workspace signed out while others stay (SYNC_PROTOCOL.md §11): only its delivered notifications go. A server
    /// that sends no workspace_id belongs to a workspace whose id is not known yet.
    func clearNotifications(workspaceId: String?) {
        Task {
            let center = UNUserNotificationCenter.current()
            let delivered = await center.deliveredNotifications()
            let ids = delivered.filter { PushPayload(userInfo: $0.request.content.userInfo).workspaceId == workspaceId }.map(\.request.identifier)
            if !ids.isEmpty { center.removeDeliveredNotifications(withIdentifiers: ids) }
        }
    }

    /// The open relay's notifications of one workspace (`Workspace.pushRef`): it is on screen now, or signed out.
    func clearNotifications(ref: String) {
        let center = UNUserNotificationCenter.current()
        center.getDeliveredNotifications { delivered in
            let ids = delivered.filter { PushPayload(userInfo: $0.request.content.userInfo).ref == ref }.map { $0.request.identifier }
            if !ids.isEmpty { center.removeDeliveredNotifications(withIdentifiers: ids) }
        }
    }

    /// The app icon number: the controller adds up the workspaces (WORKSPACES.md §6).
    func setBadge(_ count: Int) {
        UNUserNotificationCenter.current().setBadgeCount(count) { _ in }
    }

    /// The last workspace signed out (SYNC_PROTOCOL.md §11): no badge, no delivered notification and no pending tap stay.
    func clearAll() {
        pendingChannelId = nil
        pendingCalendar = false
        pendingTasks = false
        pendingReservations = false
        pendingLending = nil
        pendingActivity = false
        pendingPage = nil
        pendingAttendance = false
        pendingTap = nil
        setBadge(0)
        UNUserNotificationCenter.current().removeAllDeliveredNotifications()
    }

    /// willPresent: whether a notification that arrived with the app on screen is shown.
    func shouldPresent(_ payload: PushPayload) -> Bool {
        controller?.foregroundNotification(payload) ?? false
    }

    func notificationTapped(_ payload: PushPayload) {
        guard let controller, controller.booted else {
            pendingTap = payload
            return
        }
        // What the app showed over its screens goes first: a sheet, a full-screen viewer, a message's menu (2026-11-13).
        // The tapped conversation opened behind it, and the tap seemed to do nothing.
        ScreenCovers.close()
        Task { await controller.openNotification(payload) }
    }

    func queueTap(_ payload: PushPayload) {
        pendingTap = payload
    }

    func takePendingTap() -> PushPayload? {
        defer { pendingTap = nil }
        return pendingTap
    }
}

/// What is presented over the app's screens (PUSH_NOTIFICATIONS.md §9 「通知タップ」): sheets, full-screen covers, a
/// message's menu, alerts, wherever in the app they were presented from.
@MainActor
enum ScreenCovers {
    /// Closes them as a swipe down would: what a swipe may not close (a save in progress, recovery codes on screen:
    /// `interactiveDismissDisabled`) stays, with what it was presented over; only what is above it goes.
    static func close() {
        let windows = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.flatMap(\.windows)
        for window in windows {
            guard let root = window.rootViewController, let from = dismissPoint(root) else { continue }
            from.dismiss(animated: false)
        }
    }

    /// The controller to dismiss from: the last one in the chain that may not be swiped away, else the root; nil when
    /// nothing is presented over it.
    static func dismissPoint(_ root: UIViewController) -> UIViewController? {
        var from = root
        var top = root
        var seen: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while let presented = top.presentedViewController, seen.insert(ObjectIdentifier(presented)).inserted {
            if !swipeable(presented) { from = presented }
            top = presented
        }
        return from.presentedViewController == nil ? nil : from
    }

    /// Whether a swipe down could close it (both ways UIKit asks).
    static func swipeable(_ presented: UIViewController) -> Bool {
        if presented.isModalInPresentation { return false }
        if let controller = presented.presentationController,
           controller.delegate?.presentationControllerShouldDismiss?(controller) == false { return false }
        return true
    }
}

/// Which APNs environment this build targets: the embedded provisioning profile's for Xcode (sandbox) and Ad Hoc
/// installs. App Store and TestFlight builds carry no embedded profile and always use production.
enum PushEnvironment {
    static func current() -> String {
        #if targetEnvironment(simulator)
        return "sandbox"
        #else
        let profile = Bundle.main.url(forResource: "embedded", withExtension: "mobileprovision")
            .flatMap { try? Data(contentsOf: $0) }
            .map { String(decoding: $0, as: UTF8.self) }
        return resolve(profile: profile)
        #endif
    }

    /// `profile` is nil on a device build without an embedded profile, i.e. from the App Store or TestFlight.
    static func resolve(profile: String?) -> String {
        guard let profile else { return "production" }
        return parse(profile)
    }

    /// The profile is a CMS blob wrapping a plist; a substring search is enough for one key.
    static func parse(_ profileText: String) -> String {
        guard let keyRange = profileText.range(of: "<key>aps-environment</key>") else { return "sandbox" }
        let after = profileText[keyRange.upperBound...]
        guard let open = after.range(of: "<string>"), let close = after.range(of: "</string>") else { return "sandbox" }
        let value = after[open.upperBound..<close.lowerBound].trimmingCharacters(in: .whitespacesAndNewlines)
        return value == "production" ? "production" : "sandbox"
    }
}
