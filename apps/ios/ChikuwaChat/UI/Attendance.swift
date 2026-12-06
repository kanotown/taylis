import Foundation

/// M140 (docs/PRESENCE.md): 「在室状況」's rules — the same as the web's ui/attendance.ts.
///
/// The board groups people by state, the states in kind order (in_room → on_site → off_site → gone), the workspace's
/// states before personal ones, each in its order; people without a row are 「未設定」 at the end. 「在室 n 人」 counts the
/// in_room kind.
enum AttendanceRules {
    static let kinds = ["in_room", "on_site", "off_site", "gone"]

    static func kindLabel(_ kind: String) -> String {
        switch kind {
        case "in_room": tr("在室（部屋にいる）")
        case "on_site": tr("敷地内（学内・社内）")
        case "off_site": tr("外出（学外・社外）")
        default: tr("不在（帰宅など）")
        }
    }

    /// The roles of people (not guests, not bots): M142 「運営」 (manager) is one (docs/ROLES.md §1).
    static let personRoles: Set<String> = ["admin", "manager", "member"]

    /// Who can be on the board: active people, not guests, not bots (the server's rule).
    static func onBoard(_ user: UserPublic) -> Bool {
        user.deactivatedAt == nil && personRoles.contains(user.role)
    }

    /// Whether this person sees 在室状況 at all: never a guest or a bot, and only while the board is on.
    static func visible(board: AttendanceBoardOut?, role: String?) -> Bool {
        board?.enabled == true && personRoles.contains(role ?? "")
    }

    /// My buttons (and the quick switch's rows): the workspace's states, then mine (deleted ones are not offered), each in
    /// its order; with my home place, the other places' states after the rest of the workspace's (M240,
    /// AttendancePlaces.buttons).
    static func myChoices(_ board: AttendanceBoardOut, me: String?) -> [AttendanceStateOut] {
        AttendancePlaces.buttons(board.states, me: me, homePlace: board.homePlace)
    }

    /// My own states (the editor).
    static func myOwnStates(_ board: AttendanceBoardOut, me: String?) -> [AttendanceStateOut] {
        guard let me else { return [] }
        return board.states.filter { !$0.archived && $0.ownerId == me }.sorted(by: byPosition)
    }

    static func entry(_ board: AttendanceBoardOut?, _ userId: String?) -> AttendanceEntryOut? {
        guard let userId else { return nil }
        return board?.entries.first { $0.userId == userId }
    }

    static func state(_ board: AttendanceBoardOut?, _ stateId: String?) -> AttendanceStateOut? {
        guard let stateId else { return nil }
        return board?.states.first { $0.id == stateId }
    }

    /// The chip next to a name: the person's state and row, nil while the board is off or they have none.
    static func chip(_ board: AttendanceBoardOut?, _ userId: String) -> (state: AttendanceStateOut, entry: AttendanceEntryOut)? {
        guard let entry = entry(board, userId), let state = state(board, entry.stateId) else { return nil }
        return (state, entry)
    }

    /// The button's look: pressed when it is my current state.
    static func isSelected(_ state: AttendanceStateOut, mine: AttendanceEntryOut?) -> Bool { mine?.stateId == state.id }

    /// The note a button press sends: pressing my current state keeps my note, another state starts without one.
    static func noteForChoice(_ state: AttendanceStateOut, mine: AttendanceEntryOut?) -> String? {
        isSelected(state, mine: mine) ? mine?.note : nil
    }

    /// The note field's value to send (blank = none, at most 100 characters).
    static func cleanNote(_ text: String) -> String? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : String(trimmed.prefix(100))
    }

    struct Person: Equatable {
        let user: UserPublic
        let entry: AttendanceEntryOut?
    }

    struct Group: Equatable, Identifiable {
        /// nil = 「未設定」.
        let state: AttendanceStateOut?
        var people: [Person]
        var id: String { state?.id ?? "unset" }
    }

    private static func byPosition(_ a: AttendanceStateOut, _ b: AttendanceStateOut) -> Bool {
        a.position != b.position ? a.position < b.position : a.label.compare(b.label, locale: japanese) == .orderedAscending
    }

    private static let japanese = Locale(identifier: "ja")

    static func stateOrder(_ a: AttendanceStateOut, _ b: AttendanceStateOut) -> Bool {
        let ka = kinds.firstIndex(of: a.kind) ?? kinds.count, kb = kinds.firstIndex(of: b.kind) ?? kinds.count
        if ka != kb { return ka < kb }
        if (a.ownerId == nil) != (b.ownerId == nil) { return a.ownerId == nil }
        return byPosition(a, b)
    }

    /// The board's groups: states with people (in kind order; empty states left out), then 「未設定」. People by name;
    /// in a state, who came first first.
    static func groups(_ board: AttendanceBoardOut, users: some Sequence<UserPublic>) -> [Group] {
        let people = users.filter(onBoard).sorted { a, b in
            let order = a.displayName.compare(b.displayName, locale: japanese)
            return order != .orderedSame ? order == .orderedAscending : a.id < b.id
        }
        let byUser = Dictionary(board.entries.map { ($0.userId, $0) }, uniquingKeysWith: { _, last in last })
        var groups: [String: Group] = [:]
        var unset = Group(state: nil, people: [])
        for user in people {
            guard let entry = byUser[user.id], let state = state(board, entry.stateId) else {
                unset.people.append(Person(user: user, entry: nil))
                continue
            }
            groups[state.id, default: Group(state: state, people: [])].people.append(Person(user: user, entry: entry))
        }
        var ordered = groups.values.sorted { stateOrder($0.state!, $1.state!) }
        for index in ordered.indices {
            ordered[index].people = sortedBySince(ordered[index].people)
        }
        return unset.people.isEmpty ? ordered : ordered + [unset]
    }

    /// Stable: people who began at the same moment keep their name order.
    private static func sortedBySince(_ people: [Person]) -> [Person] {
        people.enumerated().sorted { a, b in
            let sa = a.element.entry?.since ?? "", sb = b.element.entry?.since ?? ""
            let da = parseIsoDate(sa), db = parseIsoDate(sb)
            if let da, let db, da != db { return da < db }
            if da == nil || db == nil, sa != sb { return sa < sb }
            return a.offset < b.offset
        }.map(\.element)
    }

    /// 「在室 n 人」: people on the board whose state is of the in_room kind.
    static func inRoomCount(_ board: AttendanceBoardOut, users: some Sequence<UserPublic>) -> Int {
        inRoomSummary(board, users: users).total
    }

    /// M240 (PRESENCE.md §12 P2–P4): 「在室 n 人」 and, with rooms in two places or more, each place's count — of the people
    /// on the board.
    static func inRoomSummary(_ board: AttendanceBoardOut, users: some Sequence<UserPublic>) -> AttendancePlaces.Summary {
        let present = Set(users.filter(onBoard).map(\.id))
        return AttendancePlaces.summary(board.states, stateIds: board.entries.filter { present.contains($0.userId) }.map(\.stateId))
    }

    /// The breakdown, 「日立 12・水戸 3」 (nil: none).
    static func breakdownText(_ summary: AttendancePlaces.Summary) -> String? {
        summary.places.map { AttendancePlaces.breakdownText($0) { tr("\($0)・\($1)") } }
    }

    /// 「在室 15 人（日立 12・水戸 3）」, or 「在室 15 人」 without a breakdown (P4).
    static func inRoomText(_ summary: AttendancePlaces.Summary) -> String {
        guard let breakdown = breakdownText(summary) else { return tr("在室 \(summary.total) 人") }
        return tr("在室 \(summary.total) 人（\(breakdown)）")
    }

    /// The home place picker's places (P5), shown only with a breakdown; nil: no picker.
    static func homePlaceChoices(_ board: AttendanceBoardOut?) -> [String]? {
        board.flatMap { AttendancePlaces.places($0.states) }
    }

    /// The picker's selection: my home place while it is one of the places, else 「指定しない」 (nil).
    static func homePlaceSelection(_ board: AttendanceBoardOut?) -> String? {
        guard let board, let home = board.homePlace, homePlaceChoices(board)?.contains(home) == true else { return nil }
        return home
    }

    /// 「9:15 から」 today, 「10/6 18:02 から」 earlier (the device's time zone).
    static func sinceLabel(_ since: String, now: Date = Date(), calendar: Calendar = .current) -> String {
        guard let at = parseIsoDate(since) else { return "" }
        let parts = calendar.dateComponents([.month, .day, .hour, .minute], from: at)
        let time = "\(parts.hour ?? 0):" + String(format: "%02d", parts.minute ?? 0)
        let when = calendar.isDate(at, inSameDayAs: now) ? time : "\(parts.month ?? 0)/\(parts.day ?? 0) \(time)"
        return tr("\(when) から")
    }

    /// A state as plain text: its name, with the emoji in front (「🟢 在室」) only when it has no icon this app draws
    /// (PRESENCE.md §2.1); where a picture can be drawn, AttendanceGlyph / AttendanceChip draw it.
    static func stateText(_ state: AttendanceStateOut) -> String {
        guard AttendanceIcons.symbol(state.icon) == nil, let emoji = state.emoji, !emoji.isEmpty else { return state.label }
        return "\(emoji) \(state.label)"
    }

    /// A new state's icon until one is picked: its kind's default state's (PRESENCE.md §2.1).
    static func defaultIcon(kind: String) -> String? { AttendanceIcons.defaults[kind] }

    /// The icon the own-state form sends: the picked one (`.some(nil)` = 「なし」), else (not picked) the kind's default.
    static func formIcon(picked: String??, kind: String) -> String? {
        if let picked { return picked }
        return defaultIcon(kind: kind)
    }

    // MARK: the quick switch (PRESENCE.md §7.1, §9.1)

    /// My state now (nil: none, or the board is off).
    static func myState(_ board: AttendanceBoardOut?, _ meId: String?) -> AttendanceStateOut? {
        state(board, entry(board, meId)?.stateId)
    }

    /// Whether the pill shows: while the board is on, never for a guest or a bot.
    static func pillVisible(board: AttendanceBoardOut?, role: String?) -> Bool { visible(board: board, role: role) }

    /// The pill's name: about 8 characters, cut with 「…」.
    static func pillText(_ label: String) -> String {
        label.count > 8 ? String(label.prefix(7)) + "…" : label
    }

    /// 「在室状況：学外」, or 「在室状況」 while I have no state.
    static func pillAccessibilityLabel(_ state: AttendanceStateOut?) -> String {
        guard let state else { return tr("在室状況") }
        return tr("在室状況：\(state.label)")
    }

    enum PillMode: Equatable { case full, icon, hidden }

    /// The workspace's name keeps at least this many characters before the pill gives way.
    static let nameMinCharacters = 4
    /// The icon-only pill's width and the space between the name and the pill (pt).
    static let pillIconWidth: CGFloat = 28
    static let pillGap: CGFloat = 6

    /// The home header title's room in a bar `barWidth` wide: the bar less the picture (left) and ⋯ (right) on both
    /// sides, as the title is centred. 0 = not measured yet.
    static func headerRoom(barWidth: CGFloat) -> CGFloat {
        barWidth > 0 ? max(0, barWidth - 2 * 68) : 0
    }

    /// How the pill fits beside the workspace's name in `room` (pt): whole while both fit, else only its icon (the name
    /// cut down to `nameMin` at most), else not at all. `room` 0 = not laid out yet: whole.
    static func pillMode(room: CGFloat, nameNatural: CGFloat, nameMin: CGFloat, full: CGFloat) -> PillMode {
        if room <= 0 { return .full }
        if room - nameNatural - pillGap >= full { return .full }
        if room - min(nameNatural, nameMin) - pillGap >= pillIconWidth { return .icon }
        return .hidden
    }

    /// Where a member row's name, the line under it (`@username · title`) and the person's chip go (NameChipLayout).
    struct NameChipPlacement: Equatable {
        var name: CGRect
        var subtitle: CGRect
        /// nil: no chip.
        var chip: CGRect?
        var size: CGSize
        /// The chip is beside the name (else on the second line, after the subtitle).
        var chipBesideName: Bool
    }

    /// What a chip moved under the name keeps of itself before the line's text is cut too, in chip heights (its icon and
    /// about three characters, at any text size).
    static let chipKeepsHeights: CGFloat = 4

    /// The channel details' member list (PRESENCE.md §9.1): the name keeps its natural width on one line, cut only when it
    /// alone is wider than `width`; the chip gives way first. Beside the name while both fit, else on the second line after
    /// the subtitle, cut with … there when the line is too narrow for both (down to `chipKeepsHeights`, then the subtitle
    /// is cut too). The sizes are the views' natural ones; `width` nil = their natural layout. A fixed-size chip squeezed
    /// the name instead, to one character per line or out of the row (iPhone, 2026-11-09).
    static func nameChipPlacement(width: CGFloat?, name: CGSize, subtitle: CGSize, chip: CGSize?, gap: CGFloat = pillGap) -> NameChipPlacement {
        let room = max(0, width ?? .infinity)
        let nameWidth = min(name.width, room)
        guard let chip, chip.width > 0 else {
            let subtitleWidth = min(subtitle.width, room)
            return NameChipPlacement(name: CGRect(x: 0, y: 0, width: nameWidth, height: name.height),
                                     subtitle: CGRect(x: 0, y: name.height, width: subtitleWidth, height: subtitle.height),
                                     chip: nil, size: CGSize(width: max(nameWidth, subtitleWidth), height: name.height + subtitle.height),
                                     chipBesideName: false)
        }
        if name.width + gap + chip.width <= room {
            let line = max(name.height, chip.height)
            let subtitleWidth = min(subtitle.width, room)
            return NameChipPlacement(name: CGRect(x: 0, y: (line - name.height) / 2, width: name.width, height: name.height),
                                     subtitle: CGRect(x: 0, y: line, width: subtitleWidth, height: subtitle.height),
                                     chip: CGRect(x: name.width + gap, y: (line - chip.height) / 2, width: chip.width, height: chip.height),
                                     size: CGSize(width: max(name.width + gap + chip.width, subtitleWidth), height: line + subtitle.height),
                                     chipBesideName: true)
        }
        let line = max(subtitle.height, chip.height)
        let lead = subtitle.width > 0 ? subtitle.width + gap : 0
        let chipWidth = max(0, min(chip.width, room, max(chip.height * chipKeepsHeights, room - lead)))
        let subtitleWidth = subtitle.width > 0 ? max(0, min(subtitle.width, room - chipWidth - gap)) : 0
        let chipX = subtitleWidth > 0 ? subtitleWidth + gap : 0
        return NameChipPlacement(name: CGRect(x: 0, y: 0, width: nameWidth, height: name.height),
                                 subtitle: CGRect(x: 0, y: name.height + (line - subtitle.height) / 2, width: subtitleWidth, height: subtitle.height),
                                 chip: CGRect(x: chipX, y: name.height + (line - chip.height) / 2, width: chipWidth, height: chip.height),
                                 size: CGSize(width: max(nameWidth, chipX + chipWidth), height: name.height + line),
                                 chipBesideName: false)
    }

    /// The quick switch sheet's height for its whole list (the states, the note, 「在室状況を開く」): the list's content
    /// and the insets around it (the navigation bar above, the home indicator below), rounded up to a point. 0 while
    /// the list has no content yet.
    static func quickSheetHeight(contentHeight: CGFloat, topInset: CGFloat, bottomInset: CGFloat) -> CGFloat {
        contentHeight > 0 ? (contentHeight + max(0, topInset) + max(0, bottomInset)).rounded(.up) : 0
    }

    /// attendance.updated (or my own change answered): the person's row replaced. `known` is false when its state is not
    /// on this board (someone's new own state): read the board again.
    static func applying(_ entry: AttendanceEntryOut, to board: AttendanceBoardOut) -> (board: AttendanceBoardOut, known: Bool) {
        var next = board
        if let index = next.entries.firstIndex(where: { $0.userId == entry.userId }) {
            next.entries[index] = entry
        } else {
            next.entries.append(entry)
        }
        return (next, board.states.contains { $0.id == entry.stateId })
    }
}
