import Foundation

/// M122 (docs/WIKI.md §9.2 / §14): 「ドキュメント」 — the workspace's tree of pages (the server's `wiki`, M120). A page's
/// body is the canvas dialect, saved like a canvas's (§7.1), so the canvas's save loop, renderer and editor are reused:
/// a page goes through them as a `CanvasOut` (`WikiPageContent.canvas`).

/// What I may do with a page (§4.1): view reads (not even a tick), edit changes the body, title, icon and makes child
/// pages, full also shares, moves and trashes (the desktop's; the phone only shows sharing).
enum WikiLevel: String, Codable, Equatable, Comparable {
    case view, edit, full

    private var rank: Int {
        switch self {
        case .view: 1
        case .edit: 2
        case .full: 3
        }
    }

    static func < (a: WikiLevel, b: WikiLevel) -> Bool { a.rank < b.rank }

    /// An unknown level (a newer server's) reads as view: nothing is offered that the server might refuse.
    init(raw: String?) { self = raw.flatMap(WikiLevel.init(rawValue:)) ?? .view }
}

/// A page without its body, as I see it (`PageItem`: the tree, the change feed, search, child pages, backlinks). The
/// `wiki.page.updated` event carries the same without `my_level` / `private` (`PageMeta`): they decode as view / false
/// and the tree keeps its own.
struct WikiPageItem: Codable, Identifiable, Equatable {
    let id: String
    /// nil: top level, or (for me) a page whose parent I cannot read (it shows at the top level, §4.6).
    var parentId: String?
    /// The order among siblings: compared byte by byte, ties by id (WikiTree.precedes).
    var position: String
    /// page | database | row (database and row come with M123/M124).
    var kind: String
    var title: String
    /// One emoji or a `:custom:` name.
    var icon: String?
    var version: Int
    var headRevId: String
    var metaSeq: Int
    var inheritAccess: Bool
    var taskTotal: Int
    var taskDone: Int
    let createdBy: String
    var updatedBy: String
    let createdAt: String
    var updatedAt: String
    var deletedAt: String?
    var myLevel: WikiLevel
    /// Only I can see it: top level for me, it is listed under 「プライベート」 (§3.1).
    var isPrivate: Bool
    /// M146 (§22.3 / §24.3): a page template (top level, never in the tree) or a database's row template.
    var isTemplate: Bool
    // M157 (WIKI.md §33.2): the cover, the look and the lock (the same for everyone; an older server sends none of them).
    /// The cover: an image of this page (GET /attachments/{id}/content), nil for none.
    var coverAttachmentId: String? = nil
    /// Where the cover is cut vertically: 0 (its top) … 100 (its bottom), as CSS `object-position: 50% <offset>%`.
    var coverOffset: Int = 50
    var fullWidth = false
    var smallText = false
    /// default | serif | mono (an unknown one reads as default).
    var font = "default"
    /// Locked (§33.4): the body, title, look, place and the trash are refused (409 wiki_page_locked) until someone with
    /// full access unlocks it; who locked it and when.
    var locked = false
    var lockedBy: String? = nil
    var lockedAt: String? = nil

    enum CodingKeys: String, CodingKey {
        case id, parentId, position, kind, title, icon, version, headRevId, metaSeq, inheritAccess, taskTotal, taskDone, createdBy, updatedBy
        case createdAt, updatedAt, deletedAt, myLevel, isTemplate
        case isPrivate = "private"
        case coverAttachmentId, coverOffset, fullWidth, smallText, font, locked, lockedBy, lockedAt
    }

    init(id: String, parentId: String? = nil, position: String = "a0", kind: String = "page", title: String, icon: String? = nil,
         version: Int = 1, headRevId: String = "", metaSeq: Int = 1, inheritAccess: Bool = true, taskTotal: Int = 0, taskDone: Int = 0,
         createdBy: String = "", updatedBy: String = "", createdAt: String = "", updatedAt: String = "", deletedAt: String? = nil,
         myLevel: WikiLevel = .edit, isPrivate: Bool = false, isTemplate: Bool = false, coverAttachmentId: String? = nil, coverOffset: Int = 50,
         smallText: Bool = false, font: String = "default", locked: Bool = false, lockedBy: String? = nil, lockedAt: String? = nil) {
        self.id = id
        self.parentId = parentId
        self.position = position
        self.kind = kind
        self.title = title
        self.icon = icon
        self.version = version
        self.headRevId = headRevId
        self.metaSeq = metaSeq
        self.inheritAccess = inheritAccess
        self.taskTotal = taskTotal
        self.taskDone = taskDone
        self.createdBy = createdBy
        self.updatedBy = updatedBy
        self.createdAt = createdAt
        self.updatedAt = updatedAt
        self.deletedAt = deletedAt
        self.myLevel = myLevel
        self.isPrivate = isPrivate
        self.isTemplate = isTemplate
        self.coverAttachmentId = coverAttachmentId
        self.coverOffset = coverOffset
        self.smallText = smallText
        self.font = font
        self.locked = locked
        self.lockedBy = lockedBy
        self.lockedAt = lockedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        parentId = try c.decodeIfPresent(String.self, forKey: .parentId)
        position = try c.decodeIfPresent(String.self, forKey: .position) ?? ""
        kind = try c.decodeIfPresent(String.self, forKey: .kind) ?? "page"
        title = try c.decodeIfPresent(String.self, forKey: .title) ?? ""
        icon = try c.decodeIfPresent(String.self, forKey: .icon)
        version = try c.decode(Int.self, forKey: .version)
        headRevId = try c.decode(String.self, forKey: .headRevId)
        metaSeq = try c.decodeIfPresent(Int.self, forKey: .metaSeq) ?? 0
        inheritAccess = try c.decodeIfPresent(Bool.self, forKey: .inheritAccess) ?? true
        taskTotal = try c.decodeIfPresent(Int.self, forKey: .taskTotal) ?? 0
        taskDone = try c.decodeIfPresent(Int.self, forKey: .taskDone) ?? 0
        createdBy = try c.decodeIfPresent(String.self, forKey: .createdBy) ?? ""
        updatedBy = try c.decodeIfPresent(String.self, forKey: .updatedBy) ?? ""
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt) ?? ""
        deletedAt = try c.decodeIfPresent(String.self, forKey: .deletedAt)
        myLevel = WikiLevel(raw: try c.decodeIfPresent(String.self, forKey: .myLevel))
        isPrivate = try c.decodeIfPresent(Bool.self, forKey: .isPrivate) ?? false
        isTemplate = try c.decodeIfPresent(Bool.self, forKey: .isTemplate) ?? false
        coverAttachmentId = (try? c.decodeIfPresent(String.self, forKey: .coverAttachmentId)) ?? nil
        coverOffset = min(100, max(0, (try? c.decodeIfPresent(Int.self, forKey: .coverOffset)) ?? 50))
        fullWidth = (try? c.decodeIfPresent(Bool.self, forKey: .fullWidth)) ?? false
        smallText = (try? c.decodeIfPresent(Bool.self, forKey: .smallText)) ?? false
        font = (try? c.decodeIfPresent(String.self, forKey: .font)) ?? "default"
        locked = (try? c.decodeIfPresent(Bool.self, forKey: .locked)) ?? false
        lockedBy = (try? c.decodeIfPresent(String.self, forKey: .lockedBy)) ?? nil
        lockedAt = (try? c.decodeIfPresent(String.self, forKey: .lockedAt)) ?? nil
    }

    /// M157: the reader's look of this page (its font and small text).
    var look: CanvasLook { CanvasLook(font: font, small: smallText) }

    /// The title as lists show it (an untitled page: 「無題」, as the server names a new one).
    var displayTitle: String {
        let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? tr("無題") : trimmed
    }

    /// The newer metadata of an event (wiki.page.updated has no level, privacy or place: those stay mine).
    func updated(with meta: WikiPageItem) -> WikiPageItem {
        guard meta.version >= version else { return self }
        var next = meta
        next.myLevel = myLevel
        next.isPrivate = isPrivate
        next.parentId = parentId
        next.position = position
        next.metaSeq = max(metaSeq, meta.metaSeq)
        return next
    }
}

/// M157 (WIKI.md §33.2): GET /wiki/favorites and the answer of PUT / DELETE …/favorite — my starred pages in my order
/// (only the live ones I can read now; rows and templates too).
struct WikiFavoritesOut: Codable, Equatable {
    var pages: [WikiPageItem] = []
}

/// M224 (WIKI.md §34.3-6): a page I opened lately (`RecentPage`: the page's fields and `visited_at`). The server notes
/// a visit when GET /wiki/pages/{id} answers the page (at most once every 10 minutes).
struct RecentPage: Codable, Equatable, Identifiable {
    var page: WikiPageItem
    /// When I last opened it (ISO 8601; this device's own time for a page opened here since).
    var visitedAt: String

    var id: String { page.id }

    private enum Keys: String, CodingKey { case visitedAt }

    init(page: WikiPageItem, visitedAt: String) {
        self.page = page
        self.visitedAt = visitedAt
    }

    init(from decoder: Decoder) throws {
        page = try WikiPageItem(from: decoder)
        visitedAt = (try? decoder.container(keyedBy: Keys.self).decodeIfPresent(String.self, forKey: .visitedAt)) ?? ""
    }

    func encode(to encoder: Encoder) throws {
        try page.encode(to: encoder)
        var c = encoder.container(keyedBy: Keys.self)
        try c.encode(visitedAt, forKey: .visitedAt)
    }
}

/// GET /wiki/recent: my recent pages, the newest first — only the live ones I can read now (rows and templates too).
struct RecentPagesOut: Codable, Equatable {
    var pages: [RecentPage] = []
}

/// An ancestor in the breadcrumbs, root first. One I cannot read has no id, title or icon (「…」, §4.6).
struct WikiCrumb: Codable, Equatable {
    var id: String?
    var title: String?
    var icon: String?
    var readable: Bool
}

/// A page with its body (`PageContent`: the answer to a save, a conflict's head).
struct WikiPageContent: Codable, Equatable {
    var item: WikiPageItem
    var body: String

    private enum Keys: String, CodingKey { case body }

    init(item: WikiPageItem, body: String) {
        self.item = item
        self.body = body
    }

    init(from decoder: Decoder) throws {
        item = try WikiPageItem(from: decoder)
        body = try decoder.container(keyedBy: Keys.self).decode(String.self, forKey: .body)
    }

    func encode(to encoder: Encoder) throws {
        try item.encode(to: encoder)
        var c = encoder.container(keyedBy: Keys.self)
        try c.encode(body, forKey: .body)
    }

    /// The page as the canvas's save loop holds a document. `channelId` names no conversation; `editPolicy` carries my
    /// level (the loop never reads either).
    var canvas: CanvasOut {
        CanvasOut(id: item.id, channelId: WikiPageContent.channel, title: item.title, version: item.version, headRevId: item.headRevId,
                  isChannelTab: false, editPolicy: item.myLevel.rawValue, templateKey: nil, shareMessageId: nil, taskTotal: item.taskTotal,
                  taskDone: item.taskDone, createdBy: item.createdBy, updatedBy: item.updatedBy, createdAt: item.createdAt,
                  updatedAt: item.updatedAt, deletedAt: nil, body: body)
    }

    /// The save loop's `channelId` for pages (its unsaved state is kept under `wiki:pending:<id>`, not `canvas:<id>`).
    static let channel = "wiki"
}

/// GET /wiki/pages/{id}: the page, its breadcrumbs (root first) and the child pages I can read, in order.
struct WikiPageOut: Codable, Equatable {
    var content: WikiPageContent
    var breadcrumbs: [WikiCrumb]
    var children: [WikiPageItem]
    /// M228 (WIKI.md §34.3-9): whether I follow the page (false from a server before it).
    var following: Bool

    var item: WikiPageItem { content.item }
    var id: String { content.item.id }
    var body: String { content.body }

    private enum Keys: String, CodingKey { case breadcrumbs, children, following }

    init(content: WikiPageContent, breadcrumbs: [WikiCrumb] = [], children: [WikiPageItem] = [], following: Bool = false) {
        self.content = content
        self.breadcrumbs = breadcrumbs
        self.children = children
        self.following = following
    }

    init(from decoder: Decoder) throws {
        content = try WikiPageContent(from: decoder)
        let c = try decoder.container(keyedBy: Keys.self)
        breadcrumbs = try c.decodeIfPresent([WikiCrumb].self, forKey: .breadcrumbs) ?? []
        children = try c.decodeIfPresent([WikiPageItem].self, forKey: .children) ?? []
        following = (try? c.decodeIfPresent(Bool.self, forKey: .following)) ?? false
    }

    func encode(to encoder: Encoder) throws {
        try content.encode(to: encoder)
        var c = encoder.container(keyedBy: Keys.self)
        try c.encode(breadcrumbs, forKey: .breadcrumbs)
        try c.encode(children, forKey: .children)
        try c.encode(following, forKey: .following)
    }

    /// A save's answer (or a conflict's head) over what was read: the body and metadata are the newer ones.
    func with(content newer: WikiPageContent) -> WikiPageOut {
        guard newer.item.version >= content.item.version else { return self }
        var next = self
        next.content = newer
        return next
    }
}

/// GET /wiki/tree: every page I can read (not database rows) and the change feed's position.
struct WikiTreeOut: Codable, Equatable {
    let pages: [WikiPageItem]
    let cursor: Int
}

/// GET /wiki/changes?since=: pages I can read that changed, ids to drop, the next `since`; `reset`: read the tree again.
struct WikiChangesOut: Codable, Equatable {
    var pages: [WikiPageItem] = []
    var removed: [String] = []
    var cursor: Int
    var reset: Bool = false
}

/// POST /wiki/pages/resolve: a `page:` link's current title and icon (only pages I can read are answered).
struct WikiPageRef: Codable, Equatable, Identifiable {
    let id: String
    var title: String
    var icon: String?
    var kind: String
}

/// PUT /wiki/pages/{id}/content (the canvas's save, CANVAS.md §4.4).
struct WikiSaveOut: Codable, Equatable {
    let page: WikiPageContent
    let submittedRevId: String
    let merged: Bool
}

/// The details of 409 page_conflict / page_base_expired (the canvas's shape with a page as the head).
struct WikiConflictDetails: Decodable {
    let head: WikiPageContent
    var conflicts: [CanvasConflict]? = nil
    var timedOut: Bool? = nil
}

/// A new page (POST /wiki/pages). `access` only for a top-level page: workspace (everyone edits, I manage it) or private
/// (me only), §4.2 / Q2; a child page takes its parent's.
struct WikiPageCreate: Equatable {
    var parentId: String?
    var title: String?
    var icon: String?
    var access: String = "workspace"
    var clientSaveId: String
    var tz: String? = TimeZone.current.identifier
    /// M146: start from a template (GET /wiki/templates); the server fills the title, icon and body (placeholders put in
    /// with `tz`, files copied). Left out: blank.
    var template: WikiTemplateChoice? = nil

    var json: JSONValue {
        var fields: [String: JSONValue] = ["client_save_id": .string(clientSaveId), "kind": .string("page")]
        if let parentId { fields["parent_id"] = .string(parentId) } else { fields["access"] = .string(access) }
        if let title, !title.isEmpty { fields["title"] = .string(title) }
        if let icon, !icon.isEmpty { fields["icon"] = .string(icon) }
        if let tz { fields["tz"] = .string(tz) }
        template?.add(to: &fields)
        return .object(fields)
    }
}

// MARK: templates and duplicates (M146, docs/WIKI.md §22.3 / §24.3)

/// A template to start a page from: a built-in one (`template_key`, the canvases' templates) or a page template I can
/// read (`template_page_id`). The two are never sent together.
enum WikiTemplateChoice: Equatable, Hashable {
    case builtin(key: String)
    case page(id: String)

    func add(to fields: inout [String: JSONValue]) {
        switch self {
        case .builtin(let key): fields["template_key"] = .string(key)
        case .page(let id): fields["template_page_id"] = .string(id)
        }
    }
}

/// GET /wiki/templates: the page templates I can read (newest first) and the built-in templates not hidden.
struct WikiTemplatesOut: Codable, Equatable {
    var pages: [WikiPageItem] = []
    var builtins: [CanvasTemplateOut] = []

    init(pages: [WikiPageItem] = [], builtins: [CanvasTemplateOut] = []) {
        self.pages = pages
        self.builtins = builtins
    }

    private enum CodingKeys: String, CodingKey { case pages, builtins }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pages = try c.decodeIfPresent([WikiPageItem].self, forKey: .pages) ?? []
        builtins = (try c.decodeIfPresent([CanvasTemplateOut].self, forKey: .builtins) ?? []).filter { !$0.hidden }
    }
}

/// POST /wiki/pages/{id}/apply-template: 「テンプレートから始める」 on an empty page (409 wiki_page_not_empty otherwise).
struct WikiTemplateApply: Equatable {
    var template: WikiTemplateChoice
    var clientSaveId: String
    var tz: String? = TimeZone.current.identifier

    var json: JSONValue {
        var fields: [String: JSONValue] = ["client_save_id": .string(clientSaveId)]
        template.add(to: &fields)
        if let tz { fields["tz"] = .string(tz) }
        return .object(fields)
    }
}

/// POST /wiki/pages/{id}/duplicate: 「複製」. Left out, the copy goes beside the original (same parent) with the server's
/// 「（コピー）」 title; `topLevel` sends `parent_id: null` (after 403 page_edit_restricted on the parent).
struct WikiDuplicate: Equatable {
    var clientSaveId: String
    var topLevel = false

    var json: JSONValue {
        var fields: [String: JSONValue] = ["client_save_id": .string(clientSaveId)]
        if topLevel { fields["parent_id"] = .null }
        return .object(fields)
    }
}

/// The duplicate's answer: the copy, and for a row its cells.
struct WikiDuplicateOut: Decodable, Equatable {
    var page: WikiPageOut
    var row: DbRowWithRefs?
}

/// One version in a page's history (`PageRevisionMeta`), as the canvas's history list shows it.
struct WikiRevisionMeta: Decodable {
    let id: String
    let pageId: String
    let version: Int?
    let kind: String
    let parentRevId: String?
    let authorId: String
    let title: String
    let label: String?
    let linesAdded: Int
    let linesRemoved: Int
    let createdAt: String

    var canvas: CanvasRevisionMeta {
        CanvasRevisionMeta(id: id, canvasId: pageId, version: version, kind: kind, parentRevId: parentRevId, authorId: authorId, title: title,
                           label: label, linesAdded: linesAdded, linesRemoved: linesRemoved, createdAt: createdAt)
    }
}

struct WikiRevisionPage: Decodable {
    let items: [WikiRevisionMeta]
    let nextCursor: String?
}

struct WikiRevisionOut: Decodable {
    let id: String
    let kind: String
    let authorId: String
    let title: String
    let label: String?
    let createdAt: String
    let body: String
}

/// One hit of `GET /search/pages` (§8.1).
struct PageSearchHit: Codable, Identifiable, Equatable {
    let page: WikiPageItem
    let snippet: String
    var score: Double = 0
    var id: String { page.id }
}

struct PageSearchOut: Codable {
    let hits: [PageSearchHit]
    let keywords: [String]
    var filters: SearchFilters? = nil
    let limit: Int
    let offset: Int
    let hasMore: Bool
    var total: Int? = nil
    var totalCapped: Bool? = nil
}

/// In bootstrap: the change feed's position; absent from a server without the wiki.
struct WikiBootstrap: Codable, Equatable {
    let changeSeq: Int
}

/// A `page_mention` / `page_shared` activity item's page (§14.2), listed while I can read the page. M227: a
/// `page_comment` item's too, with the thread it opens and the comment its excerpt is of. M228: a `page_update` item's
/// (someone else saved a page I follow; one item per page while unread and on the same day): `revId` the newest
/// version, `fromRevId` the one before the first save, and the lines added and removed since (no excerpt).
struct ActivityPage: Codable, Equatable {
    let itemId: String
    let pageId: String
    var title: String = ""
    var icon: String? = nil
    var excerpt: String = ""
    var revId: String? = nil
    var level: String? = nil
    var threadId: String? = nil
    var commentId: String? = nil
    var fromRevId: String? = nil
    var linesAdded: Int? = nil
    var linesRemoved: Int? = nil

    init(itemId: String, pageId: String, title: String = "", icon: String? = nil, excerpt: String = "", revId: String? = nil, level: String? = nil,
         threadId: String? = nil, commentId: String? = nil, fromRevId: String? = nil, linesAdded: Int? = nil, linesRemoved: Int? = nil) {
        self.itemId = itemId
        self.pageId = pageId
        self.title = title
        self.icon = icon
        self.excerpt = excerpt
        self.revId = revId
        self.level = level
        self.threadId = threadId
        self.commentId = commentId
        self.fromRevId = fromRevId
        self.linesAdded = linesAdded
        self.linesRemoved = linesRemoved
    }

    private enum CodingKeys: String, CodingKey {
        case itemId, pageId, title, icon, excerpt, revId, level, threadId, commentId, fromRevId, linesAdded, linesRemoved
    }

    /// The ids are required (the row opens the page); the words read as empty when missing.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        itemId = try c.decode(String.self, forKey: .itemId)
        pageId = try c.decode(String.self, forKey: .pageId)
        title = (try? c.decodeIfPresent(String.self, forKey: .title)) ?? ""
        icon = try? c.decodeIfPresent(String.self, forKey: .icon)
        excerpt = (try? c.decodeIfPresent(String.self, forKey: .excerpt)) ?? ""
        revId = try? c.decodeIfPresent(String.self, forKey: .revId)
        level = try? c.decodeIfPresent(String.self, forKey: .level)
        threadId = (try? c.decodeIfPresent(String.self, forKey: .threadId)) ?? nil
        commentId = (try? c.decodeIfPresent(String.self, forKey: .commentId)) ?? nil
        fromRevId = (try? c.decodeIfPresent(String.self, forKey: .fromRevId)) ?? nil
        linesAdded = (try? c.decodeIfPresent(Int.self, forKey: .linesAdded)) ?? nil
        linesRemoved = (try? c.decodeIfPresent(Int.self, forKey: .linesRemoved)) ?? nil
    }
}

/// M228 (WIKI.md §34.3-9): PUT / DELETE /wiki/pages/{id}/follow — whether I follow the page now, and why (`auto`: I made
/// it or commented on it; `manual`: 「フォロー」; nil when I do not).
struct WikiFollowOut: Codable, Equatable {
    var pageId: String
    var following: Bool
    var reason: String? = nil

    init(pageId: String, following: Bool, reason: String? = nil) {
        self.pageId = pageId
        self.following = following
        self.reason = reason
    }

    private enum CodingKeys: String, CodingKey { case pageId, following, reason }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pageId = (try? c.decodeIfPresent(String.self, forKey: .pageId)) ?? ""
        following = try c.decode(Bool.self, forKey: .following)
        reason = (try? c.decodeIfPresent(String.self, forKey: .reason)) ?? nil
    }
}

/// wiki.mentioned / wiki.shared (to me, while I can read the page): the in-app notice's words.
struct WikiNotice: Decodable, Equatable {
    let pageId: String
    var title: String
    var byUserId: String
    /// wiki.shared only.
    var level: String?

    init(pageId: String, title: String, byUserId: String, level: String? = nil) {
        self.pageId = pageId
        self.title = title
        self.byUserId = byUserId
        self.level = level
    }

    private enum CodingKeys: String, CodingKey { case pageId, title, byUserId, level }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pageId = try c.decode(String.self, forKey: .pageId)
        title = (try? c.decodeIfPresent(String.self, forKey: .title)) ?? ""
        byUserId = (try? c.decodeIfPresent(String.self, forKey: .byUserId)) ?? ""
        level = try? c.decodeIfPresent(String.self, forKey: .level)
    }

    /// 「〇〇 が「題名」であなたをメンションしました」 / 「〇〇 が「題名」を共有しました」 (the push's words, §9.3).
    func text(shared: Bool, nameOf: (String) -> String?) -> String {
        let who = nameOf(byUserId) ?? tr("メンバー")
        let title = title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? tr("ページ") : title
        return shared ? tr("\(who) が「\(title)」を共有しました") : tr("\(who) が「\(title)」であなたをメンションしました")
    }
}

// MARK: M225 (docs/WIKI.md §34.3-7): moving, the trash, who has access, the page's information

/// Where a page goes (POST /wiki/pages/{id}/move): under `parentId` (nil: the top level), before or after a sibling
/// there (neither: the server puts it at the end).
struct WikiMoveTarget: Equatable, Hashable {
    var parentId: String?
    var beforeId: String? = nil
    var afterId: String? = nil
}

/// POST /wiki/pages/{id}/move. `dryRun`: only who would gain or lose access (nothing moves). `keepAccess`: who sees it
/// stays as it is (its effective entries become its own and it stops taking its parent's, §4.5).
struct WikiMove: Equatable {
    var target: WikiMoveTarget
    var keepAccess = false
    var dryRun = false

    var json: JSONValue {
        .object([
            "parent_id": target.parentId.map { .string($0) } ?? .null,
            "before_id": target.beforeId.map { .string($0) } ?? .null,
            "after_id": target.afterId.map { .string($0) } ?? .null,
            "keep_access": .bool(keepAccess),
            "dry_run": .bool(dryRun),
        ])
    }
}

/// Everyone in the workspace, a group or a person (`principal_type`: workspace | group | user; the id nil for
/// everyone).
struct WikiPrincipal: Equatable, Hashable {
    var type: String
    var id: String?

    var key: String { type + ":" + (id ?? "") }
}

/// A principal whose level on the moved page would change (MoveOut `changes`). A level is view | edit | full (nil:
/// none; an unknown one of a newer server is kept as its text).
struct WikiAccessChange: Codable, Equatable, Identifiable {
    var principalType: String
    var principalId: String?
    var before: String?
    var after: String?

    var principal: WikiPrincipal { WikiPrincipal(type: principalType, id: principalId) }
    var id: String { principal.key }
}

/// The answer of a move (or its dry run): the page after it (nil for a dry run), the changes on the page itself (its
/// subpages follow where they take its access) and whether nobody could manage it afterwards (then only a move that
/// keeps who sees it is possible).
struct WikiMoveOut: Codable, Equatable {
    var dryRun: Bool
    var page: WikiPageItem?
    var changes: [WikiAccessChange] = []
    var managerLost: Bool = false
}

/// A page's own entry (AccessOut `own`).
struct WikiGrant: Codable, Equatable {
    var principalType: String
    var principalId: String?
    var level: String
}

/// An entry of a page's effective access: who, the level, and where it comes from — this page, or an ancestor
/// (`sourceTitle` when I can read it, else 「上位のページ」: neither its id nor its title then).
struct WikiEffectiveGrant: Codable, Equatable, Identifiable {
    var principalType: String
    var principalId: String?
    var level: String
    var sourcePageId: String?
    var inherited: Bool = false
    var sourceTitle: String?

    var principal: WikiPrincipal { WikiPrincipal(type: principalType, id: principalId) }
    var id: String { principal.key }
}

/// GET /wiki/pages/{id}/access (anyone who can read the page): the page's own entries, the effective ones and my
/// level. The phone only shows it (changing it stays the computer's, §34.6 U7).
struct WikiAccessOut: Codable, Equatable {
    var pageId: String
    var inheritAccess: Bool
    var own: [WikiGrant] = []
    var effective: [WikiEffectiveGrant] = []
    var myLevel: String
}

/// M224 (§34.10): one author of the page's versions.
struct WikiPageEditor: Codable, Equatable, Identifiable {
    var userId: String
    var versions: Int
    var lastEditedAt: String

    var id: String { userId }
}

/// How many opened the page in the last `days` days, and how often — counts only, never who.
struct WikiPageViews: Codable, Equatable {
    var days: Int = 30
    var viewers: Int = 0
    var views: Int = 0
}

/// GET /wiki/pages/{id}/info (M224, 「ページの情報」).
struct WikiPageInfo: Codable, Equatable {
    var pageId: String
    var createdAt: String
    var createdBy: String
    var updatedAt: String
    var updatedBy: String
    var versions: Int = 0
    var backlinks: Int = 0
    var children: Int = 0
    var editors: [WikiPageEditor] = []
    var views = WikiPageViews()
}

/// One entry of 「ページの記録」 (GET /wiki/pages/{id}/activity): created | edited | imported | version_restored |
/// revision_erased | renamed | icon_changed | moved | trashed | restored | locked | unlocked | access_changed |
/// schema_changed | view_changed (an unknown one of a newer server shows who and when).
struct WikiActivityItem: Codable, Equatable {
    var kind: String
    var at: String
    var actorId: String?
    var count: Int = 1
    var since: String?
    var titleBefore: String?
    var titleAfter: String?
    var iconBefore: String?
    var iconAfter: String?
    /// Where it was / went (nil: the top level; a page I cannot read now has no id or title: 「…」).
    var fromParent: WikiCrumb?
    var toParent: WikiCrumb?

    init(kind: String, at: String, actorId: String? = nil, count: Int = 1, since: String? = nil, titleBefore: String? = nil,
         titleAfter: String? = nil, iconBefore: String? = nil, iconAfter: String? = nil, fromParent: WikiCrumb? = nil,
         toParent: WikiCrumb? = nil) {
        self.kind = kind
        self.at = at
        self.actorId = actorId
        self.count = count
        self.since = since
        self.titleBefore = titleBefore
        self.titleAfter = titleAfter
        self.iconBefore = iconBefore
        self.iconAfter = iconAfter
        self.fromParent = fromParent
        self.toParent = toParent
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = try c.decode(String.self, forKey: .kind)
        at = try c.decode(String.self, forKey: .at)
        actorId = try c.decodeIfPresent(String.self, forKey: .actorId)
        count = (try? c.decodeIfPresent(Int.self, forKey: .count)) ?? 1
        since = (try? c.decodeIfPresent(String.self, forKey: .since)) ?? nil
        titleBefore = (try? c.decodeIfPresent(String.self, forKey: .titleBefore)) ?? nil
        titleAfter = (try? c.decodeIfPresent(String.self, forKey: .titleAfter)) ?? nil
        iconBefore = (try? c.decodeIfPresent(String.self, forKey: .iconBefore)) ?? nil
        iconAfter = (try? c.decodeIfPresent(String.self, forKey: .iconAfter)) ?? nil
        fromParent = (try? c.decodeIfPresent(WikiCrumb.self, forKey: .fromParent)) ?? nil
        toParent = (try? c.decodeIfPresent(WikiCrumb.self, forKey: .toParent)) ?? nil
    }
}

/// The newest first; `nextCursor` for older ones (nil: the end, where `created` is).
struct WikiActivityPage: Codable, Equatable {
    var items: [WikiActivityItem] = []
    var nextCursor: String?
}
