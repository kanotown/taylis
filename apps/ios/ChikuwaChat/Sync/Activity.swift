import Foundation

/// M39: the activity endpoints the engine needs for the badge (implemented by ApiClient and by the test fake). A
/// separate protocol, as DraftApi: fakes without it leave the badge to bootstrap.
@MainActor
protocol ActivityApi: AnyObject {
    func activitySummary() async throws -> ActivitySummary
    func markActivityRead(readAt: String) async throws -> ActivitySummary
    /// 2026-10-07 (MOBILE_UI.md §6.4): PUT /activity/items/read, the items I opened (a server before it answers 404,
    /// but its items carry no id, so nothing is sent to it).
    func markActivityItemsRead(itemIds: [String]) async throws -> ActivitySummary
}

/// M39, the activity (MOBILE_UI.md §6.4 stage B, §7.2): the pure rules of the list, its badge and its read position
/// (the same rules as the web's ui/activity.ts).
enum ActivityRules {
    /// The screen's name: 「通知」 in Japanese (「アクティビティ」 until 2026-12-20, MOBILE_UI.md §35.8), "Activity" in English.
    /// Keyed: the catalogue's 「通知」 is the settings' "Notifications".
    static var title: String { tr(LocalizedStringResource("activity.title", defaultValue: "通知")) }  // i18n-ignore: keyed (activity.title)
    /// The filters in the order the tab shows them (the GET /activity `filter` values).
    static let filters = ["all", "mentions", "threads", "reactions"]
    static let kinds: Set<String> = ["mention", "reaction", "thread_reply", "canvas_mention", "reservation", "page_mention", "page_shared",
                                     "lending", "page_comment", "page_update"]

    static func filterLabel(_ filter: String) -> String {
        switch filter {
        case "mentions": tr("メンション")
        case "threads": tr("スレッド")
        case "reactions": tr("リアクション")
        default: tr("すべて")
        }
    }

    /// An empty list says what would be listed there.
    static func emptyText(_ filter: String) -> String {
        switch filter {
        case "mentions": tr("まだメンションはありません")
        case "threads": tr("フォロー中のスレッドへの返信はまだありません")
        case "reactions": tr("自分の投稿へのリアクションはまだありません")
        default: tr("まだ通知はありません")
        }
    }

    private static func time(_ iso: String?) -> Date {
        iso.flatMap(parseIsoDate) ?? .distantPast
    }

    /// The row's dot (MOBILE_UI.md §6.4, 2026-10-07 「開いたら既読」): it happened after the read position held now (an item
    /// at the position itself is read; 「すべて既読にする」 here or on another device moves it), I have not opened it since
    /// (`openedAt`: this device's taps and activity.items_read — a reaction item with a newer reaction is unread again),
    /// the server did not call it read (`readOnServer`: opened, or read in its conversation) and, for a mention or a
    /// thread reply, this device's read positions do not cover its message (`conversationRead`). No position known: no
    /// dots. Being on screen reads nothing.
    static func isUnread(_ item: ActivityItem, readAt: String?, conversationRead: Bool = false, openedAt: String? = nil) -> Bool {
        guard let readAt, !conversationRead, !item.readOnServer else { return false }
        if let openedAt, time(item.at) <= time(openedAt) { return false }
        return time(item.at) > time(readAt)
    }

    /// The kinds a read in their conversation reads (MOBILE_UI.md §6.4, 2026-10-06); reactions, canvas mentions and
    /// reservations keep to the read position.
    static let readInConversationKinds: Set<String> = ["mention", "thread_reply"]

    /// MOBILE_UI.md §6.4 (2026-10-06): a mention or a thread reply is read once my read position covers its message —
    /// the conversation's for a timeline row (top level, or a reply also sent to the channel), the thread's for a reply
    /// (either one for a reply also in the channel). The positions are this device's (read.updated, thread.updated and
    /// its own reads move them), nil when not known.
    static func conversationRead(_ item: ActivityItem, channelReadSeq: Int?, threadReadSeq: Int?) -> Bool {
        guard readInConversationKinds.contains(item.kind), let message = item.message else { return false }
        if message.parentId == nil || message.alsoInChannel, let seq = channelReadSeq, seq >= message.seq { return true }
        if message.parentId != nil, let seq = threadReadSeq, seq >= message.seq { return true }
        return false
    }

    /// A page as the list holds it: an item the server calls read although it is after the page's read position was
    /// read in its conversation (a mention, a reply; 2026-10-06) or opened (any kind; 2026-10-07), which the dots then
    /// follow. A server before the rule sends no `read`: nothing changes.
    static func markingServerReads(_ items: [ActivityItem], readAt: String?) -> [ActivityItem] {
        items.map { item in
            var item = item
            item.readOnServer = item.read == true && time(item.at) > time(readAt)
            return item
        }
    }

    /// The newest `at` of the rows (「すべて既読にする」 reads at least up to it, should this device's clock be behind); nil
    /// without rows.
    static func newest(_ items: [ActivityItem]) -> String? {
        items.max { time($0.at) < time($1.at) }?.at
    }

    /// Whether marking `at` read moves the position (the server only moves it forward).
    static func moves(_ at: String?, readAt: String?) -> Bool {
        guard let at else { return false }
        guard let readAt else { return true }
        return time(at) > time(readAt)
    }

    /// The header's words (MOBILE_UI.md §6.4, 2026-10-07): 「未読 n 件」 (99 and more: 「99+」), 「未読はありません」 at 0.
    static func unreadHeader(_ count: Int) -> String {
        count <= 0 ? tr("未読はありません") : tr("未読 \(count >= 99 ? "99+" : String(count)) 件")
    }

    /// 「未読のみ」: the rows held less the read ones (an opened row leaves the list), on this device only.
    static func shown(_ items: [ActivityItem], unreadOnly: Bool, isUnread: (ActivityItem) -> Bool) -> [ActivityItem] {
        unreadOnly ? items.filter(isUnread) : items
    }

    /// The items an opened row sends to PUT /activity/items/read: those with the server's id (a server before
    /// 2026-10-07 sends none; its rows wait for the read position).
    static func openable(_ items: [ActivityItem]) -> [(id: String, at: String)] {
        items.compactMap { item in item.itemId.map { ($0, item.at) } }
    }

    /// A summary replaces the one held unless it is behind it: the read position only moves forward, so a GET answered
    /// after a newer PUT (or activity.read) is stale. nil (a server before M39) always replaces.
    static func accepts(_ summary: ActivitySummary?, over current: ActivitySummary?) -> Bool {
        guard let summary, let current else { return true }
        return time(summary.readAt) >= time(current.readAt)
    }

    /// The next page after the rows held: a row already held (a tie at the page boundary, or a reaction item that
    /// moved) is not listed twice, the held one stays where it is. Kinds this build does not know are left out.
    static func append(_ held: [ActivityItem], _ page: [ActivityItem]) -> [ActivityItem] {
        var keys = Set(held.map(\.id))
        var rows = held
        for item in page where kinds.contains(item.kind)
            && (item.message != nil || item.canvas != nil || item.reservation != nil || item.page != nil || item.lending != nil)
            && !keys.contains(item.id) {
            keys.insert(item.id)
            rows.append(item)
        }
        return rows
    }

    /// Who did it, as the row's first line says it: 「〇〇 がメンション」, 「〇〇 がスレッドに返信」, and for reactions
    /// 「〇〇 が」 / 「〇〇 ほか N 人が」 followed by the emoji (drawn by the caller, custom emoji as pictures).
    static func headline(_ item: ActivityItem, nameOf: (String) -> String) -> (who: String, what: String) {
        // M112: a reservation notice — the pool, and whether it is a to-do (an operator's) or news of my own reservation.
        if let reservation = item.reservation {
            return (reservation.poolName.isEmpty ? tr("予約") : reservation.poolName, reservation.operator ? tr(" · 担当者の作業") : tr(" · 予約"))
        }
        // M171: an equipment notice — the item (「備品」 for the keepers' summary) and why it came to me.
        if let lending = item.lending {
            let name = lending.itemName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return (name.isEmpty ? tr("備品") : name, LendingRules.roleText(lending.role))
        }
        let name = item.actorIds.first.map(nameOf) ?? tr("誰か")
        switch item.kind {
        case "mention": return (name, tr(" がメンション"))
        case "thread_reply": return (name, tr(" がスレッドに返信"))
        case "canvas_mention": return (name, tr(" が「\(canvasTitle(item.canvas))」であなたをメンションしました"))
        // M122: a page that mentions me, or one shared with me by name.
        case "page_mention": return (name, tr(" が「\(pageTitle(item.page))」であなたをメンションしました"))
        case "page_shared": return (name, tr(" が「\(pageTitle(item.page))」を共有しました"))
        // M227: a comment on a page that mentions me or answers a thread I wrote in.
        case "page_comment": return (name, tr(" が「\(pageTitle(item.page))」にコメントしました"))
        // M228 (WIKI.md §34.3-9): someone else saved a page I follow; the people who saved it since, the newest first.
        case "page_update":
            let others = max(0, item.actorIds.count - 1)
            let title = pageTitle(item.page)
            return others > 0 ? (name, tr(" ほか \(others) 人が「\(title)」を編集しました")) : (name, tr(" が「\(title)」を編集しました"))
        default:
            let others = max(0, item.actorIds.count - 1)
            return others > 0 ? (tr("\(name) ほか \(others) 人"), tr("が")) : (name, tr(" が"))
        }
    }

    /// The same headline as plain text (the row's accessibility label), the emoji written out.
    static func headlineText(_ item: ActivityItem, nameOf: (String) -> String) -> String {
        let (who, what) = headline(item, nameOf: nameOf)
        return item.kind == "reaction" ? "\(who)\(what) \(item.emojis.joined())" : who + what
    }

    /// M77: a canvas's title as the rows say it (an untitled one: 「キャンバス」, as the push).
    static func canvasTitle(_ canvas: ActivityCanvas?) -> String {
        let title = canvas?.title.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return title.isEmpty ? tr("キャンバス") : title
    }

    /// M122: a page's title as the rows say it (its icon first; an untitled one: 「無題」).
    static func pageTitle(_ page: ActivityPage?) -> String {
        let title = page?.title.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let shown = title.isEmpty ? tr("無題") : title
        guard let icon = page?.icon, !icon.isEmpty, !icon.hasPrefix(":") else { return shown }
        return icon + " " + shown
    }

    /// The row's last line: the message's opening words, or a canvas item's excerpt (already one plain line, the
    /// server's copy of the line that mentions me).
    static func excerpt(_ item: ActivityItem, users: [String: UserPublic], groups: [String: GroupOut] = [:]) -> String {
        if let canvas = item.canvas { return canvas.excerpt }
        if let reservation = item.reservation { return reservation.text }  // M112
        if let lending = item.lending { return lending.text }  // M171
        if item.kind == "page_update", let page = item.page { return changedLines(page) }  // M228: no excerpt, the lines
        if let page = item.page { return DateMention.readable(page.excerpt) }  // M122; M233: a date as its reading
        guard let message = item.message else { return "" }
        return excerpt(message, users: users, groups: groups)
    }

    /// M228: a `page_update` row's last line, 「+12 −3 行」 (the lines since the version before the first save); nothing
    /// when neither moved (or a server says neither).
    static func changedLines(_ page: ActivityPage) -> String {
        let added = max(0, page.linesAdded ?? 0)
        let removed = max(0, page.linesRemoved ?? 0)
        return added == 0 && removed == 0 ? "" : tr("+\(added) −\(removed) 行")
    }

    /// The row's message line (MOBILE_POLISH.md X1): Timeline.excerpt — no markdown, one line, mentions as display
    /// names, 「画像を送信しました」 without text — the same for every kind (a reaction's no longer in 「」), as
    /// Android's activity and the search results say it.
    static func excerpt(_ message: MessageOut, users: [String: UserPublic], groups: [String: GroupOut] = [:]) -> String {
        if message.deleted { return tr("（削除されたメッセージ）") }
        return Timeline.excerpt(message.body, attachments: message.attachments, users: users, groups: groups)
    }

    /// Review v0.1.22 #3 (CANVAS.md §20.8): activity.updated named these items: an erased canvas version blanked their
    /// excerpts, so the rows held drop theirs at once (the list is read again too). Other items stay as they are.
    static func blankingExcerpts(_ items: [ActivityItem], itemIds: Set<String>) -> [ActivityItem] {
        guard !itemIds.isEmpty else { return items }
        return items.map { item in
            // M112: a reservation to-do named here was handled (by another operator, or is no longer needed): done.
            if let reservation = item.reservation, itemIds.contains(reservation.itemId), !reservation.done {
                var next = item
                next.reservation?.done = true
                return next
            }
            // M171: the teacher decided (here, on another device) or 14 days passed since the return: done.
            if let lending = item.lending, itemIds.contains(lending.itemId), !lending.done {
                var next = item
                next.lending?.done = true
                return next
            }
            guard let canvas = item.canvas, itemIds.contains(canvas.itemId), !canvas.excerpt.isEmpty else { return item }
            var next = item
            next.canvas?.excerpt = ""
            return next
        }
    }

    /// A to-do that is done (a reservation operator's, M112; the teacher's 「許可していない」 / 「確認した」, M171): no dot,
    /// dimmed, 「対応済み」.
    static func isDone(_ item: ActivityItem) -> Bool { item.reservation?.done == true || item.lending?.done == true }

    /// The row's second line: the conversation, 「#c のスレッド」 for a reply, 「#c のキャンバス」 for a canvas.
    static func whereText(_ item: ActivityItem, conversation: String) -> String {
        switch item.kind {
        case "thread_reply": tr("\(conversation) のスレッド")
        case "canvas_mention": tr("\(conversation) のキャンバス")
        case "page_mention", "page_shared", "page_comment", "page_update": tr("ドキュメント")  // M122: a page belongs to no conversation
        default: conversation
        }
    }

    /// A new message that is activity of mine moves the badge (the count itself is the server's, fetched again): it
    /// mentions me, or it is someone's reply in a thread I follow (its followers, or my own thread row, say so).
    static func refreshesBadge(on message: MessageOut, me: UserMe?, thread: ParentThread?, followed: Bool) -> Bool {
        guard let me, message.senderId != me.id else { return false }
        if message.parentId != nil && (followed || thread?.participantIds.contains(me.id) == true) { return true }
        return message.mentionsMe(me)
    }
}
