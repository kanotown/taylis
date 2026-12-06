import Foundation

/// A state as the place rules read it (docs/PRESENCE.md §12): the app's AttendanceStateOut and the widget's
/// AttendanceWidgetState.
protocol AttendancePlaceState {
    var id: String { get }
    /// nil = the workspace's state; else the person whose own state it is.
    var ownerId: String? { get }
    var label: String { get }
    /// in_room / on_site / off_site / gone.
    var kind: String { get }
    /// M240: the workspace state's short place name (「日立」); nil = none (always nil on a personal state).
    var place: String? { get }
    var position: Int { get }
    var archived: Bool { get }
}

/// M240 (docs/PRESENCE.md §12): rooms in more than one place (two campuses). The per-place counts beside 「在室 n 人」
/// (P2–P4) and the order of my buttons around my home place (P5), the same for the app (AttendanceRules) and the
/// widget (AttendanceWidgetRules); compiled into both. AttendancePlacesTests runs apps/shared/attendance-places.json,
/// the cases every client shares.
enum AttendancePlaces {
    /// The kind counted as 「在室」.
    static let countedKind = "in_room"

    struct PlaceCount: Equatable {
        let place: String
        let count: Int
    }

    struct Summary: Equatable {
        /// The people in any in_room state (the workspace's or anyone's own, deleted ones too).
        let total: Int
        /// The places' counts in place order; nil = no breakdown (fewer than two places, P2).
        let places: [PlaceCount]?
    }

    /// A state's place: nil when it has none (a blank name counts as none). Names compare as written.
    static func place(_ state: some AttendancePlaceState) -> String? {
        guard let place = state.place, !place.isEmpty else { return nil }
        return place
    }

    /// P2: the places of the workspace's in_room states that are not deleted, each once, in the order of the first
    /// state that has it; nil while there are fewer than two (no breakdown, no home place, no reordering).
    static func places<S: AttendancePlaceState>(_ states: [S]) -> [String]? {
        var seen: [String] = []
        for state in states.filter({ $0.ownerId == nil && !$0.archived && $0.kind == countedKind }).sorted(by: byPosition) {
            if let place = place(state), !seen.contains(place) { seen.append(place) }
        }
        return seen.count >= 2 ? seen : nil
    }

    /// P3: `stateIds` is each counted person's current state (one per person; the caller leaves out who is not on the
    /// board). The total counts every in_room state; a place counts the people in the workspace's in_room states of that
    /// place — a deleted one too, while its place is one of the breakdown's — so an in_room state without a place and a
    /// personal one count in the total only.
    static func summary<S: AttendancePlaceState>(_ states: [S], stateIds: some Sequence<String>) -> Summary {
        let byId = Dictionary(states.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        var total = 0
        var counts: [String: Int] = [:]
        for id in stateIds {
            guard let state = byId[id], state.kind == countedKind else { continue }
            total += 1
            if state.ownerId == nil, let place = place(state) { counts[place, default: 0] += 1 }
        }
        return Summary(total: total, places: places(states).map { $0.map { PlaceCount(place: $0, count: counts[$0] ?? 0) } })
    }

    /// P5: my buttons — the workspace's states (not deleted) in their order, then my own ones in theirs. With a
    /// breakdown (P2) and my home place among its places, the states of the other places (a place that is not my home
    /// place, of any kind) move after the rest of the workspace's states, each group keeping its order. Otherwise (no
    /// home place, a name no state has any more) the administrator's order.
    static func buttons<S: AttendancePlaceState>(_ states: [S], me: String?, homePlace: String?) -> [S] {
        let live = states.filter { !$0.archived }
        var workspace = live.filter { $0.ownerId == nil }.sorted(by: byPosition)
        if let home = reorderingHome(states, homePlace: homePlace) {
            func elsewhere(_ state: S) -> Bool { place(state).map { $0 != home } ?? false }
            workspace = workspace.filter { !elsewhere($0) } + workspace.filter(elsewhere)
        }
        let mine = me.map { id in live.filter { $0.ownerId == id }.sorted(by: byPosition) } ?? []
        return workspace + mine
    }

    /// My home place when it reorders the buttons: one of the breakdown's places.
    static func reorderingHome<S: AttendancePlaceState>(_ states: [S], homePlace: String?) -> String? {
        guard let homePlace, let places = places(states), places.contains(homePlace) else { return nil }
        return homePlace
    }

    /// The breakdown as text, 「日立 12・水戸 3」: each place's name as the administrator wrote it and its count, joined by
    /// `join` (the UI language's 「%@・%@」).
    static func breakdownText(_ places: [PlaceCount], join: (String, String) -> String) -> String {
        let items = places.map { "\($0.place) \($0.count)" }
        guard let first = items.first else { return "" }
        return items.dropFirst().reduce(first, join)
    }

    private static let japanese = Locale(identifier: "ja")

    /// The states' order (AttendanceRules / AttendanceWidgetRules): position, then name.
    static func byPosition(_ a: some AttendancePlaceState, _ b: some AttendancePlaceState) -> Bool {
        a.position != b.position ? a.position < b.position : a.label.compare(b.label, locale: japanese) == .orderedAscending
    }
}
