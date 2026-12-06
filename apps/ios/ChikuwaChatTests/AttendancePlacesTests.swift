import SwiftUI
import WidgetKit
import XCTest
@testable import ChikuwaChat

/// M240 (docs/PRESENCE.md §12): rooms in more than one place. The per-place counts (P2–P4) and my buttons' order around
/// my home place (P5) against the cases every client shares (apps/shared/attendance-places.json) — the pure rules, then
/// the app's board and the widget's snapshot built from the same cases — and the new fields, the text, the call.
@MainActor
final class AttendancePlacesTests: XCTestCase {
    // MARK: the shared cases (apps/shared/attendance-places.json)

    private struct Fixture: Decodable {
        let cases: [Case]
    }

    private struct Case: Decodable {
        let name: String
        let homePlace: String?
        let states: [CaseState]
        /// [user id, state id].
        let entries: [[String]]
        let expect: Expect
    }

    private struct CaseState: Decodable, AttendancePlaceState {
        let id: String
        let ownerId: String?
        let kind: String
        let place: String?
        let position: Int
        let archived: Bool
        var label: String { id }
    }

    private struct Expect: Decodable {
        let places: [PlaceCountPair]?
        let total: Int
        let buttons: [String]
    }

    /// ["日立", 2].
    private struct PlaceCountPair: Decodable, Equatable {
        let place: String
        let count: Int

        init(from decoder: Decoder) throws {
            var c = try decoder.unkeyedContainer()
            place = try c.decode(String.self)
            count = try c.decode(Int.self)
        }

        init(_ count: AttendancePlaces.PlaceCount) {
            place = count.place
            self.count = count.count
        }
    }

    /// The person the cases call "me" (owner_id "me" = my own state).
    private let me = "me"

    private func fixture() throws -> [Case] {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/attendance-places.json")
        let cases = try JSON.snakeDecoder.decode(Fixture.self, from: Data(contentsOf: url)).cases
        XCTAssertGreaterThanOrEqual(cases.count, 8)
        return cases
    }

    func testTheSharedCases() throws {
        for c in try fixture() {
            let summary = AttendancePlaces.summary(c.states, stateIds: c.entries.map { $0[1] })
            XCTAssertEqual(summary.total, c.expect.total, c.name)
            XCTAssertEqual(summary.places?.map(PlaceCountPair.init), c.expect.places, c.name)
            XCTAssertEqual(AttendancePlaces.buttons(c.states, me: me, homePlace: c.homePlace).map(\.id), c.expect.buttons, c.name)
            // The picker offers the places exactly when there is a breakdown.
            XCTAssertEqual(AttendancePlaces.places(c.states), c.expect.places?.map(\.place), c.name)
        }
    }

    /// A case as the server would send it: a board, its people on the board.
    private func makeBoard(_ c: Case) -> (AttendanceBoardOut, [UserPublic]) {
        let states = c.states.map {
            AttendanceStateOut(id: $0.id, ownerId: $0.ownerId, label: $0.label, emoji: nil, color: "gray", kind: $0.kind,
                               position: $0.position, archived: $0.archived, place: $0.place)
        }
        let entries = c.entries.map { AttendanceEntryOut(userId: $0[0], stateId: $0[1], since: "2026-12-06T09:00:00Z", note: nil) }
        let users = Set(c.entries.map { $0[0] } + [me]).sorted().map {
            UserPublic(id: $0, username: $0, displayName: $0, role: "member", deactivatedAt: nil, createdAt: "", updatedAt: "")
        }
        return (AttendanceBoardOut(enabled: true, states: states, entries: entries, canPersonalize: true, homePlace: c.homePlace), users)
    }

    func testTheAppsBoardFollowsTheSharedCases() throws {
        for c in try fixture() {
            let (board, users) = makeBoard(c)
            let summary = AttendanceRules.inRoomSummary(board, users: users)
            XCTAssertEqual(summary.total, c.expect.total, c.name)
            XCTAssertEqual(AttendanceRules.inRoomCount(board, users: users), c.expect.total, c.name)
            XCTAssertEqual(summary.places?.map(PlaceCountPair.init), c.expect.places, c.name)
            // My buttons and the quick switch's rows.
            XCTAssertEqual(AttendanceRules.myChoices(board, me: me).map(\.id), c.expect.buttons, c.name)
            XCTAssertEqual(AttendanceRules.homePlaceChoices(board), c.expect.places?.map(\.place), c.name)
        }
    }

    func testTheWidgetFollowsTheSharedCases() throws {
        let workspace = Workspace(serverUrl: "https://lab.example.jp", name: "加納研", username: "kano")
        for c in try fixture() {
            let (board, users) = makeBoard(c)
            let snapshot = AppController.attendanceWidgetSnapshot(board: board, users: users, workspace: workspace, meId: me)
            XCTAssertEqual(snapshot.homePlace, c.homePlace, c.name)
            let summary = AttendanceWidgetRules.inRoomSummary(snapshot)
            XCTAssertEqual(summary.total, c.expect.total, c.name)
            XCTAssertEqual(AttendanceWidgetRules.inRoomCount(snapshot), c.expect.total, c.name)
            XCTAssertEqual(summary.places?.map(PlaceCountPair.init), c.expect.places, c.name)
            XCTAssertEqual(AttendanceWidgetRules.choices(snapshot).map(\.id), c.expect.buttons, c.name)
            // The medium widget's four buttons are the first four of those.
            XCTAssertEqual(AttendanceWidgetRules.mediumButtons(snapshot).map(\.id), Array(c.expect.buttons.prefix(4)), c.name)
        }
    }

    // MARK: the rules around the cases

    func testPeopleOffTheBoardAreNotCounted() throws {
        let c = try XCTUnwrap(fixture().first)
        let (board, users) = makeBoard(c)
        // u1 (in 日立) is now a guest: neither in the total nor in 日立.
        let others = users.map { $0.id == "u1" ? UserPublic(id: "u1", username: "u1", displayName: "u1", role: "guest", deactivatedAt: nil,
                                                             createdAt: "", updatedAt: "") : $0 }
        let summary = AttendanceRules.inRoomSummary(board, users: others)
        XCTAssertEqual(summary.total, 2)
        XCTAssertEqual(summary.places?.map(PlaceCountPair.init).map(\.count), [1, 1])
    }

    func testABlankPlaceIsNone() {
        let states = [
            CaseState(id: "a", ownerId: nil, kind: "in_room", place: "日立", position: 0, archived: false),
            CaseState(id: "b", ownerId: nil, kind: "in_room", place: "", position: 1, archived: false),
        ]
        XCTAssertNil(AttendancePlaces.places(states))
        XCTAssertEqual(AttendancePlaces.buttons(states, me: nil, homePlace: "日立").map(\.id), ["a", "b"])
    }

    func testTheTexts() throws {
        let c = try XCTUnwrap(fixture().first)
        let (board, users) = makeBoard(c)
        let summary = AttendanceRules.inRoomSummary(board, users: users)
        XCTAssertEqual(AttendanceRules.breakdownText(summary), "日立 2・水戸 1")
        XCTAssertEqual(AttendanceRules.inRoomText(summary), "在室 3 人（日立 2・水戸 1）")
        XCTAssertEqual(AttendanceRules.inRoomText(AttendancePlaces.Summary(total: 2, places: nil)), "在室 2 人")
        XCTAssertNil(AttendanceRules.breakdownText(AttendancePlaces.Summary(total: 2, places: nil)))
        let three = [AttendancePlaces.PlaceCount(place: "日立", count: 12), .init(place: "水戸", count: 3), .init(place: "東海", count: 0)]
        XCTAssertEqual(AttendancePlaces.breakdownText(three) { "\($0) · \($1)" }, "日立 12 · 水戸 3 · 東海 0")
        XCTAssertEqual(AttendancePlaces.breakdownText([]) { "\($0) · \($1)" }, "")
    }

    func testThePickersSelectionIsMyHomePlaceOnlyWhileItIsAPlace() throws {
        let c = try XCTUnwrap(fixture().first)
        var (board, _) = makeBoard(c)
        XCTAssertEqual(AttendanceRules.homePlaceSelection(board), "水戸")
        board.homePlace = "東海"
        XCTAssertNil(AttendanceRules.homePlaceSelection(board))
        board.homePlace = nil
        XCTAssertNil(AttendanceRules.homePlaceSelection(board))
        XCTAssertNil(AttendanceRules.homePlaceSelection(nil))
        XCTAssertNil(AttendanceRules.homePlaceChoices(nil))
    }

    // MARK: the fields, the store, the call

    func testDecodesThePlaceAndTheHomePlaceAndAnOlderServerWithout() throws {
        let json = """
        {"enabled": true, "can_personalize": false, "home_place": "水戸",
         "states": [{"id": "s1", "owner_id": null, "label": "在室（日立）", "icon": "in_room", "emoji": null, "color": "green",
                     "kind": "in_room", "position": 0, "archived": false, "place": "日立"}],
         "entries": []}
        """
        let board = try JSON.snakeDecoder.decode(AttendanceBoardOut.self, from: Data(json.utf8))
        XCTAssertEqual(board.homePlace, "水戸")
        XCTAssertEqual(board.states.first?.place, "日立")
        let older = """
        {"enabled": true, "can_personalize": false,
         "states": [{"id": "s1", "owner_id": null, "label": "在室", "emoji": null, "color": "green", "kind": "in_room", "position": 0, "archived": false}],
         "entries": []}
        """
        let old = try JSON.snakeDecoder.decode(AttendanceBoardOut.self, from: Data(older.utf8))
        XCTAssertNil(old.homePlace)
        XCTAssertNil(old.states.first?.place)
        // The widget reads the same answer.
        let widget = try JSON.snakeDecoder.decode(AttendanceWidgetBoard.self, from: Data(json.utf8))
        XCTAssertEqual(widget.homePlace, "水戸")
        XCTAssertEqual(widget.states.first?.place, "日立")
        let widgetOld = try JSON.snakeDecoder.decode(AttendanceWidgetBoard.self, from: Data(older.utf8))
        XCTAssertNil(widgetOld.homePlace)
        XCTAssertNil(widgetOld.states.first?.place)
    }

    func testTheWidgetSnapshotKeepsThePlacesAndReadsAnOlderFile() throws {
        let c = try XCTUnwrap(fixture().first)
        let (board, users) = makeBoard(c)
        let workspace = Workspace(serverUrl: "https://lab.example.jp", name: "加納研", username: "kano")
        let snapshot = AppController.attendanceWidgetSnapshot(board: board, users: users, workspace: workspace, meId: me)
        let data = try JSONEncoder().encode(snapshot)
        XCTAssertEqual(try JSONDecoder().decode(AttendanceWidgetSnapshot.self, from: data), snapshot)
        // A file written before M240: no places, no home place, the administrator's order.
        var json = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        json["homePlace"] = nil
        json["states"] = (json["states"] as? [[String: Any]])?.map { var s = $0; s["place"] = nil; return s }
        let old = try JSONDecoder().decode(AttendanceWidgetSnapshot.self, from: JSONSerialization.data(withJSONObject: json))
        XCTAssertNil(old.homePlace)
        XCTAssertNil(AttendanceWidgetRules.inRoomSummary(old).places)
        XCTAssertEqual(AttendanceWidgetRules.choices(old).map(\.id), ["hitachi", "mito", "campus", "away", "home"])
        // The widget's own read of the board takes the home place too.
        var moved = AttendanceWidgetBoard(enabled: true, states: snapshot.states, entries: snapshot.entries, homePlace: "日立")
        XCTAssertEqual(AttendanceWidgetRules.choices(AttendanceWidgetRules.applying(moved, to: snapshot)).map(\.id),
                       ["hitachi", "campus", "away", "home", "mito"])
        moved.homePlace = nil
        XCTAssertNil(AttendanceWidgetRules.applying(moved, to: snapshot).homePlace)
    }

    func testTheStoreTakesMyHomePlace() throws {
        let c = try XCTUnwrap(fixture().first)
        let store = Store()
        store.setAttendanceHomePlace("日立")  // no board: nothing
        XCTAssertNil(store.attendance)
        store.setAttendance(makeBoard(c).0)
        store.setAttendanceHomePlace("日立")
        XCTAssertEqual(store.attendance?.homePlace, "日立")
        XCTAssertEqual(AttendanceRules.myChoices(try XCTUnwrap(store.attendance), me: me).map(\.id), ["hitachi", "campus", "away", "home", "mito"])
        store.setAttendanceHomePlace(nil)
        XCTAssertNil(store.attendance?.homePlace)
    }

    func testTheCallSendsThePlaceOrNull() async throws {
        var seen: [(method: String, path: String, body: JSONValue?)] = []
        StubProtocol.handler = { request in
            let body = request.httpBodyStream.map { stream -> Data in
                stream.open(); defer { stream.close() }
                var data = Data(); var buffer = [UInt8](repeating: 0, count: 4096)
                while stream.hasBytesAvailable { let n = stream.read(&buffer, maxLength: buffer.count); if n <= 0 { break }; data.append(buffer, count: n) }
                return data
            } ?? request.httpBody ?? Data()
            let sent = try? JSONDecoder().decode(JSONValue.self, from: body)
            seen.append((request.httpMethod ?? "", request.url!.path, sent))
            if sent?["place"] == .string("東海") {
                return (422, Data(#"{"error":{"code":"attendance_place_invalid","message":"invalid","details":{}}}"#.utf8))
            }
            let answer: JSONValue = .object(["home_place": sent?["place"] ?? .null])
            return (200, try! JSONEncoder().encode(answer))
        }
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubProtocol.self]
        let client = ApiClient(baseUrl: URL(string: "http://server")!, session: URLSession(configuration: configuration))
        client.accessToken = "access-1"
        let set = try await client.setAttendanceHomePlace("水戸")
        XCTAssertEqual(set.homePlace, "水戸")
        let cleared = try await client.setAttendanceHomePlace(nil)
        XCTAssertNil(cleared.homePlace)
        XCTAssertEqual(seen.map(\.method), ["PUT", "PUT"])
        XCTAssertEqual(seen.map(\.path), ["/api/v1/attendance/me/home-place", "/api/v1/attendance/me/home-place"])
        XCTAssertEqual(seen.map(\.body), [.object(["place": .string("水戸")]), .object(["place": .null])])
        do {
            _ = try await client.setAttendanceHomePlace("東海")
            XCTFail("expected attendance_place_invalid")
        } catch {
            XCTAssertEqual((error as? ApiError)?.code, "attendance_place_invalid")
        }
    }

    // MARK: the faces

    /// The widget's faces and the board's count with two places (TEST_RUNNER_SNAPSHOT_DIR=<dir> writes them as PNGs):
    /// the medium widget's line under the count is the breakdown; the small one's and the lock screen's count take it
    /// when it fits.
    func testFacesWithTwoPlacesRender() throws {
        let c = try XCTUnwrap(fixture().first)
        var (board, users) = makeBoard(c)
        let labels = ["hitachi": "在室（日立）", "mito": "在室（水戸）", "campus": "学内", "away": "学外", "home": "帰宅"]
        let colors = ["in_room": "green", "on_site": "blue", "off_site": "purple", "gone": "red"]
        board.states = board.states.map {
            AttendanceStateOut(id: $0.id, ownerId: $0.ownerId, label: labels[$0.id] ?? $0.id, emoji: nil, icon: $0.kind,
                               color: colors[$0.kind] ?? "gray", kind: $0.kind, position: $0.position, archived: $0.archived, place: $0.place)
        }
        board.entries.append(AttendanceEntryOut(userId: me, stateId: "mito", since: "2026-12-06T08:00:00Z", note: nil))
        let workspace = Workspace(serverUrl: "https://lab.example.jp", name: "加納研", username: "kano")
        let snapshot = AppController.attendanceWidgetSnapshot(board: board, users: users, workspace: workspace, meId: me)
        XCTAssertEqual(AttendanceWidgetRules.breakdownText(AttendanceWidgetRules.inRoomSummary(snapshot)), "日立 2・水戸 2")
        XCTAssertEqual(AttendanceWidgetRules.mediumButtons(snapshot).map(\.id), ["mito", "campus", "away", "home"])
        for look in [WidgetFaceRenderer.Look.light, .dark, .lock] {
            func face(_ family: WidgetFamily) -> AttendanceWidgetView {
                AttendanceWidgetView(entry: AttendanceTimelineEntry(date: Date(), snapshot: snapshot, workspace: workspace), family: family)
            }
            if look == .lock {
                try WidgetFaceRenderer.render(face(.accessoryRectangular), size: WidgetFaceRenderer.rectangular, look: look, name: "places-lock-rectangular")
            } else {
                try WidgetFaceRenderer.render(face(.systemSmall), size: WidgetFaceRenderer.small, look: look, name: "places-small")
                try WidgetFaceRenderer.render(face(.systemMedium), size: WidgetFaceRenderer.medium, look: look, name: "places-medium")
            }
        }
        let summary = AttendanceRules.inRoomSummary(board, users: users)
        try WidgetFaceRenderer.render(AttendanceCountLabel(summary: summary).frame(maxWidth: .infinity, alignment: .trailing),
                                      size: CGSize(width: 160, height: 44), look: .light, name: "places-board-count")
    }

    // MARK: the engine

    func testMyHomePlaceFromAnotherDeviceArrivesWithTheBoardReadAgain() async throws {
        let c = try XCTUnwrap(fixture().first)
        let server = FakeServer()
        let alice = server.addUser("alice")
        var (start, _) = makeBoard(c)
        start.homePlace = nil
        server.attendance = start
        let store = Store()
        var options = EngineOptions()
        options.sleep = { _ in }
        let engine = SyncEngine(api: server.api(for: alice.id), connect: server.connector(for: alice.id), wsUrl: URL(string: "ws://fake")!,
                                store: store, getAccessToken: { "t" }, options: options)
        await engine.start()
        await engine.idle()
        XCTAssertNil(store.attendance?.homePlace)
        XCTAssertEqual(AttendanceRules.myChoices(try XCTUnwrap(store.attendance), me: alice.id).map(\.id), ["hitachi", "mito", "campus", "away", "home"])
        // My other device chose 水戸: attendance.config_updated, the board read again.
        var moved = start
        moved.homePlace = "水戸"
        server.setAttendanceConfig(moved)
        await engine.idle()
        try await Task.sleep(for: .milliseconds(400))
        XCTAssertEqual(store.attendance?.homePlace, "水戸")
        XCTAssertEqual(AttendanceRules.myChoices(try XCTUnwrap(store.attendance), me: alice.id).map(\.id), ["mito", "campus", "away", "home", "hitachi"])
        engine.stop()
    }
}
