import Foundation

/// Rows of a channel timeline: date separators, one 「新着メッセージ」 divider and grouped messages.
enum TimelineItem: Identifiable {
    case date(label: String, key: String)
    case unread
    case message(MessageState, compact: Bool)

    var id: String {
        switch self {
        case .date(_, let key): return key
        case .unread: return "unread"
        case .message(let message, _): return message.rowKey
        }
    }
}

/// One row of the conversation list: an item and the day separator drawn over it (user report 2026-10-02). A separator
/// that was an item of its own had its own insertion transition: with the first message of a day, the message came up
/// from under the input while its 「今日」 slid in separately from above, over the older rows, and settled after it. Drawn
/// as part of the row after it, the separator comes and moves with that row.
struct TimelineRow: Identifiable {
    let item: TimelineItem
    /// The day separator's label over this row, when a day starts here.
    var day: String?
    var id: String { item.id }
}

extension MessageState {
    /// A row's identity in lists: the client_msg_id, which my pending message keeps when the server confirms it
    /// (its id changes from "local:…" to the server's). Keyed by id, SwiftUI dropped and re-inserted my row on every
    /// send and scrolled to it twice: the jolt when sending. Every client keys its rows this way.
    var rowKey: String { clientMsgId ?? id }
}

enum Timeline {
    /// What a message without text sent (tester, 2026-09-30: 「画像を送信」 rather than a placeholder); the server's push and
    /// the other clients use the same words. "" without attachments.
    static func attachmentText(_ attachments: [AttachmentOut]) -> String { attachmentText(contentTypes: attachments.map(\.contentType)) }

    /// The same from the files' content types; `count` when there are more files than types (M185: a message card's
    /// `attachment_types` holds the first ten).
    static func attachmentText(contentTypes: [String], count: Int? = nil) -> String {
        let n = max(count ?? 0, contentTypes.count)
        guard n > 0 else { return "" }
        if contentTypes.allSatisfy({ $0.hasPrefix("image/") }) { return n == 1 ? tr("画像を送信しました") : tr("画像を \(n) 枚送信しました") }
        if contentTypes.allSatisfy({ $0.hasPrefix("video/") }) { return n == 1 ? tr("動画を送信しました") : tr("動画を \(n) 本送信しました") }
        return n == 1 ? tr("ファイルを送信しました") : tr("ファイルを \(n) 件送信しました")
    }

    /// One line of plain text for a message (thread lists, "replied to a thread" lines, the DM list's preview); without
    /// text, what was sent. The server's push body rule (messages/mentions.py `notification_text`), as the web's and
    /// Android's `plainText`: mention tokens as display names (「@メンバー」 / 「@グループ」 when unknown), light markdown
    /// dropped, newlines collapsed, at most `limit` characters (the last one 「…」). Cases: apps/shared/dm-preview.json (M49).
    static func excerpt(_ body: String, attachments: [AttachmentOut], users: [String: UserPublic], groups: [String: GroupOut] = [:],
                        limit: Int = 80) -> String {
        let text = plainText(Mentions.toNames(body, users: users, groups: groups), limit: limit)
        return text.isEmpty ? attachmentText(attachments) : text
    }

    /// The markdown-free line of `excerpt` (mention tokens already replaced). 80 characters is the lists' cap on the
    /// three clients; the DM list's preview takes the server's 140 (DMList.previewLength).
    static func plainText(_ body: String, limit: Int = 80) -> String {
        var text = body
        func replace(_ pattern: String, _ template: String = "") {
            text = text.replacingOccurrences(of: pattern, with: template, options: .regularExpression)
        }
        // M15g: a table becomes its cell text (separator rows vanish, pipes become spaces).
        replace(#"(?m)^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$"#)
        text = text.split(separator: "\n", omittingEmptySubsequences: false).map { line -> String in
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            guard trimmed.hasPrefix("|"), trimmed.hasSuffix("|") else { return String(line) }
            return BodyTokenizer.splitTableRow(trimmed).joined(separator: " ")
        }.joined(separator: "\n")
        // Line markers: code fences, headings, quotes and list items (on every line, not only the first).
        replace(#"(?m)^```[A-Za-z0-9_+#.-]*\s*$"#)
        replace(#"(?m)^#{1,4}\s+"#)
        replace(#"(?m)^>\s?"#)
        replace(#"(?m)^\s*(?:[-*•]|\d{1,3}\.)\s+"#)
        // Bold, italics, strikes, code and links keep their text (the web and Android; parity audit 2026-09-29). M107: the
        // markers are those the tokenizer reads (apps/shared/inline-format.json), not patterns of their own.
        text = text.split(separator: "\n", omittingEmptySubsequences: false)
            .map { BodyTokenizer.tokenizeInline(String($0)).map(BodyTokenizer.inlineText).joined() }
            .joined(separator: "\n")
        replace(#"\s*\n+\s*"#, " ")
        let line = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return line.count > limit ? String(line.prefix(max(limit - 1, 0))) + "…" : line
    }

    static let groupWindow: TimeInterval = 5 * 60
    private static var weekdays: [String] { AppDates.weekdaysSundayFirst }

    /// 今日 / 昨日 / 9月26日 (金) / 2025年12月31日 (水)
    static func dayLabel(_ date: Date, now: Date = Date(), calendar: Calendar = .current) -> String {
        if calendar.isDate(date, inSameDayAs: now) { return tr("今日") }
        if let yesterday = calendar.date(byAdding: .day, value: -1, to: now), calendar.isDate(date, inSameDayAs: yesterday) { return tr("昨日") }
        let parts = calendar.dateComponents([.year, .month, .day, .weekday], from: date)
        let md = tr("\(parts.month ?? 0)月\(parts.day ?? 0)日 (\(weekdays[max(0, (parts.weekday ?? 1) - 1) % 7]))")
        return parts.year == calendar.component(.year, from: now) ? md : tr("\(String(parts.year ?? 0))年\(md)")
    }

    static func timeLabel(_ iso: String) -> String {
        guard let date = parseIsoDate(iso) else { return tr("送信中…") }
        return date.formatted(date: .omitted, time: .shortened)
    }

    /// MOBILE_POLISH.md C3: the thread line's 「最終返信 今日 14:05」 (「昨日 14:05」, 「9月26日 (金) 14:05」): the day
    /// separator's words and a 24-hour zero-padded time whatever the region, as the web's `lastReplyLabel`. Nil when the
    /// time does not parse.
    static func lastReplyLabel(_ iso: String, now: Date = Date(), calendar: Calendar = .current) -> String? {
        guard let date = parseIsoDate(iso) else { return nil }
        let parts = calendar.dateComponents([.hour, .minute], from: date)
        return tr("最終返信 \(dayLabel(date, now: now, calendar: calendar)) ") + String(format: "%02d:%02d", parts.hour ?? 0, parts.minute ?? 0)
    }

    /// 「2026年10月1日 (木) 14:30」 whatever the device's region (an English region gave 「October 1, 2026 at 2:30 PM」).
    static func fullLabel(_ iso: String, calendar: Calendar = .current) -> String {
        guard let date = parseIsoDate(iso) else { return "" }
        return fullLabel(date, calendar: calendar)
    }

    static func fullLabel(_ date: Date, calendar: Calendar = .current) -> String {
        fullLabelFormatter(calendar).string(from: date)
    }

    private static func fullLabelFormatter(_ calendar: Calendar) -> DateFormatter {
        let formatter = DateFormatter()
        formatter.locale = UILanguage.shared.locale
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = calendar.timeZone
        formatter.dateFormat = tr("y年M月d日 (E) H:mm")
        return formatter
    }

    /// 「Toru Kano」→ TK, 「かのう」→ か.
    static func initials(_ name: String) -> String { InitialsAvatar.initials(name) }

    /// Stable hue in 0..<1 per user id (same colour on every device and client).
    static func hue(_ id: String) -> Double { Double(InitialsAvatar.hue(id)) / 360 }

    /// M47 「連続した投稿をまとめる」 (自分 → 表示, this device only, off by default): off, every post in a channel, a DM
    /// or a thread shows its picture, name and time; on, a run of posts from one person shows them once.
    static let groupingKey = "groupConsecutivePosts"

    /// Whether `message` (posted at `at`) goes under `previous` without its header: the same sender within
    /// `groupWindow`, both posted by a person (a system row keeps its header and cuts the run). Callers pass nil for
    /// `previous` where a run is cut (a day separator, the unread divider).
    static func continues(_ message: MessageState, at: Date, after previous: MessageState?) -> Bool {
        guard let previous, previous.senderId == message.senderId, previous.type == "user", message.type == "user",
              let previousAt = parseIsoDate(previous.createdAt) else { return false }
        return abs(at.timeIntervalSince(previousAt)) < groupWindow
    }

    static func build(
        _ messages: [MessageState],
        firstUnreadAfterSeq: Int?,
        meId: String?,
        grouping: Bool,
        now: Date = Date(),
        calendar: Calendar = .current
    ) -> [TimelineItem] {
        var items: [TimelineItem] = []
        items.reserveCapacity(messages.count + 8)
        var previous: MessageState?
        var previousDay: Date?
        var unreadPlaced = false
        for message in messages {
            let at = parseIsoDate(message.createdAt) ?? now
            let day = calendar.startOfDay(for: at)
            if day != previousDay {
                items.append(.date(label: dayLabel(at, now: now, calendar: calendar), key: "date:\(day.timeIntervalSince1970)"))
                previousDay = day
                previous = nil
            }
            if !unreadPlaced, let after = firstUnreadAfterSeq, let seq = message.seq, seq > after, message.senderId != meId {
                items.append(.unread)
                unreadPlaced = true
                previous = nil
            }
            // A reply also sent to the channel (M15c) keeps its own header. Pending messages group like sent ones:
            // my second message must not show the header until the server confirms it and then drop it.
            let compact = grouping && !message.isReply && !(previous?.isReply ?? false) && continues(message, at: at, after: previous)
            items.append(.message(message, compact: compact))
            previous = message
        }
        return items
    }

    /// The list's rows: each day separator goes onto the row after it (the 「新着メッセージ」 divider or a message).
    static func rows(_ items: [TimelineItem]) -> [TimelineRow] {
        var rows: [TimelineRow] = []
        rows.reserveCapacity(items.count)
        var day: String?
        for item in items {
            if case .date(let label, _) = item {
                day = label
                continue
            }
            rows.append(TimelineRow(item: item, day: day))
            day = nil
        }
        return rows
    }

    /// M47: the replies of a thread shown under the one before them (their ids), by the timeline's rule; a new day and
    /// the 「新しい返信」 divider cut a run as the separators do in the channel. The first reply always has its header
    /// (the reply count is between it and the parent), and so does the parent.
    static func threadCompactIds(_ replies: [MessageState], firstUnreadId: String?, grouping: Bool,
                                 now: Date = Date(), calendar: Calendar = .current) -> Set<String> {
        guard grouping else { return [] }
        var ids: Set<String> = []
        var previous: MessageState?
        for reply in replies {
            let at = parseIsoDate(reply.createdAt) ?? now
            if let before = previous, reply.id == firstUnreadId
                || calendar.startOfDay(for: at) != calendar.startOfDay(for: parseIsoDate(before.createdAt) ?? now) {
                previous = nil
            }
            if continues(reply, at: at, after: previous) { ids.insert(reply.id) }
            previous = reply
        }
        return ids
    }

    /// "HH:mm までミュート" while a mute is active, otherwise nil.
    static func muteLabel(_ mutedUntil: String?, now: Date = Date()) -> String? {
        guard let mutedUntil, let until = parseIsoDate(mutedUntil), until > now else { return nil }
        return tr("\(until.formatted(Date.FormatStyle(date: .omitted, time: .shortened).locale(UILanguage.shared.locale))) までミュート")
    }
}

/// SYNC_PROTOCOL.md §10.1–§10.3 (M17): whether the reader's first unread row is held, and what the channel and thread
/// views do about it. The same pure rules in every client.
enum ReadGate {
    /// The largest unread count that gets 「最初の未読へ」 while the range is not loaded yet (rows held at once stay near
    /// the planned retention).
    static let unreadJumpMax = 500
    static let jumpPageSize = 200
    /// A safety valve per press (rows that are not counted as unread, such as system messages, can be many).
    static let jumpMaxPages = 4

    /// Every timeline row with seq > m is held: the window is contiguous from the newest page (§7.3). Conservative, as
    /// seqs skip over thread replies.
    static func covers(_ oldestLoadedSeq: Int?, _ m: Int) -> Bool {
        oldestLoadedSeq == 0 || (oldestLoadedSeq.map { $0 <= m + 1 } ?? false)
    }

    /// Visible-range read marks may move the position: nothing is unread, or every unread row is held. `covers` sees only
    /// the older end; the newer end is held once the window has caught up to last_seq. Until then (bootstrap raised
    /// last_seq after the app was away, a catch-up on its way or failed) the unread rows may not be here at all.
    static func readRangeReady(_ channel: ChannelState) -> Bool {
        channel.unreadCount == 0 || (covers(channel.oldestLoadedSeq, channel.lastReadSeq) && reachesNewest(channel))
    }

    /// The window has caught up to the channel's newest seq (§7.3): no row after it is missing.
    static func reachesNewest(_ channel: ChannelState) -> Bool {
        channel.syncedSeq.map { $0 >= channel.lastSeq } ?? false
    }

    /// The kind of row the server counts, alive or not: someone else's row in the timeline, a "user" one or (M246) a
    /// line that added me. The vectors are apps/shared/unread-count-rules.json, shared with the desktop and Android.
    static func countableRow(_ message: MessageOut, meId: String?) -> Bool {
        countableRow(senderId: message.senderId, type: message.type, parentId: message.parentId, alsoInChannel: message.alsoInChannel,
                     systemEvent: message.systemEvent, meId: meId)
    }

    static func countableRow(senderId: String, type: String, parentId: String?, alsoInChannel: Bool, systemEvent: SystemEvent?,
                             meId: String?) -> Bool {
        guard senderId != meId, parentId == nil || alsoInChannel else { return false }
        return type == "user" || (type == "system" && addedMe(systemEvent, meId: meId))
    }

    /// M246: the system lines that put the reader in the conversation (someone added them, a merge brought them).
    static let addedMeKinds: Set<String> = ["members_added", "channels_merged"]

    /// M246 (SYNC_PROTOCOL.md §10.1 12.): a line that added me (「A が B を追加しました」, a merge's 「… が加わりました」):
    /// unread to me like one message without a mention (bold, no badge number), so a channel someone put me in shows up.
    static func addedMe(_ event: SystemEvent?, meId: String?) -> Bool {
        guard let meId, let event else { return false }
        return addedMeKinds.contains(event.kind) && event.userIds.contains(meId)
    }

    /// A conversation's counts after a deletion (SYNC_PROTOCOL.md §10.6). `refetch`: the counts cannot be told here, ask
    /// the server (PUT /channels/{id}/read {last_read_seq: 0}).
    struct DeleteCounts: Equatable {
        var unread: Int
        var mentions: Int
        var firstUnreadAt: String?
        var refetch: Bool
    }

    /// §10.6 (2026-10-09, a DM or a mention deleted before it was read kept its badge): what a message.deleted takes off
    /// the conversation's counts, before the tombstone replaces the held row. `countedTo` is the channel's last seq before
    /// the event (the counts cover every change up to it); `held` the row this device holds (nil: not held), `mentionsMe`
    /// by the live rule. The vectors are apps/shared/unread-delete-rules.json, shared with Desktop / Web and Android.
    static func countsAfterDelete(lastReadSeq: Int, countedTo: Int, unread: Int, mentions: Int, firstUnreadAt: String?, eventSeq: Int,
                                  message: MessageOut, held: (deleted: Bool, mentionsMe: Bool)?, meId: String?) -> DeleteCounts {
        let same = DeleteCounts(unread: unread, mentions: mentions, firstUnreadAt: firstUnreadAt, refetch: false)
        if eventSeq <= countedTo || !countableRow(message, meId: meId) || message.seq <= lastReadSeq || held?.deleted == true || unread <= 0 { return same }
        let left = unread - 1
        if left == 0 { return DeleteCounts(unread: 0, mentions: 0, firstUnreadAt: nil, refetch: false) }
        let mentionsLeft = held.map { max(0, mentions - ($0.mentionsMe ? 1 : 0)) } ?? mentions
        let refetch = (held == nil && mentions > 0) || firstUnreadAt == message.createdAt
        return DeleteCounts(unread: left, mentions: mentionsLeft, firstUnreadAt: firstUnreadAt, refetch: refetch)
    }

    /// The row the 「新着メッセージ」 divider precedes: the first confirmed row past `afterSeq` from someone else.
    static func firstUnreadRow(_ rows: [MessageState], afterSeq: Int, meId: String?) -> MessageState? {
        rows.first { ($0.seq.map { $0 > afterSeq } ?? false) && $0.senderId != meId }
    }

    /// The divider stays at the position captured when the channel opened (or the one held by 「ここから未読にする」),
    /// and is drawn only when every row after it is held: at the top of a partial window it would be a lie.
    static func dividerMark(held: Int?, captured: Int?, oldestLoadedSeq: Int?) -> Int? {
        guard let mark = held ?? captured, covers(oldestLoadedSeq, mark) else { return nil }
        return mark
    }

    /// Visible-range marking starts once the first unread row has been on screen with the range held (or there is
    /// nothing unread), and stops again whenever the range is not held.
    static func nextAnchored(_ previous: Bool, unreadCount: Int, ready: Bool, firstUnread: MessageState?, visibleMessageIds: Set<String>) -> Bool {
        if unreadCount == 0 { return true }
        if !ready { return false }
        if previous { return true }
        return firstUnread.map { visibleMessageIds.contains($0.id) } ?? true
    }

    /// The list is past the first unread row while that row is not on screen at all: rows arrived while the reader was
    /// not looking (another app, the thread sheet, offline) and the list followed the bottom, a catch-up or a reload
    /// filled in rows, or a scroll has not landed yet. The rows on screen are then below unread rows never shown, and
    /// marking them would skip those (§10). A row still partly on screen was seen: reading down keeps the anchor.
    static func passedUnseen(_ firstUnread: MessageState?, visibleSeqs: [Int], onScreenIds: Set<String>) -> Bool {
        guard let first = firstUnread, let seq = first.seq, let top = visibleSeqs.min(), seq < top else { return false }
        return !onScreenIds.contains(first.id)
    }

    static func jumpButtonShown(ready: Bool, unreadCount: Int) -> Bool { ready || unreadCount <= unreadJumpMax }

    /// 「ここから未読にする」 on the row with `seq` (§10.1 10.): moving the position back is always offered; moving it
    /// forward reads the rows before `seq`, so only while every unread row is held (unread rows this device never loaded
    /// would be read on every device otherwise).
    static func markUnreadOffered(_ channel: ChannelState, seq: Int) -> Bool { seq - 1 <= channel.lastReadSeq || readRangeReady(channel) }

    /// The read position a view captures for its 「新着メッセージ」 divider when it opens, or comes back from the search
    /// context (§10.1 4.); nil when nothing is unread.
    static func openMark(_ channel: ChannelState) -> Int? { channel.unreadCount > 0 ? channel.lastReadSeq : nil }

    /// Where 「新しい返信」 goes for this open of a thread, like the channel's divider: my read position when the thread
    /// became ready, only when a reply from someone else was unread then; nil = no divider. Taken from the live position
    /// instead, the divider showed and went at once as the replies were read (tester, 2026-09-30; Android and the
    /// desktop take it the same way).
    static func threadDividerMark(_ replies: [MessageState], lastReadSeq: Int, meId: String?) -> Int? {
        replies.contains { ($0.seq ?? 0) > lastReadSeq && $0.senderId != meId } ? lastReadSeq : nil
    }

    /// An opening conversation keeps its rows hidden until they are final and where they will stay (2026-10-02: the held
    /// rows showed at once, then the open's catch-up changed them — reactions, replies, edits since the app last looked —
    /// and the placement or the landing on the first unread row moved them, a jolt or two as the channel opened). Hidden
    /// while connecting (the bootstrap and the catch-up are on their way), while the placement waits for its catch-up,
    /// when it is going to land (`landsOnOpen`, before it is placed) and while it lands. Never in the search context
    /// (it opens on its hit) nor for an empty list; the view shows the rows after at most 3 s whatever happens.
    static func hidesOpeningRows(hasRows: Bool, focused: Bool, placed: Bool, connecting: Bool, waits: Bool, landsOnOpen: Bool,
                                 landing: Bool) -> Bool {
        guard hasRows, !focused else { return false }
        if connecting { return true }
        return placed ? landing : waits || landsOnOpen
    }

    /// §10.1 4.: a channel opened while its catch-up is on its way (connecting or online, the window short of last_seq)
    /// is placed once the catch-up is in, as the first unread row may be in it. Not when offline (nothing comes), once
    /// the reader has scrolled, or after the wait (3 s) is over.
    static func placementWaits(_ channel: ChannelState, status: EngineStatus?, userScrolled: Bool, waitOver: Bool) -> Bool {
        channel.isMember && catchingUp(channel, status: status) && !userScrolled && !waitOver
    }

    /// The window has not caught up to last_seq while connected (or connecting): a catch-up is on its way.
    static func catchingUp(_ channel: ChannelState, status: EngineStatus?) -> Bool {
        (status == .online || status == .connecting) && !reachesNewest(channel)
    }

    /// 「新着 N 件」: rows from others after `seenSeq` (the read position at open, or the newest row seen at the bottom).
    /// Every row it counts is held: a view whose unread rows are not all held opens at the bottom and sees them (§10.1 7.).
    static func newBelow(_ rows: [MessageState], seenSeq: Int?, meId: String?) -> Int {
        guard let seenSeq else { return 0 }
        return rows.filter { ($0.seq ?? 0) > seenSeq && $0.senderId != meId }.count
    }

    /// Where a tap on 「新着 N 件」 / ↓ takes the list.
    enum NewRowsJump: Equatable {
        /// The first of the N rows at the top of the screen (`scrollId`: the 「新着メッセージ」 divider when it is right
        /// above the row, else the row's key; `rowId` is the message, for its frame).
        case firstNew(scrollId: String, rowId: String)
        /// The newest edge.
        case newest
    }

    /// 「新着 N 件」 goes to the first of the N rows, not to the newest one, so nothing is passed unseen (Slack; testers,
    /// build 110). With that row already on screen (the second tap, or a landing that put it there) it goes on to the
    /// newest edge; with nothing new (the plain ↓) straight there. The first new row above the screen (older than every
    /// row on it: the reader scrolled on past it, while `seenSeq` moves only at the newest edge) is never scrolled
    /// back to; the jump goes on to the first new row below the screen (newer than every row on it), or to the newest
    /// edge when there is none. Android's Timeline.newRowsTarget is the same.
    static func newRowsJump(_ items: [TimelineItem], seenSeq: Int?, meId: String?, onScreenIds: Set<String>) -> NewRowsJump {
        guard let seenSeq else { return .newest }
        let onScreenSeqs = items.compactMap { item -> Int? in
            guard case .message(let message, _) = item, onScreenIds.contains(message.id) else { return nil }
            return message.seq
        }
        var previous: TimelineItem?
        var passed = false
        for item in items {
            defer { if case .date = item {} else { previous = item } }
            guard case .message(let message, _) = item, let seq = message.seq, seq > seenSeq, message.senderId != meId else { continue }
            if passed {
                // After a first new row above the screen: the first one below it.
                if let bottom = onScreenSeqs.max(), seq > bottom { return .firstNew(scrollId: message.rowKey, rowId: message.id) }
                continue
            }
            if onScreenIds.contains(message.id) { return .newest }
            if let top = onScreenSeqs.min(), seq < top {
                passed = true
                continue
            }
            if case .unread = previous { return .firstNew(scrollId: TimelineItem.unread.id, rowId: message.id) }
            return .firstNew(scrollId: message.rowKey, rowId: message.id)
        }
        return .newest
    }

    /// Being at the bottom sees the newest row, but only once the view is placed and no landing is on its way (§10.1
    /// 7.): the list starts at the bottom before it is placed, and counting that as seen would make 「新着 N 件」 0 for
    /// a view that opens at the divider.
    static func seenAtBottom(_ seenSeq: Int?, rows: [MessageState], placed: Bool) -> Int? {
        guard placed, let newest = rows.compactMap(\.seq).max(), newest > (seenSeq ?? 0) else { return seenSeq }
        return newest
    }

    /// §10.1 7.: a view the reader scrolled before it was placed stays where it is. 「新着 N 件」 then counts from the
    /// divider when every row after it is held, and otherwise from the newest row: rows past a partial range are never
    /// counted as if they were all the unread ones.
    static func seenLeftInPlace(_ rows: [MessageState], dividerMark: Int?) -> Int? {
        dividerMark ?? rows.compactMap(\.seq).max()
    }

    /// Only this device's own top-level post, while it is still pending, takes the timeline to the bottom (§10.1 11.).
    /// Replies (also sent to the channel or not), posts from my other devices and scheduled ones follow the bottom like
    /// anyone else's: jumping there would pass unread rows unseen.
    static func ownPendingPost(_ row: MessageState?, meId: String?) -> Bool {
        guard let row, let meId else { return false }
        return row.pending && row.senderId == meId && row.parentId == nil
    }

    /// 「10:23」 today, 「昨日 23:05」, otherwise the day separator's words and the time. Always 24 h and zero-padded,
    /// whatever the locale; nil when the timestamp does not parse.
    static func sinceLabel(_ iso: String, now: Date = Date(), calendar: Calendar = .current) -> String? {
        guard let date = parseIsoDate(iso) else { return nil }
        let parts = calendar.dateComponents([.hour, .minute], from: date)
        let time = String(format: "%02d:%02d", parts.hour ?? 0, parts.minute ?? 0)
        if calendar.isDate(date, inSameDayAs: now) { return time }
        if let yesterday = calendar.date(byAdding: .day, value: -1, to: now), calendar.isDate(date, inSameDayAs: yesterday) { return tr("昨日 ") + time }
        return Timeline.dayLabel(date, now: now, calendar: calendar) + " " + time
    }

    /// 「未読 2,000 件 · 10:23 以降」; the count is the server's, grouped with ASCII commas in any locale.
    static func bannerText(_ count: Int, firstUnreadAt: String?, now: Date = Date(), calendar: Calendar = .current) -> String {
        let since = firstUnreadAt.flatMap { sinceLabel($0, now: now, calendar: calendar) }
        return tr("未読 \(group3(count)) 件") + (since.map { tr(" · \($0) 以降") } ?? "")
    }

    static func group3(_ n: Int) -> String {
        let digits = Array(String(n.magnitude))
        var out = n < 0 ? "-" : ""
        for (index, digit) in digits.enumerated() {
            if index > 0 && (digits.count - index) % 3 == 0 { out.append(",") }
            out.append(digit)
        }
        return out
    }

    /// The unread banner at the top of a conversation (§10.1 5.); nil = hidden.
    struct Banner: Equatable {
        var text: String
        /// 「最初の未読へ」 is offered (「既読にする」 always is).
        var jump: Bool
        /// 「読み込み中…」 replaces both buttons.
        var loading: Bool
        /// Both buttons are disabled while offline.
        var enabled: Bool
    }

    /// `firstUnreadHeld`: a row from someone else past the read position is held. While a catch-up is on its way and
    /// none is, the banner stays hidden: the unread rows are coming, and it would flash on every reconnect.
    static func banner(_ channel: ChannelState, focused: Bool, positioned: Bool, anchored: Bool, held: Bool, jumping: Bool, status: EngineStatus?,
                       firstUnreadHeld: Bool = true, now: Date = Date(), calendar: Calendar = .current) -> Banner? {
        guard !focused, positioned, channel.unreadCount > 0, !anchored, !held else { return nil }
        if !firstUnreadHeld && catchingUp(channel, status: status) { return nil }
        return Banner(text: bannerText(channel.unreadCount, firstUnreadAt: channel.firstUnreadAt, now: now, calendar: calendar),
                      jump: jumpButtonShown(ready: readRangeReady(channel), unreadCount: channel.unreadCount), loading: jumping, enabled: status == .online)
    }

    /// Where a view scrolls when it opens: a list row key, or the bottom (newest).
    enum Target: Equatable {
        case center(String)
        case top(String)
        case bottom
    }

    /// §10.1 4.: a search / permalink hit in the middle; otherwise the divider's row at the top when it can be drawn;
    /// otherwise the newest row. Rows are keyed by rowKey and targets named by message id, so lookups go through the
    /// message (§10.3).
    static func openTarget(_ rows: [MessageState], focusId: String?, mark: Int?, meId: String?) -> Target {
        if let focusId { return .center(rows.first { $0.id == focusId }?.rowKey ?? focusId) }
        if let mark, let first = firstUnreadRow(rows, afterSeq: mark, meId: meId) { return .top(first.rowKey) }
        return .bottom
    }

    /// §10.2: a thread positions the same way once its replies and read position are known.
    static func threadTarget(_ replies: [MessageState], focusId: String?, lastReadSeq: Int, meId: String?) -> Target {
        openTarget(replies, focusId: focusId, mark: lastReadSeq, meId: meId)
    }
}

/// The read anchor of one open view (§10.1 2. for a channel, §10.2 for a thread), kept out of the views so the order of
/// events can be tested: visible rows mark read only while anchored, and nothing is judged while a positioning scroll
/// is on its way (the frames still describe the old viewport).
struct ReadAnchor: Equatable {
    /// A scroll that brings the first unread row to the top (opening at the divider, 「最初の未読へ」).
    struct Landing: Equatable {
        /// The row's message id (frames are keyed by it) and its list key (what is scrolled to), §10.3.
        let rowId: String
        let rowKey: String
        /// Tells two landings on the same row apart, so the scroll runs again.
        let serial: Int
    }

    private(set) var anchored = false
    private(set) var landing: Landing?
    private var serial = 0

    /// The unread banner is hidden while anchored, and while a landing is on its way (it would flash).
    var hidesBanner: Bool { anchored || landing != nil }

    /// Opened, or back from the search context: the first unread row has to be seen again.
    mutating func reset() {
        anchored = false
        landing = nil
    }

    /// The read position went down (「ここから未読にする」 here or on another device, bootstrap), or a hold ended
    /// without a read: the rows on screen may be past unread rows that were never shown.
    mutating func positionLowered() { anchored = false }

    mutating func land(on row: MessageState) {
        serial += 1
        landing = Landing(rowId: row.id, rowKey: row.rowKey, serial: serial)
    }

    /// The landing scroll is over, wherever it ended: the next look judges from real frames.
    mutating func landed() { landing = nil }

    /// One look at the screen; returns the seq visible rows may mark read. `unreadCount` is the channel's (nil for a
    /// thread, whose count says nothing about the rows held), `ready` whether every unread row is held, `visible` the
    /// rows passing the visibility predicate, `onScreenIds` the message ids of rows at least partly on screen.
    mutating func observe(unreadCount: Int?, ready: Bool, firstUnread: MessageState?, visible: [MessageState], onScreenIds: Set<String>) -> Int? {
        guard landing == nil else { return nil }
        let ids = Set(visible.map(\.id))
        var next = if let unreadCount {
            ReadGate.nextAnchored(anchored, unreadCount: unreadCount, ready: ready, firstUnread: firstUnread, visibleMessageIds: ids)
        } else {
            ready && (anchored || firstUnread.map { ids.contains($0.id) } ?? true)
        }
        let seqs = visible.compactMap(\.seq)
        if next, unreadCount != 0, ReadGate.passedUnseen(firstUnread, visibleSeqs: seqs, onScreenIds: onScreenIds) { next = false }
        anchored = next
        return next ? seqs.max() : nil
    }
}

/// M25: scrolling up to the top of the loaded range loads the page before it by itself, as on Android (its 「older」
/// item), in place of the 「以前のメッセージを読み込む」 button; the reader's place is kept while the page goes in
/// above. The rules are pure so their order can be tested.
enum OlderPaging {
    /// The progress row at the top of the list is on screen: its real frame in the list's visible coordinates (0 at the
    /// top), not onAppear, which LazyVStack also sends for rows it builds just outside the screen.
    static func topShown(_ frame: CGRect?, viewportHeight: CGFloat) -> Bool {
        guard let frame, viewportHeight > 0 else { return false }
        return frame.maxY > 0 && frame.minY < viewportHeight
    }

    /// Whether the page before the window loads now: there is one and the window has been read (§7.3), online, the
    /// normal conversation (not the search context), the view placed and no landing on the first unread row on its way
    /// (§10.1 4./6.: its frames would be judged from the wrong place, and rows put in above would move it), nothing else
    /// loading, the list at rest (never under the reader's finger, nor while it glides), and the top row on screen. A
    /// list that fills the screen and was not scrolled never has that row on screen, so opening a channel loads
    /// nothing; a short one loads until it fills the screen or the channel has nothing older (Android does the same).
    static func shouldLoad(_ channel: ChannelState?, topRow: CGRect?, viewportHeight: CGFloat, status: EngineStatus?, focused: Bool,
                           placed: Bool, landing: Bool, busy: Bool, moving: Bool) -> Bool {
        guard let channel, channel.hasOlder, channel.syncedSeq != nil, status == .online else { return false }
        guard !focused, placed, !landing, !busy, !moving else { return false }
        return topShown(topRow, viewportHeight: viewportHeight)
    }
}
