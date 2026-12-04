import Foundation
import Observation

/// M122: the wiki calls the hub makes (ApiClient and the test fakes).
@MainActor
protocol WikiApi: AnyObject {
    /// nil: `etag` is still the answer (304).
    func wikiTree(etag: String?) async throws -> WikiTreeFetch?
    func wikiChanges(since: Int) async throws -> WikiChangesOut
    /// nil: `etag` (`"v<version>-<level>"`, M228: `-f` after it while I follow the page) is still current (304).
    func getPage(id: String, etag: String?) async throws -> WikiPageOut?
    func savePage(id: String, _ save: CanvasSaveIn) async throws -> WikiSaveOut
    func createPage(_ create: WikiPageCreate) async throws -> WikiPageOut
    func updatePage(id: String, title: String?, icon: String?) async throws -> WikiPageOut
    func pageBacklinks(id: String) async throws -> [WikiPageItem]
    func resolvePages(ids: [String]) async throws -> [WikiPageRef]
    /// M146: GET /wiki/templates, POST …/apply-template, POST …/duplicate.
    func wikiTemplates() async throws -> WikiTemplatesOut
    func applyTemplate(pageId: String, _ apply: WikiTemplateApply) async throws -> WikiPageOut
    func duplicatePage(id: String, _ duplicate: WikiDuplicate) async throws -> WikiDuplicateOut
    /// M157: PATCH {locked}, GET /wiki/favorites, PUT / DELETE …/favorite.
    func setPageLocked(id: String, locked: Bool) async throws -> WikiPageOut
    func wikiFavorites() async throws -> WikiFavoritesOut
    func setFavorite(pageId: String, favorite: Bool, beforeId: String?, afterId: String?) async throws -> WikiFavoritesOut
    /// M224: GET /wiki/recent.
    func wikiRecent(limit: Int) async throws -> RecentPagesOut
    /// M225 (§34.3-7): the history's restore, name and erase; the trash; a move; who has access; the page's information.
    func restorePageRevision(id: String, revisionId: String, clientSaveId: String) async throws -> WikiPageOut
    func labelPageRevision(id: String, revisionId: String, label: String?) async throws -> CanvasRevisionMeta
    func erasePageRevision(id: String, revisionId: String) async throws -> CanvasRevisionMeta
    func wikiTrash() async throws -> [WikiPageItem]
    func trashPage(id: String) async throws
    func restorePage(id: String) async throws -> WikiPageOut
    func purgeWikiPage(id: String) async throws
    func movePage(id: String, _ move: WikiMove) async throws -> WikiMoveOut
    func pageAccess(id: String) async throws -> WikiAccessOut
    func pageInfo(id: String) async throws -> WikiPageInfo
    func pageActivity(id: String, cursor: String?) async throws -> WikiActivityPage
    /// M228 (§34.3-9): PUT / DELETE …/follow.
    func setPageFollow(id: String, following: Bool) async throws -> WikiFollowOut
}

/// GET /wiki/tree's answer with its ETag (the next read sends it as If-None-Match).
struct WikiTreeFetch: Equatable {
    let tree: WikiTreeOut
    let etag: String?
}

/// The pages I can read (docs/WIKI.md §3, §10; SYNC_PROTOCOL.md §17), as the change feed keeps them: by id, with the
/// feed's cursor. Pure: the hub applies the server's answers to it, the screens ask it for children and roots.
struct WikiTree: Codable, Equatable {
    private(set) var pages: [String: WikiPageItem] = [:]
    /// The next `since` of GET /wiki/changes.
    private(set) var cursor: Int
    /// The ETag of the GET /wiki/tree this came from; nil once the feed changed it.
    private(set) var etag: String?

    init(pages: [WikiPageItem], cursor: Int, etag: String? = nil) {
        for page in pages where Self.listed(page) { self.pages[page.id] = page }
        self.cursor = cursor
        self.etag = etag
    }

    init(_ fetch: WikiTreeFetch) {
        self.init(pages: fetch.tree.pages, cursor: fetch.tree.cursor, etag: fetch.etag)
    }

    /// Siblings in the server's order (§14.2): `position` compared byte by byte, then the id.
    static func precedes(_ a: WikiPageItem, _ b: WikiPageItem) -> Bool {
        if a.position != b.position { return Array(a.position.utf8).lexicographicallyPrecedes(Array(b.position.utf8)) }
        return Array(a.id.utf8).lexicographicallyPrecedes(Array(b.id.utf8))
    }

    func page(_ id: String) -> WikiPageItem? { pages[id] }

    /// The tree holds pages and databases: not database rows, not templates (M146, §22.3).
    static func listed(_ page: WikiPageItem) -> Bool { page.kind != "row" && !page.isTemplate }

    var isEmpty: Bool { pages.isEmpty }

    /// Top level for me: no parent, or a parent I cannot read (the server sends that as null; one that left the tree
    /// meanwhile counts the same).
    func isTopLevel(_ page: WikiPageItem) -> Bool { page.parentId.map { pages[$0] == nil } ?? true }

    func children(of id: String) -> [WikiPageItem] {
        pages.values.filter { $0.parentId == id }.sorted(by: Self.precedes)
    }

    func hasChildren(_ id: String) -> Bool { pages.values.contains { $0.parentId == id } }

    /// The sidebar's two headings (§3.1): 「共有」 the top-level pages others can read too, 「プライベート」 the ones only I can.
    func roots(private wanted: Bool) -> [WikiPageItem] {
        pages.values.filter { isTopLevel($0) && $0.isPrivate == wanted }.sorted(by: Self.precedes)
    }

    /// The readable ancestors of a page, root first (a parent I cannot read ends the chain).
    func ancestors(of id: String) -> [WikiPageItem] {
        var chain: [WikiPageItem] = []
        var seen: Set<String> = [id]
        var next = pages[id]?.parentId
        while let parentId = next, let parent = pages[parentId], seen.insert(parentId).inserted {
            chain.insert(parent, at: 0)
            next = parent.parentId
        }
        return chain
    }

    /// GET /wiki/changes applied: changed pages replace (or join), removed ids go (unknown ones are ignored), the cursor
    /// moves on. false: `reset` — the tree must be read again whole.
    mutating func apply(_ changes: WikiChangesOut) -> Bool {
        guard !changes.reset else { return false }
        for page in changes.pages {
            // M146: a page that became a template leaves the tree (the server also lists it in `removed`).
            guard Self.listed(page) else {
                pages[page.id] = nil
                continue
            }
            pages[page.id] = page
        }
        for id in changes.removed { pages[id] = nil }
        cursor = max(cursor, changes.cursor)
        if !changes.pages.isEmpty || !changes.removed.isEmpty { etag = nil }
        return true
    }

    /// A page as a read or a create answered (it is mine to show: my level, my parent).
    mutating func upsert(_ page: WikiPageItem) {
        guard Self.listed(page) else {
            // M146: a template opened (or one a page became) is not in the tree.
            if pages.removeValue(forKey: page.id) != nil { etag = nil }
            return
        }
        if let known = pages[page.id], known.version > page.version { return }
        pages[page.id] = page
        etag = nil
    }

    /// wiki.page.updated's metadata (a title, an icon, a new body): the place, level and privacy stay as the feed said.
    mutating func applyMeta(_ meta: WikiPageItem) {
        guard let known = pages[meta.id] else { return }
        let next = known.updated(with: meta)
        if next != known {
            pages[meta.id] = next
            etag = nil
        }
    }

    mutating func remove(_ id: String) {
        if pages.removeValue(forKey: id) != nil { etag = nil }
    }
}

/// What a page lets me do on the phone (§4.1, §7.4, §13 Q11): view reads only — no edit controls, no ticks (unlike a
/// canvas, viewers may not tick); edit and full change the body, tick, rename, set the icon and make child pages.
/// Changing the sharing is the desktop's; moving and the trash are WikiManage's (M225, §34.6 U7).
struct WikiRights: Equatable {
    let edit: Bool

    var tick: Bool { edit }
    var rename: Bool { edit }
    var createChild: Bool { edit }

    static func of(_ level: WikiLevel?) -> WikiRights { WikiRights(edit: (level ?? .view) >= .edit) }

    /// A top-level page (the ＋ of 共有 / プライベート): anyone but a guest (§4.4).
    static func createsTopLevel(isGuest: Bool) -> Bool { !isGuest }
}

/// `page:<uuid>` links (§3.3) and the permalinks `<server>/p/<uuid>` (§9.3).
enum PageLink {
    static let scheme = "chikuwa-page"
    private static let uuid = try! NSRegularExpression(pattern: "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", options: [.caseInsensitive])
    private static let inBody = try! NSRegularExpression(pattern: #"\]\(page:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\)"#)

    private static func isUuid(_ id: String) -> Bool {
        uuid.firstMatch(in: id, range: NSRange(location: 0, length: (id as NSString).length)) != nil
    }

    /// The page a link names: `page:<uuid>`, or a permalink on `base` (case-insensitive prefix, query / fragment ignored).
    static func pageId(base: URL?, url: String) -> String? {
        if url.lowercased().hasPrefix("page:") {
            let id = String(url.dropFirst(5))
            return isUuid(id) ? id.lowercased() : nil
        }
        return ServerLink.id(base: base, url: url, path: "/p/")
    }

    static func url(base: URL, pageId: String) -> String {
        var text = base.absoluteString
        while text.hasSuffix("/") { text.removeLast() }
        return text + "/p/" + pageId
    }

    /// The in-app link put into a body's attributed text; the screen's `openURL` handler opens the page.
    static func internalLink(pageId: String) -> URL? { URL(string: "\(scheme)://\(pageId)") }

    /// The distinct pages a body links to (`[…](page:<uuid>)`), in order.
    static func ids(in body: String) -> [String] {
        let ns = body as NSString
        var seen: Set<String> = []
        var out: [String] = []
        for match in inBody.matches(in: body, range: NSRange(location: 0, length: ns.length)) {
            let id = ns.substring(with: match.range(at: 1)).lowercased()
            if seen.insert(id).inserted { out.append(id) }
        }
        return out
    }
}

/// `[name](attachment:<uuid>)`: a page's file (not an image), shown as a chip that opens it (§2.3).
enum FileLink {
    static let scheme = "chikuwa-file"

    static func attachmentId(_ url: String) -> String? {
        guard url.lowercased().hasPrefix("attachment:") else { return nil }
        let id = String(url.dropFirst("attachment:".count))
        return id.count == 36 ? id.lowercased() : nil
    }

    static func internalLink(attachmentId: String) -> URL? { URL(string: "\(scheme)://\(attachmentId)") }
}

/// A page kept on this device to read offline (§10: the 20 read most recently), as the server last sent it.
struct WikiKeptPage: Codable, Equatable {
    var page: WikiPageOut
    var savedAt: Date
}

/// M122 (docs/WIKI.md §10, SYNC_PROTOCOL.md §17): the wiki on this device. The tree comes whole from GET /wiki/tree
/// (with its ETag) and then from the change feed (`wiki.changed` → GET /wiki/changes after 300 ms, `reset` → the tree
/// again); it is kept in SQLite to read offline with the pages read lately. Each page on screen (or with edits not saved
/// yet) has the canvas's save loop (CanvasSaver), talking to the wiki's endpoints through `WikiSaverApi`.
@MainActor
@Observable
final class WikiHub {
    /// At most this many pages are kept to read offline.
    static let keptPageLimit = 20
    static let treeKey = "wiki:tree"
    static let pagePrefix = "wiki:page:"
    static let pendingPrefix = "wiki:pending:"

    /// The server has the wiki (bootstrap's `wiki`); a kept tree says so before the first bootstrap.
    private(set) var available = false
    private(set) var tree: WikiTree?
    /// Why the tree could not be read (shown while there is none).
    private(set) var treeFailure: String?
    /// The tree on screen is the kept one and the server could not be reached.
    private(set) var offline = false
    private(set) var loadingTree = false
    /// The last read of each page opened (breadcrumbs, child pages, my level).
    private(set) var pages: [String: WikiPageOut] = [:]
    /// Titles of linked pages not in the tree (POST /wiki/pages/resolve), and the ones I cannot read.
    private(set) var refs: [String: WikiPageRef] = [:]
    private(set) var unreadable: Set<String> = []
    /// The tree list's open rows (kept while the app runs).
    var expanded: Set<String> = []
    /// M124: bumped by `wiki.rows.changed` per database (an open database page reads again), with the schema version
    /// the event named.
    private(set) var rowsSignal: [String: Int] = [:]
    private(set) var rowsSchema: [String: Int] = [:]
    /// M124: bumped by `wiki.page.updated` with change "props" per row (an open row page reads its cells again).
    private(set) var propsSignal: [String: Int] = [:]
    /// M124: bumped on every reconnect (open databases and rows read again: events may have been missed).
    private(set) var reconnects = 0
    /// M157 (WIKI.md §33): 「お気に入り」 as GET /wiki/favorites last answered, in my order (nil: not read yet).
    private(set) var favorites: [WikiPageItem]?
    /// M224 (WIKI.md §34.3-6): 「最近」 as GET /wiki/recent last answered, the newest first, with the pages opened here
    /// since put on top (nil: not read yet, or the server has no such list).
    private(set) var recent: [RecentPage]?
    /// M227 (WIKI.md §34.11, §34.17): the comments of the pages on screen (none from a client or server without them).
    let comments: WikiCommentsHub
    /// M228 (WIKI.md §34.3-9): whether I follow each page as the server last said it — a read of the page (200; a 304
    /// keeps what is known), the answer of 「フォロー」 / 「フォローをやめる」, wiki.follow.updated. See `isFollowing`.
    private(set) var follows: [String: Bool] = [:]

    @ObservationIgnored private let api: WikiApi?
    @ObservationIgnored private let store: Store
    @ObservationIgnored private let clock: CanvasClock
    @ObservationIgnored private let options: CanvasSaverOptions
    @ObservationIgnored private let feedDelay: TimeInterval
    @ObservationIgnored private var savers: [String: CanvasSaver] = [:]
    @ObservationIgnored private var holds: [String: Int] = [:]
    @ObservationIgnored private var feedTask: Task<Void, Never>?
    @ObservationIgnored private var fetching = false
    @ObservationIgnored private var fetchAgain = false
    @ObservationIgnored private var resolving: Set<String> = []
    @ObservationIgnored private var kept: [String: WikiKeptPage] = [:]
    @ObservationIgnored private var stopped = false
    @ObservationIgnored private var favoritesTask: Task<Void, Never>?
    @ObservationIgnored private var favoritesRead: Task<Void, Never>?
    @ObservationIgnored private var recentTask: Task<Void, Never>?
    @ObservationIgnored private var recentRead: Task<Void, Never>?
    /// M224: when each page was opened on this device while the app runs. The server notes a visit at most every 10
    /// minutes (and its list may be read before a visit is written), so these keep a page opened here on top of its list.
    @ObservationIgnored private var visits: [String: Date] = [:]

    init(api: WikiApi?, store: Store, clock: CanvasClock? = nil, options: CanvasSaverOptions = .init(), feedDelay: TimeInterval = 0.3) {
        self.api = api
        self.store = store
        self.clock = clock ?? SystemCanvasClock()
        self.options = options
        self.feedDelay = feedDelay
        comments = WikiCommentsHub(api: api as? WikiCommentsApi)
        if let raw = store.wikiValue(Self.treeKey), let kept = try? JSON.plainDecoder.decode(WikiTree.self, from: Data(raw.utf8)) {
            tree = kept
            available = api != nil
        }
        for key in store.wikiKeys(prefix: Self.pagePrefix) {
            guard let raw = store.wikiValue(key), let page = try? JSON.plainDecoder.decode(WikiKeptPage.self, from: Data(raw.utf8)) else { continue }
            kept[String(key.dropFirst(Self.pagePrefix.count))] = page
        }
    }

    // MARK: the tree

    /// After every bootstrap: a server without the wiki says nothing (nothing is read); else the tree is read the first
    /// time and the feed after that.
    func bootstrap(_ wiki: WikiBootstrap?) async {
        guard api != nil, !stopped else { return }
        guard wiki != nil else {
            available = false
            return
        }
        available = true
        if tree == nil {
            await loadTree()
        } else {
            await fetchChanges()
        }
    }

    /// GET /wiki/tree (If-None-Match: the kept one's ETag). Also after group.updated and a change of my role (§10).
    func loadTree() async {
        guard let api, !stopped else { return }
        loadingTree = true
        defer { loadingTree = false }
        do {
            if let fetch = try await api.wikiTree(etag: tree?.etag) {
                setTree(WikiTree(fetch))
            }
            treeFailure = nil
            offline = false
        } catch {
            if tree != nil, CanvasSaver.retryable(error) {
                offline = true
            } else {
                treeFailure = ErrorMessages.text(for: error)
            }
        }
    }

    /// Pull to refresh: the feed (or the tree when there is none).
    func refresh() async {
        if tree == nil { await loadTree() } else { await fetchChanges() }
    }

    /// GET /wiki/changes since the cursor; `reset` reads the tree again. One at a time (a change meanwhile reads again).
    func fetchChanges() async {
        guard let api, !stopped else { return }
        guard let current = tree else {
            await loadTree()
            return
        }
        if fetching {
            fetchAgain = true
            return
        }
        fetching = true
        defer { fetching = false }
        do {
            let changes = try await api.wikiChanges(since: current.cursor)
            guard var next = tree else { return }
            if next.apply(changes) {
                setTree(next)
                for id in changes.removed { forget(id) }
                // M157: a favorite I can no longer read (or in the trash) leaves the list at once (it is read again too).
                if let favorites, !changes.removed.isEmpty {
                    let gone = Set(changes.removed)
                    if favorites.contains(where: { gone.contains($0.id) }) { self.favorites = favorites.filter { !gone.contains($0.id) } }
                }
                // M224: so does a recent page.
                if let recent, !changes.removed.isEmpty {
                    let gone = Set(changes.removed)
                    if recent.contains(where: { gone.contains($0.id) }) { self.recent = recent.filter { !gone.contains($0.id) } }
                }
                offline = false
            } else {
                tree = nil
                await loadTree()
            }
        } catch {
            if CanvasSaver.retryable(error) { offline = true }
        }
        if fetchAgain {
            fetchAgain = false
            fetching = false
            await fetchChanges()
        }
    }

    /// wiki.changed: the feed moved; read it once after a short pause (several changes fold into one read).
    func changed(seq: Int?) {
        guard api != nil, available || tree != nil, feedTask == nil else { return }
        if let seq, let cursor = tree?.cursor, seq <= cursor { return }
        feedTask = Task { [weak self] in
            guard let delay = self?.feedDelay else { return }
            if delay > 0 { try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) }
            guard let self, !Task.isCancelled else { return }
            self.feedTask = nil
            await self.fetchChanges()
        }
    }

    /// Resolves once the feed read a wiki.changed scheduled has finished (tests).
    func settled() async {
        await feedTask?.value
    }

    private func setTree(_ next: WikiTree) {
        tree = next
        let encoded = (try? JSON.plainEncoder.encode(next)).flatMap { String(data: $0, encoding: .utf8) }
        store.setWikiValue(Self.treeKey, encoded)
    }

    /// A page I can no longer read (removed by the feed, a 404): its kept copy and last read go; an open one stops saving.
    private func forget(_ id: String) {
        pages[id] = nil
        visits[id] = nil
        dropKeptPage(id)
        savers[id]?.gone()
        setPending(id, nil)
    }

    // MARK: events (§14.3)

    func applyEvent(_ event: String, _ data: JSONValue) {
        switch event {
        case "wiki.changed":
            changed(seq: data["seq"].flatMap { if case .number(let n) = $0 { Int(n) } else { nil } })
            scheduleFavorites(after: feedDelay)
            scheduleRecent(after: feedDelay) // M224: a recent page moved, was trashed or shared away
        case "wiki.favorites.updated":
            // M157: my 「お気に入り」 changed on some device (to me only): read it again.
            scheduleFavorites(after: 0)
        case "wiki.page.updated":
            struct Payload: Decodable { let page: WikiPageItem; let change: String? }
            guard let payload = try? data.decode(Payload.self) else { return }
            if payload.change == "props" { propsSignal[payload.page.id, default: 0] += 1 }
            pageUpdated(payload.page)
        case "wiki.rows.changed":
            struct Payload: Decodable { let databaseId: String; let schemaVersion: Int? }
            guard let payload = try? data.decode(Payload.self) else { return }
            rowsChanged(databaseId: payload.databaseId, schemaVersion: payload.schemaVersion)
        case "wiki.comments.changed":
            // M227: a comment written, edited, deleted, resolved or reopened, or a new head moved the threads: a page on
            // screen reads its comments again.
            struct Payload: Decodable { let pageId: String }
            guard let payload = try? data.decode(Payload.self) else { return }
            comments.changed(pageId: payload.pageId)
        case "wiki.follow.updated":
            // M228 (§34.3-9): I follow a page now or no longer (another device, or I made it / commented on it, to me
            // only): its ⋯ says so.
            struct Payload: Decodable { let pageId: String; let following: Bool }
            guard let payload = try? data.decode(Payload.self) else { return }
            followChanged(payload.pageId, payload.following)
        default:
            break
        }
    }

    /// M124: wiki.rows.changed — the open database pages of `databaseId` read again (debounced there).
    func rowsChanged(databaseId: String, schemaVersion: Int?) {
        let id = databaseId.lowercased()
        if let schemaVersion { rowsSchema[id] = max(rowsSchema[id] ?? 0, schemaVersion) }
        rowsSignal[id, default: 0] += 1
    }

    /// wiki.page.updated: the tree's row takes the new title / icon; an open page reads again (one being edited merges
    /// with its next save, as a canvas).
    func pageUpdated(_ meta: WikiPageItem) {
        if var next = tree {
            next.applyMeta(meta)
            if next != tree { setTree(next) }
        }
        // M157: the last read takes it too (every field: a lock, the cover and the look change without a new version),
        // and so does a favorite (a row or a template is not in the tree).
        if let page = pages[meta.id] {
            var next = page
            next.content.item = page.item.updated(with: meta)
            if next != page {
                pages[meta.id] = next
                keepPage(next)
            }
        }
        if let favorites, let index = favorites.firstIndex(where: { $0.id == meta.id }) {
            let next = favorites[index].updated(with: meta)
            if next != favorites[index] { self.favorites?[index] = next }
        }
        if let recent, let index = recent.firstIndex(where: { $0.id == meta.id }) {
            let next = recent[index].page.updated(with: meta)
            if next != recent[index].page { self.recent?[index].page = next }
        }
        if refs[meta.id] != nil { refs[meta.id] = WikiPageRef(id: meta.id, title: meta.title, icon: meta.icon, kind: meta.kind) }
        if let saver = savers[meta.id] {
            saver.applyMeta(WikiPageContent(item: meta, body: "").canvas.meta)
            saver.remoteVersion(meta.version)
        }
    }

    // MARK: pages and their save loops

    /// My level on a page as last read (the page itself, else the tree).
    func level(of id: String) -> WikiLevel? { pages[id]?.item.myLevel ?? tree?.page(id)?.myLevel ?? kept[id]?.page.item.myLevel }

    /// The page's metadata as shown: the newer of the tree's row and the last read (M157: the later change of the
    /// two when the version is the same — a lock, a cover or a rename moves the feed, not the version).
    func item(_ id: String) -> WikiPageItem? {
        let read = pages[id]?.item ?? kept[id]?.page.item
        guard let listed = tree?.page(id) else { return read }
        guard let read else { return listed }
        return listed.version > read.version || (listed.version == read.version && listed.metaSeq > read.metaSeq) ? listed : read
    }

    func keptPage(_ id: String) -> WikiKeptPage? { kept[id] }

    /// A screen shows the page; `release` lets go (saving what is typed).
    func hold(_ id: String) -> CanvasSaver? {
        let saver = saver(id)
        holds[id, default: 0] += 1
        noteVisit(id)
        return saver
    }

    func release(_ id: String) {
        let left = (holds[id] ?? 1) - 1
        holds[id] = left > 0 ? left : nil
        guard let saver = savers[id] else { return }
        Task {
            await saver.flush()
            self.dropIfIdle(id)
        }
    }

    func current(_ id: String) -> CanvasSaver? { savers[id] }
    func isShown(_ id: String) -> Bool { holds[id] != nil }

    private func saver(_ id: String) -> CanvasSaver? {
        guard let api, !stopped else { return nil }
        if let existing = savers[id] { return existing }
        let cached = kept[id].map { CachedCanvas(canvas: $0.page.content.canvas, savedAt: $0.savedAt) }
        let saver = CanvasSaver(id: id, channelId: WikiPageContent.channel, api: WikiSaverApi(api: api, hub: self), clock: clock,
                                options: options, restored: pending(id), cached: cached)
        saver.persist = { [weak self] state in self?.setPending(id, state) }
        saver.confirmed = { [weak self] in self?.touchKeptPage(id) }
        saver.vanished = { [weak self] in self?.vanished(id) }
        savers[id] = saver
        saver.load()
        return saver
    }

    private func dropIfIdle(_ id: String) {
        guard let saver = savers[id], holds[id] == nil, !saver.unsaved else { return }
        saver.dispose()
        savers[id] = nil
    }

    /// The server answered a page whole (a read): kept for the screen and offline, and the tree takes its row.
    func received(_ page: WikiPageOut) {
        pages[page.id] = page
        unreadable.remove(page.id)
        if follows[page.id] != page.following { follows[page.id] = page.following } // M228: every PageOut says it
        if var next = tree {
            next.upsert(page.item)
            if next != tree { setTree(next) }
        }
        keepPage(page)
        // M224: a page opened here that was not known when it opened (a link to a page outside the tree) joins 「最近」 now.
        if holds[page.id] != nil, visits[page.id] != nil, recent?.contains(where: { $0.id == page.id }) == false { putFirst(page.id) }
    }

    /// A save's answer (or a conflict's head): the body and metadata over the last read.
    func receivedContent(_ content: WikiPageContent) {
        let id = content.item.id
        if let page = pages[id] ?? kept[id]?.page {
            let next = page.with(content: content)
            pages[id] = next
            keepPage(next)
        }
        if var next = tree {
            next.applyMeta(content.item)
            if next != tree { setTree(next) }
        }
    }

    /// The page answered 404: I cannot read it (or it is in the trash).
    private func vanished(_ id: String) {
        unreadable.insert(id)
        pages[id] = nil
        visits[id] = nil
        if recent?.contains(where: { $0.id == id }) == true { recent?.removeAll { $0.id == id } }
        dropKeptPage(id)
        setPending(id, nil)
        if var next = tree {
            next.remove(id)
            if next != tree { setTree(next) }
        }
    }

    // MARK: making and renaming

    /// A new page: under `parentId` (its access), or at the top level with `access` (workspace / private, §4.2).
    /// `clientSaveId` is the screen's, kept across retries (the server answers a retry with the first page).
    /// M146: `template` starts it from a built-in or a page template.
    func create(parentId: String?, title: String?, icon: String?, access: String, clientSaveId: String,
                template: WikiTemplateChoice? = nil) async throws -> WikiPageOut {
        guard let api else { throw ApiError.network(URLError(.notConnectedToInternet)) }
        let page = try await api.createPage(WikiPageCreate(parentId: parentId, title: title, icon: icon, access: access, clientSaveId: clientSaveId,
                                                           template: template))
        received(page)
        if let parentId { expanded.insert(parentId) }
        return page
    }

    // MARK: templates and duplicates (M146, §24.3)

    /// The templates the create sheet offers (read each time it opens: they are not in the tree).
    func templates() async throws -> WikiTemplatesOut {
        guard let api else { throw ApiError.network(URLError(.notConnectedToInternet)) }
        return try await api.wikiTemplates()
    }

    /// 「テンプレートから始める」 on an empty page: the server writes the body (and the title / icon when the page has
    /// none); the open page's save loop reads it.
    func applyTemplate(_ id: String, template: WikiTemplateChoice, clientSaveId: String) async throws {
        guard let api else { throw ApiError.network(URLError(.notConnectedToInternet)) }
        let page = try await api.applyTemplate(pageId: id, WikiTemplateApply(template: template, clientSaveId: clientSaveId))
        received(page)
        // The save loop reads the new body itself (its known version is the old one, so the read is not a 304).
        await savers[id]?.refresh()
    }

    /// What a duplicate came to.
    enum DuplicateResult: Equatable {
        case made(WikiPageOut)
        /// 403 page_edit_restricted on the original's parent: the copy may go to the top level instead (a page only).
        case parentRestricted
    }

    /// 「複製」: beside the original (the server names it 「…（コピー）」), or at the top level. One `clientSaveId` per
    /// duplicate, kept across retries and the move to the top level (the server answers a retry with the first copy).
    func duplicate(_ id: String, clientSaveId: String, topLevel: Bool = false) async throws -> DuplicateResult {
        guard let api else { throw ApiError.network(URLError(.notConnectedToInternet)) }
        do {
            let out = try await api.duplicatePage(id: id, WikiDuplicate(clientSaveId: clientSaveId, topLevel: topLevel))
            received(out.page)
            if let parentId = out.page.item.parentId, out.page.item.kind != "row" { expanded.insert(parentId) }
            if out.page.item.kind == "row", let databaseId = out.row?.row.databaseId {
                rowsChanged(databaseId: databaseId, schemaVersion: nil)
            }
            return .made(out.page)
        } catch ApiError.api(let status, let code, _) where status == 403 && code == "page_edit_restricted" && !topLevel
                    && item(id)?.kind != "row" {
            return .parentRestricted
        }
    }

    /// The title and / or the icon (`icon: ""` removes it).
    func rename(_ id: String, title: String?, icon: String?) async throws {
        guard let api else { return }
        let page = try await api.updatePage(id: id, title: title, icon: icon)
        received(page)
        savers[id]?.applyMeta(page.content.canvas.meta)
    }

    /// M157 (§33.4): lock or unlock the page (full access; the server says 403 page_manage_restricted otherwise).
    func setLocked(_ id: String, _ locked: Bool) async throws {
        guard let api else { throw ApiError.network(URLError(.notConnectedToInternet)) }
        let page = try await api.setPageLocked(id: id, locked: locked)
        received(page)
        savers[id]?.applyMeta(page.content.canvas.meta)
    }

    // MARK: 「お気に入り」 (M157, §33.2)

    /// Whether the page is one of mine (false until the list is read).
    func isFavorite(_ id: String) -> Bool { favorites?.contains { $0.id == id } ?? false }

    /// My favorites in my order, each with its newer metadata (the tree's row, the last read).
    var favoritePages: [WikiPageItem] {
        (favorites ?? []).map { favorite in
            guard let shown = item(favorite.id) else { return favorite }
            return shown.version > favorite.version || (shown.version == favorite.version && shown.metaSeq >= favorite.metaSeq) ? shown : favorite
        }
    }

    /// GET /wiki/favorites (one read at a time).
    func loadFavorites() async {
        guard let api, !stopped else { return }
        if let running = favoritesRead { return await running.value }
        let read = Task { @MainActor in
            if let answer = try? await api.wikiFavorites(), !self.stopped { self.favorites = answer.pages }
        }
        favoritesRead = read
        await read.value
        favoritesRead = nil
    }

    /// Reads the list again after `after` seconds (several events fold into one read), once it has been read.
    private func scheduleFavorites(after delay: TimeInterval) {
        guard api != nil, favorites != nil, favoritesTask == nil else { return }
        favoritesTask = Task { [weak self] in
            if delay > 0 { try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) }
            guard let self, !Task.isCancelled else { return }
            self.favoritesTask = nil
            await self.loadFavorites()
        }
    }

    /// ☆: star the page (at the end of my list) or take it out; the list changes at once and takes the server's answer.
    func setFavorite(_ id: String, _ on: Bool) async throws {
        guard let api else { throw ApiError.network(URLError(.notConnectedToInternet)) }
        let before = favorites
        if on, !isFavorite(id), let page = item(id) {
            favorites = (favorites ?? []) + [page]
        } else if !on {
            favorites = favorites?.filter { $0.id != id }
        }
        do {
            favorites = try await api.setFavorite(pageId: id, favorite: on, beforeId: nil, afterId: nil).pages
        } catch {
            favorites = before
            throw error
        }
    }

    /// A favorite dragged to `index` of the list (as it is after the move): put just before the one after it, or after
    /// the one before it at the end.
    func moveFavorite(from source: IndexSet, to destination: Int) async throws {
        guard let api, var list = favorites, let first = source.first, source.count == 1 else { return }
        let moved = list[first]
        let before = favorites
        list.move(fromOffsets: source, toOffset: destination)
        guard let index = list.firstIndex(where: { $0.id == moved.id }), list != before else { return }
        favorites = list
        let next = index + 1 < list.count ? list[index + 1].id : nil
        let previous = next == nil && index > 0 ? list[index - 1].id : nil
        guard next != nil || previous != nil else { return }
        do {
            favorites = try await api.setFavorite(pageId: moved.id, favorite: true, beforeId: next, afterId: previous).pages
        } catch {
            favorites = before
            throw error
        }
    }

    // MARK: 「フォロー」 (M228, §34.3-9)

    /// Whether I follow the page: as last said here, else as its copy kept to read offline was read (the next read's
    /// If-None-Match says so and a 304 keeps it), else not (a server before M228 never says it).
    func isFollowing(_ id: String) -> Bool { follows[id] ?? kept[id]?.page.following ?? false }

    /// ⋯ 「フォロー」 / 「フォローをやめる」: the server's answer is the state (my other devices hear wiki.follow.updated);
    /// a failure leaves it as it was.
    @discardableResult
    func setFollowing(_ id: String, _ on: Bool) async throws -> Bool {
        let out = try await requireApi().setPageFollow(id: id, following: on)
        followChanged(id, out.following)
        return out.following
    }

    /// The state changed (an answer here, wiki.follow.updated): the screens follow it, and so do the last read and the
    /// kept copy, so the next read's If-None-Match carries it.
    func followChanged(_ id: String, _ following: Bool) {
        if follows[id] != following { follows[id] = following }
        if var page = pages[id], page.following != following {
            page.following = following
            pages[id] = page
        }
        if var entry = kept[id], entry.page.following != following {
            entry.page.following = following
            kept[id] = entry
            store.setWikiValue(Self.pagePrefix + id, (try? JSON.plainEncoder.encode(entry)).flatMap { String(data: $0, encoding: .utf8) })
        }
    }

    // MARK: 「最近」 (M224, §34.3-6)

    /// GET /wiki/recent's `limit`: the Docs list shows 5 and 「もっと見る」 the rest.
    static let recentLimit = 20

    /// My recent pages, each with its newer metadata (the tree's row, the last read).
    var recentPages: [RecentPage] {
        (recent ?? []).map { entry in
            guard let shown = item(entry.id) else { return entry }
            let page = entry.page
            let newer = shown.version > page.version || (shown.version == page.version && shown.metaSeq >= page.metaSeq)
            return newer ? RecentPage(page: shown, visitedAt: entry.visitedAt) : entry
        }
    }

    /// GET /wiki/recent (one read at a time). A failure (offline, a server without it) keeps what was read: the lists
    /// leave the section out while there is nothing.
    func loadRecent() async {
        guard let api, !stopped else { return }
        if let running = recentRead { return await running.value }
        let read = Task { @MainActor in
            if let answer = try? await api.wikiRecent(limit: Self.recentLimit), !self.stopped { self.recent = self.merged(answer.pages) }
        }
        recentRead = read
        await read.value
        recentRead = nil
    }

    /// Reads the list again after `after` seconds (several events fold into one read), once it has been read.
    private func scheduleRecent(after delay: TimeInterval) {
        guard api != nil, recent != nil, recentTask == nil else { return }
        recentTask = Task { [weak self] in
            if delay > 0 { try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) }
            guard let self, !Task.isCancelled else { return }
            self.recentTask = nil
            await self.loadRecent()
        }
    }

    /// A page opened on this device: on top of 「最近」 at once (the server's list follows within its 10 minutes).
    func noteVisit(_ id: String, now: Date = Date()) {
        visits[id] = now
        putFirst(id)
    }

    private func putFirst(_ id: String) {
        guard var list = recent else { return }
        let index = list.firstIndex { $0.id == id }
        if index == 0 {
            if let at = visits[id].map(Self.iso), list[0].visitedAt != at { recent?[0].visitedAt = at }
            return
        }
        let known = index.map { list.remove(at: $0) }
        // Not known yet (a page outside the tree, never read here): it joins once it has been read (`received`).
        guard let page = item(id) ?? known?.page else { return }
        list.insert(RecentPage(page: page, visitedAt: visits[id].map(Self.iso) ?? known?.visitedAt ?? ""), at: 0)
        recent = Array(list.prefix(Self.recentLimit))
    }

    /// The server's list with this device's later visits: a page opened here since the server last noted it goes up,
    /// and one it has not listed yet joins while I can still read it (it is in the tree or was read here).
    private func merged(_ pages: [RecentPage]) -> [RecentPage] {
        guard !visits.isEmpty else { return pages }
        var keyed = pages.enumerated().map { offset, entry -> (Date, Int, RecentPage) in
            let server = parseIsoDate(entry.visitedAt) ?? .distantPast
            guard let local = visits[entry.id], local > server else { return (server, offset, entry) }
            return (local, offset, RecentPage(page: entry.page, visitedAt: Self.iso(local)))
        }
        let listed = Set(pages.map(\.id))
        for (id, local) in visits where !listed.contains(id) && !unreadable.contains(id) {
            guard let page = item(id), page.deletedAt == nil else { continue }
            keyed.append((local, pages.count, RecentPage(page: page, visitedAt: Self.iso(local))))
        }
        let ordered = keyed.sorted { a, b in
            if a.0 != b.0 { return a.0 > b.0 }
            if a.1 != b.1 { return a.1 < b.1 }
            return a.2.id < b.2.id
        }
        return Array(ordered.map(\.2).prefix(Self.recentLimit))
    }

    private static func iso(_ date: Date) -> String { date.formatted(Date.ISO8601FormatStyle(includingFractionalSeconds: true)) }

    func backlinks(_ id: String) async throws -> [WikiPageItem] {
        guard let api else { return [] }
        return try await api.pageBacklinks(id: id)
    }

    // MARK: M225 (§34.3-7): the history's restore, the trash, moving, who has access, the page's information

    private func requireApi() throws -> WikiApi {
        guard let api, !stopped else { throw ApiError.network(URLError(.notConnectedToInternet)) }
        return api
    }

    /// 「このバージョンに戻す」: what is typed here is saved first; the version's body then becomes a new version (one key,
    /// the same on a retry), and the open page reads it as after anyone's save.
    func restoreRevision(_ id: String, revisionId: String, retryDelay: TimeInterval = 0.7) async throws -> WikiPageOut {
        let api = try requireApi()
        await savers[id]?.flush()
        let key = UUID().uuidString.lowercased()
        var attempt = 0
        while true {
            do {
                let page = try await api.restorePageRevision(id: id, revisionId: revisionId, clientSaveId: key)
                received(page)
                savers[id]?.remoteVersion(page.item.version)
                return page
            } catch let error as ApiError where error.isRetryable && attempt < 2 {
                attempt += 1
                if retryDelay > 0 { try? await Task.sleep(nanoseconds: UInt64(Double(attempt) * retryDelay * 1_000_000_000)) }
            }
        }
    }

    func labelRevision(_ id: String, revisionId: String, label: String?) async throws -> CanvasRevisionMeta {
        let trimmed = label?.trimmingCharacters(in: .whitespacesAndNewlines)
        return try await requireApi().labelPageRevision(id: id, revisionId: revisionId,
                                                         label: trimmed.flatMap { $0.isEmpty ? nil : String($0.prefix(80)) })
    }

    func eraseRevision(_ id: String, revisionId: String) async throws -> CanvasRevisionMeta {
        try await requireApi().erasePageRevision(id: id, revisionId: revisionId)
    }

    /// 「ゴミ箱」: the pages there I may bring back (each the root of what went together), the newest first.
    func trashed() async throws -> [WikiPageItem] { try await requireApi().wikiTrash() }

    /// ⋯ 「ゴミ箱に移す」: the page and everything below it (what is typed is saved first). They leave the tree,
    /// 「お気に入り」 and 「最近」 at once; a row's database reads its rows again; the feed follows.
    func trash(_ id: String) async throws {
        let api = try requireApi()
        let known = item(id)
        await savers[id]?.flush()
        try await api.trashPage(id: id)
        dropSubtree(id)
        if known?.kind == "row", let databaseId = known?.parentId { rowsChanged(databaseId: databaseId, schemaVersion: nil) }
        await fetchChanges()
    }

    /// 「戻す」: back from the trash with what went with it (under its parent when that is still there, else at the top
    /// level keeping who sees it, §4.5); the tree takes it at once and the feed brings the pages below.
    func restore(_ id: String) async throws -> WikiPageOut {
        let page = try await requireApi().restorePage(id: id)
        unreadable.remove(id)
        received(page)
        if page.item.kind == "row", let databaseId = page.item.parentId { rowsChanged(databaseId: databaseId, schemaVersion: nil) }
        await fetchChanges()
        return page
    }

    /// An administrator's 「完全に削除」 of a page in the trash (with what went with it; not undoable, audited).
    func purge(_ id: String) async throws { try await requireApi().purgeWikiPage(id: id) }

    /// Who would gain or lose access if the page moved to `target` (nothing moves).
    func moveDryRun(_ id: String, to target: WikiMoveTarget) async throws -> WikiMoveOut {
        try await requireApi().movePage(id: id, WikiMove(target: target, dryRun: true))
    }

    /// The move: the page takes its new place in the tree at once (its new parent opens), the feed brings the rest
    /// (the siblings' places, the access below it), and an open page reads its breadcrumbs again.
    func move(_ id: String, to target: WikiMoveTarget, keepAccess: Bool) async throws -> WikiMoveOut {
        let out = try await requireApi().movePage(id: id, WikiMove(target: target, keepAccess: keepAccess))
        if var next = tree {
            if let page = out.page { next.upsert(page) } else { next.remove(id) }
            if next != tree { setTree(next) }
        }
        if let parentId = target.parentId { expanded.insert(parentId) }
        await fetchChanges()
        if let saver = savers[id] { await saver.refresh() }
        return out
    }

    /// Who has access (read only on the phone).
    func access(_ id: String) async throws -> WikiAccessOut { try await requireApi().pageAccess(id: id) }

    /// 「ページの情報」 and 「ページの記録」 (M224).
    func info(_ id: String) async throws -> WikiPageInfo { try await requireApi().pageInfo(id: id) }

    func activity(_ id: String, cursor: String? = nil) async throws -> WikiActivityPage {
        try await requireApi().pageActivity(id: id, cursor: cursor)
    }

    /// A page gone to the trash from here: it and the pages below it here leave the tree and my lists at once.
    private func dropSubtree(_ id: String) {
        let ids = [id] + (tree?.descendants(of: id) ?? [])
        let gone = Set(ids)
        if var next = tree {
            for page in ids { next.remove(page) }
            if next != tree { setTree(next) }
        }
        if let favorites, favorites.contains(where: { gone.contains($0.id) }) { self.favorites = favorites.filter { !gone.contains($0.id) } }
        if let recent, recent.contains(where: { gone.contains($0.id) }) { self.recent = recent.filter { !gone.contains($0.id) } }
        for page in ids { forget(page) }
    }

    // MARK: links (§3.3)

    /// What a `page:` link shows: the page's icon and title when I can read it, nil while not known yet.
    enum LinkState: Equatable {
        case page(title: String, icon: String?)
        case unreadable
    }

    func linkState(_ id: String) -> LinkState? {
        if let page = item(id) { return .page(title: page.displayTitle, icon: page.icon) }
        if let ref = refs[id] { return .page(title: ref.title.isEmpty ? tr("無題") : ref.title, icon: ref.icon) }
        if unreadable.contains(id) { return .unreadable }
        return nil
    }

    /// The links of a body that are not known yet are asked for (200 at a time); the ones not answered I cannot read.
    func resolveLinks(in body: String) async {
        await resolve(PageLink.ids(in: body))
    }

    func resolve(_ ids: [String]) async {
        guard let api else { return }
        let unknown = ids.filter { item($0) == nil && refs[$0] == nil && !unreadable.contains($0) && !resolving.contains($0) }
        guard !unknown.isEmpty else { return }
        resolving.formUnion(unknown)
        defer { resolving.subtract(unknown) }
        var start = 0
        while start < unknown.count {
            let chunk = Array(unknown[start..<min(start + 200, unknown.count)])
            start += 200
            do {
                let answered = try await api.resolvePages(ids: chunk)
                for ref in answered { refs[ref.id.lowercased()] = ref }
                let found = Set(answered.map { $0.id.lowercased() })
                for id in chunk where !found.contains(id) { unreadable.insert(id) }
            } catch {
                return // the network: asked again the next time the page shows
            }
        }
    }

    // MARK: kept pages (offline reading, §10: the 20 read most recently)

    private func keepPage(_ page: WikiPageOut, now: Date = Date()) {
        if let known = kept[page.id], known.page.item.version > page.item.version { return }
        let entry = WikiKeptPage(page: page, savedAt: now)
        kept[page.id] = entry
        store.setWikiValue(Self.pagePrefix + page.id, (try? JSON.plainEncoder.encode(entry)).flatMap { String(data: $0, encoding: .utf8) })
        guard kept.count > Self.keptPageLimit else { return }
        let oldest = kept.values.sorted { a, b in a.savedAt != b.savedAt ? a.savedAt < b.savedAt : a.page.id < b.page.id }
        for entry in oldest.prefix(kept.count - Self.keptPageLimit) { dropKeptPage(entry.page.id) }
    }

    private func touchKeptPage(_ id: String, now: Date = Date()) {
        guard var entry = kept[id] else { return }
        entry.savedAt = now
        kept[id] = entry
        store.setWikiValue(Self.pagePrefix + id, (try? JSON.plainEncoder.encode(entry)).flatMap { String(data: $0, encoding: .utf8) })
    }

    private func dropKeptPage(_ id: String) {
        guard kept.removeValue(forKey: id) != nil else { return }
        store.setWikiValue(Self.pagePrefix + id, nil)
    }

    // MARK: unsaved edits (`wiki:pending:<id>`, sent again with the same key after a restart)

    func pending(_ id: String) -> CanvasPendingState? {
        guard let raw = store.wikiValue(Self.pendingPrefix + id) else { return nil }
        return try? JSON.plainDecoder.decode(CanvasPendingState.self, from: Data(raw.utf8))
    }

    private func setPending(_ id: String, _ state: CanvasPendingState?) {
        store.setWikiValue(Self.pendingPrefix + id, state.flatMap { try? JSON.plainEncoder.encode($0) }.flatMap { String(data: $0, encoding: .utf8) })
    }

    // MARK: connection

    /// After (re)connecting: failed saves go out, open pages are read again, edits kept from before a relaunch resume.
    func online() {
        guard api != nil, !stopped else { return }
        reconnects += 1
        scheduleFavorites(after: 0) // M157: changed elsewhere while away
        scheduleRecent(after: 0) // M224: likewise (opened on another device, trashed, shared away)
        comments.online() // M227: the comments of the pages on screen (an event may have been missed)
        for saver in savers.values { saver.online() }
        for key in store.wikiKeys(prefix: Self.pendingPrefix) {
            let id = String(key.dropFirst(Self.pendingPrefix.count))
            guard savers[id] == nil, let saver = saver(id) else { continue }
            Task {
                await saver.settled()
                self.dropIfIdle(id)
            }
        }
    }

    /// Save everything typed now (the app goes to the background, sign-out).
    func flushAll() async {
        for saver in Array(savers.values) { await saver.flush() }
    }

    func stop() {
        stopped = true
        feedTask?.cancel()
        feedTask = nil
        favoritesTask?.cancel()
        favoritesTask = nil
        recentTask?.cancel()
        recentTask = nil
        comments.stop()
        for saver in savers.values { saver.dispose() }
        savers = [:]
        holds = [:]
    }
}

/// The canvas's save loop on a page: reads and saves go to the wiki's endpoints, and the page travels as a CanvasOut
/// (WikiPageContent.canvas). What the server sends whole is handed to the hub (breadcrumbs, children, the kept copy).
@MainActor
final class WikiSaverApi: CanvasApi {
    private let api: WikiApi
    private weak var hub: WikiHub?

    init(api: WikiApi, hub: WikiHub) {
        self.api = api
        self.hub = hub
    }

    func listCanvases(channelId: String, trashed: Bool) async throws -> [CanvasMeta] { [] }

    /// The page's ETag is its version and my level (`"v3-edit"`), M228: and `-f` while I follow it (`"v3-edit-f"`): a
    /// changed level or follow reads the page again.
    static func etag(version: Int?, level: WikiLevel?, following: Bool = false) -> String? {
        guard let version, let level else { return nil }
        return "\"v\(version)-\(level.rawValue)\(following ? "-f" : "")\""
    }

    func getCanvas(id: String, knownVersion: Int?) async throws -> CanvasOut? {
        let etag = Self.etag(version: knownVersion, level: hub?.level(of: id), following: hub?.isFollowing(id) ?? false)
        guard let page = try await api.getPage(id: id, etag: etag) else { return nil }
        hub?.received(page)
        return page.content.canvas
    }

    func saveCanvas(id: String, _ save: CanvasSaveIn) async throws -> CanvasSaveOut {
        let out = try await api.savePage(id: id, save)
        hub?.receivedContent(out.page)
        return CanvasSaveOut(canvas: out.page.canvas, submittedRevId: out.submittedRevId, merged: out.merged)
    }
}
