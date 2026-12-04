import Foundation

/// M226 / M227 (docs/WIKI.md §34.11, §34.17): the comments of a Docs page, as GET /wiki/pages/{id}/comments sends them.
/// A thread points at a range of the body (`anchor`, kept outside the body and moved by the server on every new head) or
/// at the whole page (`anchor` nil). Phones start threads on a block (its lines and its first words, §34.3-8).

/// Where a thread points. `state` ok: the lines hold the quote; orphaned: the words are gone (the thread stays, its quote
/// shown as 「元の文は変わりました」, no mark in the text). `revId`: the version the lines are of (the head for an open
/// thread, the head when it was resolved for a resolved one).
struct CommentAnchor: Codable, Equatable {
    var lineStart: Int
    var lineEnd: Int
    var quote: String
    var prefix: String = ""
    var suffix: String = ""
    var state: String = "ok"
    var revId: String = ""

    var orphaned: Bool { state == "orphaned" }

    init(lineStart: Int, lineEnd: Int, quote: String, prefix: String = "", suffix: String = "", state: String = "ok", revId: String = "") {
        self.lineStart = lineStart
        self.lineEnd = lineEnd
        self.quote = quote
        self.prefix = prefix
        self.suffix = suffix
        self.state = state
        self.revId = revId
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        lineStart = try c.decode(Int.self, forKey: .lineStart)
        lineEnd = (try? c.decodeIfPresent(Int.self, forKey: .lineEnd)) ?? lineStart
        quote = (try? c.decodeIfPresent(String.self, forKey: .quote)) ?? ""
        prefix = (try? c.decodeIfPresent(String.self, forKey: .prefix)) ?? ""
        suffix = (try? c.decodeIfPresent(String.self, forKey: .suffix)) ?? ""
        // An unknown state of a newer server draws no mark (as orphaned would not).
        state = (try? c.decodeIfPresent(String.self, forKey: .state)) ?? "ok"
        revId = (try? c.decodeIfPresent(String.self, forKey: .revId)) ?? ""
    }
}

/// One comment. A deleted one (`deleted`, its body "") stays while its thread has living comments: 「このコメントは削除されました」.
struct WikiComment: Codable, Equatable, Identifiable {
    let id: String
    var threadId: String
    var authorId: String
    /// The message format (mentions as `<@uuid>`), up to 4,000 characters.
    var body: String
    var createdAt: String
    var editedAt: String?
    var deleted: Bool

    init(id: String, threadId: String, authorId: String, body: String, createdAt: String, editedAt: String? = nil, deleted: Bool = false) {
        self.id = id
        self.threadId = threadId
        self.authorId = authorId
        self.body = body
        self.createdAt = createdAt
        self.editedAt = editedAt
        self.deleted = deleted
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        threadId = (try? c.decodeIfPresent(String.self, forKey: .threadId)) ?? id
        authorId = (try? c.decodeIfPresent(String.self, forKey: .authorId)) ?? ""
        body = (try? c.decodeIfPresent(String.self, forKey: .body)) ?? ""
        createdAt = (try? c.decodeIfPresent(String.self, forKey: .createdAt)) ?? ""
        editedAt = (try? c.decodeIfPresent(String.self, forKey: .editedAt)) ?? nil
        deleted = (try? c.decodeIfPresent(Bool.self, forKey: .deleted)) ?? false
    }
}

/// A thread: its id is its first comment's; only that one has the anchor and the resolution.
struct CommentThread: Codable, Equatable, Identifiable {
    let id: String
    var pageId: String
    /// nil: the whole page.
    var anchor: CommentAnchor?
    var resolvedAt: String?
    var resolvedBy: String?
    var createdAt: String
    var lastAt: String
    var unreadCount: Int
    var comments: [WikiComment]

    init(id: String, pageId: String, anchor: CommentAnchor? = nil, resolvedAt: String? = nil, resolvedBy: String? = nil, createdAt: String = "",
         lastAt: String = "", unreadCount: Int = 0, comments: [WikiComment] = []) {
        self.id = id
        self.pageId = pageId
        self.anchor = anchor
        self.resolvedAt = resolvedAt
        self.resolvedBy = resolvedBy
        self.createdAt = createdAt
        self.lastAt = lastAt
        self.unreadCount = unreadCount
        self.comments = comments
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        pageId = (try? c.decodeIfPresent(String.self, forKey: .pageId)) ?? ""
        anchor = (try? c.decodeIfPresent(CommentAnchor.self, forKey: .anchor)) ?? nil
        resolvedAt = (try? c.decodeIfPresent(String.self, forKey: .resolvedAt)) ?? nil
        resolvedBy = (try? c.decodeIfPresent(String.self, forKey: .resolvedBy)) ?? nil
        createdAt = (try? c.decodeIfPresent(String.self, forKey: .createdAt)) ?? ""
        lastAt = (try? c.decodeIfPresent(String.self, forKey: .lastAt)) ?? createdAt
        unreadCount = (try? c.decodeIfPresent(Int.self, forKey: .unreadCount)) ?? 0
        comments = (try? c.decodeIfPresent([WikiComment].self, forKey: .comments)) ?? []
    }

    var resolved: Bool { resolvedAt != nil }

    /// Who started it (its first comment's author; nil when that one is gone from the list).
    var starterId: String? { comments.first { $0.id == id }?.authorId }

    /// A mark in the text: open, and its words still there.
    var marked: Bool { !resolved && anchor.map { !$0.orphaned } ?? false }
}

/// GET /wiki/pages/{id}/comments: the open threads (by where they are in the page, the whole page's after them, oldest
/// first) then the resolved ones (the newest 100); my read position (`readAt`, the same on every device) and how many
/// comments by others came after it.
struct CommentsOut: Codable, Equatable {
    var pageId: String
    var headRevId: String
    var threads: [CommentThread]
    var openCount: Int
    var resolvedCount: Int
    var readAt: String?
    var unreadCount: Int

    init(pageId: String, headRevId: String = "", threads: [CommentThread] = [], openCount: Int? = nil, resolvedCount: Int? = nil,
         readAt: String? = nil, unreadCount: Int = 0) {
        self.pageId = pageId
        self.headRevId = headRevId
        self.threads = threads
        self.openCount = openCount ?? threads.filter { !$0.resolved }.count
        self.resolvedCount = resolvedCount ?? threads.filter(\.resolved).count
        self.readAt = readAt
        self.unreadCount = unreadCount
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pageId = try c.decode(String.self, forKey: .pageId)
        headRevId = (try? c.decodeIfPresent(String.self, forKey: .headRevId)) ?? ""
        // A thread that does not decode (a newer server's) is left out, not the whole list.
        threads = ((try? c.decodeIfPresent([Lenient<CommentThread>].self, forKey: .threads)) ?? []).compactMap(\.value)
        openCount = (try? c.decodeIfPresent(Int.self, forKey: .openCount)) ?? threads.filter { !$0.resolved }.count
        resolvedCount = (try? c.decodeIfPresent(Int.self, forKey: .resolvedCount)) ?? threads.filter(\.resolved).count
        readAt = (try? c.decodeIfPresent(String.self, forKey: .readAt)) ?? nil
        unreadCount = (try? c.decodeIfPresent(Int.self, forKey: .unreadCount)) ?? 0
    }

    var open: [CommentThread] { threads.filter { !$0.resolved } }
    var resolved: [CommentThread] { threads.filter(\.resolved) }

    /// The newest comment's time (what opening the comments reads up to), nil without threads.
    var newest: String? {
        threads.map(\.lastAt).max { (parseIsoDate($0) ?? .distantPast) < (parseIsoDate($1) ?? .distantPast) }
    }
}

/// One element of a list that may not decode (left out instead of failing the list).
private struct Lenient<T: Decodable>: Decodable {
    let value: T?
    init(from decoder: Decoder) throws { value = try? T(from: decoder) }
}

/// A new thread's place (CommentAnchorIn): the lines of the body as shown (0-based, inclusive), the words as a reader
/// sees them, a little context, and the version the lines are of (nil: the head).
struct CommentAnchorIn: Equatable {
    var lineStart: Int
    var lineEnd: Int
    var quote: String
    var prefix: String = ""
    var suffix: String = ""
    var revId: String? = nil

    var json: JSONValue {
        var fields: [String: JSONValue] = [
            "line_start": .number(Double(lineStart)),
            "line_end": .number(Double(lineEnd)),
            "quote": .string(quote),
            "prefix": .string(prefix),
            "suffix": .string(suffix),
        ]
        if let revId, !revId.isEmpty { fields["rev_id"] = .string(revId) }
        return .object(fields)
    }
}

/// POST /wiki/pages/{id}/comments: a new thread (`threadId` nil; `anchor` nil for the whole page) or a reply. The
/// `clientId` is kept across retries: the server answers a retry with the comment it made the first time.
struct CommentCreate: Equatable {
    var threadId: String?
    var body: String
    var anchor: CommentAnchorIn?
    var clientId: String

    var json: JSONValue {
        var fields: [String: JSONValue] = ["body": .string(body), "client_id": .string(clientId)]
        if let threadId { fields["thread_id"] = .string(threadId) }
        if let anchor { fields["anchor"] = anchor.json }
        return .object(fields)
    }
}

/// wiki.commented (to me, while I can read the page): a comment mentions me (`reason` mention) or answers a thread I
/// wrote in (thread); the activity item page_comment and a push come with it.
struct WikiCommentNotice: Decodable, Equatable {
    let pageId: String
    var threadId: String
    var commentId: String
    var title: String
    var byUserId: String
    var reason: String

    init(pageId: String, threadId: String, commentId: String = "", title: String, byUserId: String, reason: String = "mention") {
        self.pageId = pageId
        self.threadId = threadId
        self.commentId = commentId
        self.title = title
        self.byUserId = byUserId
        self.reason = reason
    }

    private enum CodingKeys: String, CodingKey { case pageId, threadId, commentId, title, byUserId, reason }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pageId = try c.decode(String.self, forKey: .pageId)
        threadId = try c.decode(String.self, forKey: .threadId)
        commentId = (try? c.decodeIfPresent(String.self, forKey: .commentId)) ?? ""
        title = (try? c.decodeIfPresent(String.self, forKey: .title)) ?? ""
        byUserId = (try? c.decodeIfPresent(String.self, forKey: .byUserId)) ?? ""
        reason = (try? c.decodeIfPresent(String.self, forKey: .reason)) ?? "mention"
    }

    /// 「〇〇 が「題名」にコメントしました」 (the push's words without the comment, as the desktop's notice).
    func text(nameOf: (String) -> String?) -> String {
        let who = nameOf(byUserId) ?? tr("メンバー")
        let title = title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? tr("ページ") : title
        return tr("\(who) が「\(title)」にコメントしました")
    }
}
