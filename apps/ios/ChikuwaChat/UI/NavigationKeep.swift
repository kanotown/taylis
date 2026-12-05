import SwiftUI

// M238 (MOBILE_UI.md §33.8): what a screen keeps while the phone moves elsewhere and back — the message it revealed,
// and a page's or a canvas's document — so that nothing on it jumps when it comes in front again.

private struct ScreenTabKey: EnvironmentKey {
    static let defaultValue: MainTab? = nil
}

extension EnvironmentValues {
    /// The phone's tab a screen is on (`.home` in the split's detail column, `.search` on the search's stack); nil
    /// outside them (a sheet over everything).
    var screenTab: MainTab? {
        get { self[ScreenTabKey.self] }
        set { self[ScreenTabKey.self] = newValue }
    }
}

/// The message a conversation's (ChannelView) or a thread's (ThreadView) screen shows: taken from a reveal once, and kept
/// by the screen while it stays on its stack.
///
/// Before, the screens read `AppController.messageFocus` as it was, and MainView let go of it whenever the conversation
/// in front changed — another tab, a list, another conversation. A conversation opened at a mention from the activity
/// (or a search result) and left on its tab lost it out of sight: back on that tab, it was a fresh open, at the first
/// unread row or the newest, the mention gone. And a reveal into a conversation that was also open on another tab moved
/// that one too (closing its thread) as it came back in front.
struct FocusHold {
    typealias Focus = AppController.MessageFocus

    /// The reveal the screen shows (nil: the conversation's own rows).
    private(set) var focus: Focus?
    /// The latest reveal looked at, taken or not: seen again (the screen back on screen), it is not taken again.
    private(set) var seen: String?
    /// The screen has looked once (as it opened): `focus` is the screen's own from then on.
    private(set) var started = false

    /// A reveal for the screens of `tab` (nil on either side: any).
    static func forTab(_ focus: Focus, tab: MainTab?) -> Bool {
        focus.tab == nil || tab == nil || focus.tab == tab
    }

    /// What the screen shows before it has looked (its first drawing): the reveal it is being opened for.
    func current(_ latest: Focus?, tab: MainTab?, matches: (Focus) -> Bool) -> Focus? {
        if started { return focus }
        guard let latest, Self.forTab(latest, tab: tab), matches(latest) else { return nil }
        return latest
    }

    /// The latest reveal as the screen sees it — as it opens, and whenever it changes (also only when the screen comes
    /// back in front: SwiftUI holds back the updates of a screen that is not shown). A new one for this screen
    /// (`matches`, its tab) is taken; one for another screen, or none (let go: the front conversation changed), leaves
    /// the screen as it is.
    mutating func see(_ latest: Focus?, tab: MainTab?, matches: (Focus) -> Bool) {
        started = true
        guard let latest, latest.request != seen else { return }
        seen = latest.request
        if Self.forTab(latest, tab: tab), matches(latest) { focus = latest }
    }

    /// 「最新の会話へ」, or a post of mine sent from here: the conversation's own rows again.
    mutating func leave() { focus = nil }

    /// A post of mine from this conversation, sent on `tab` (AppController.PostLeave): it leaves what the screen holds.
    func leftByPost(_ leave: AppController.PostLeave?, channelId: String, tab: MainTab?) -> Bool {
        guard let leave, focus != nil, leave.channelId == channelId else { return false }
        return leave.tab == nil || tab == nil || leave.tab == tab
    }
}

/// A page's or a canvas's saver, held by its screen (WikiPageScreen, CanvasScreen). The hold goes with the screen
/// leaving the window (a page pushed over it, another tab, a full-screen viewer: what is typed is saved, and the hub may
/// stop reading the page), but the screen keeps the document it shows; back in front it holds the page again and takes
/// the hub's saver, a new one if the hub let the old go (it starts from the copy kept on the device, so nothing is
/// rebuilt). Before, the screen dropped its saver as it went: back from a linked page, from a canvas comment's thread
/// or from another tab, the page or the canvas was built again, at its top (§33.8).
struct SaverHold<Saver: AnyObject> {
    private(set) var saver: Saver?
    /// The screen holds the hub's saver now (between an appear and the next disappear).
    private(set) var holding = false

    /// The screen appeared: `hold` takes the hub's saver (nil: none now; the one shown stays).
    mutating func appeared(_ hold: () -> Saver?) {
        guard !holding else { return }
        holding = true
        if let next = hold() { saver = next }
    }

    /// The screen went: `release` lets the hub's go.
    mutating func disappeared(_ release: () -> Void) {
        guard holding else { return }
        holding = false
        release()
    }
}

/// A list's first page read again over the rows it holds (the list back on screen from a row it opened — its `.task`
/// runs again —, a reconnect, new activity): the rows held after the page's last one stay, with the cursor after
/// them, so a list read past its first page keeps its length and the place in it. It used to shrink back to its first
/// page, and the list under the reader jumped (to the end of that page). A first page that does not reach the rows held
/// (much that is new), or that is the whole list (no cursor), replaces them.
enum FirstPage {
    /// `kept`: the tail held was kept (the list's 「さらに読み込む」 state is the held one's).
    static func refreshed<Item, ID: Hashable>(_ held: [Item]?, heldCursor: String?, page: [Item], pageCursor: String?,
                                               id: (Item) -> ID, keep: (Item) -> Bool = { _ in true })
        -> (items: [Item], cursor: String?, kept: Bool) {
        guard let held, pageCursor != nil, let last = page.last.map(id),
              let index = held.firstIndex(where: { id($0) == last }), index + 1 < held.count else { return (page, pageCursor, false) }
        let shown = Set(page.map(id))
        let tail = held[(index + 1)...].filter { !shown.contains(id($0)) && keep($0) }
        return (page + tail, heldCursor, true)
    }
}
