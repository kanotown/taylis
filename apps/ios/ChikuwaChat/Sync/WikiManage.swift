import Foundation

/// M225 (docs/WIKI.md §34.3-7, §34.6 U7): what the phone does with a page besides reading and editing it — restoring a
/// version, the trash, moving, who has access (read only: changing it stays the computer's), 「ページの情報」 and finding
/// words in the page. The rules of those screens, without SwiftUI (the tests' subject).
enum WikiManage {
    // MARK: rights (§4.1, §33.4; the server decides, these only hide what it would refuse)

    /// ⋯ 「ゴミ箱に移す」: a page or a database with full access, a database row with edit (adding and changing rows,
    /// the server's `_rows_level`); never a locked page on its own (409 wiki_page_locked).
    static func canTrash(_ item: WikiPageItem?, level: WikiLevel?) -> Bool {
        guard let item, let level, !item.locked else { return false }
        return item.kind == "row" ? level >= .edit : level == .full
    }

    /// ⋯ 「移動先…」: full access, not locked; a row stays in its database and a page template at the top level.
    static func canMove(_ item: WikiPageItem?, level: WikiLevel?) -> Bool {
        guard let item, level == .full, !item.locked else { return false }
        return item.kind != "row" && !item.isTemplate
    }

    /// The history's rights on a page: 「このバージョンに戻す」 and 「名前を付ける」 with edit, 「本文を消去」 with full.
    static func historyRights(level: WikiLevel?) -> CanvasRights {
        CanvasRights(edit: (level ?? .view) >= .edit, erase: level == .full)
    }

    /// 「このバージョンに戻す」: edit, and not a locked page (§33.4: 409 wiki_page_locked; naming a version stays).
    static func canRestoreVersion(level: WikiLevel?, locked: Bool) -> Bool { (level ?? .view) >= .edit && !locked }

    /// ⋯ 「共有」 (read only): not on a database row, which has no sharing of its own (its database's, §4.2).
    static func offersSharing(_ item: WikiPageItem?) -> Bool { item.map { $0.kind != "row" } ?? false }

    /// 「完全に削除」 in the trash: administrators only (§4.3, audited).
    static func canPurge(isAdmin: Bool) -> Bool { isAdmin }

    // MARK: moving (§3.2, §4.5; the desktop's `moveTargets` / `endOf`, M157)

    /// A page the move may go under, with the titles above it here (root first, to tell pages of one name apart).
    struct MoveChoice: Identifiable, Equatable {
        let page: WikiPageItem
        let path: [String]
        var id: String { page.id }
    }

    /// The pages `pageId` may move under: pages (not databases) I can edit (the server asks edit on the new parent),
    /// outside its own subtree (409 wiki_move_cycle) and not where it is now; those whose title or the titles above it
    /// hold every word of `query` (NFKC, any case), the title's own matches first, then the shallow ones.
    static func moveChoices(_ tree: WikiTree, pageId: String, query: String, limit: Int = 50) -> [MoveChoice] {
        let own = Set([pageId] + tree.descendants(of: pageId))
        let current = tree.page(pageId)?.parentId
        let words = WikiText.fold(query.trimmingCharacters(in: .whitespacesAndNewlines)).split(whereSeparator: { $0.isWhitespace }).map(String.init)
        var found: [(choice: MoveChoice, rank: Int)] = []
        for page in tree.pages.values {
            guard page.kind == "page", !page.isTemplate, page.deletedAt == nil, !own.contains(page.id), page.id != current,
                  page.myLevel >= .edit else { continue }
            let path = tree.ancestors(of: page.id).map(\.displayTitle)
            let title = WikiText.fold(page.displayTitle)
            let all = ([title] + path.map(WikiText.fold)).joined(separator: " ")
            guard words.allSatisfy({ all.contains($0) }) else { continue }
            let rank = words.isEmpty ? 0 : words.allSatisfy({ title.contains($0) }) ? (title.hasPrefix(words[0]) ? 0 : 1) : 2
            found.append((MoveChoice(page: page, path: path), rank))
        }
        found.sort { a, b in
            if a.rank != b.rank { return a.rank < b.rank }
            if a.choice.path.count != b.choice.path.count { return a.choice.path.count < b.choice.path.count }
            let order = a.choice.page.displayTitle.localizedStandardCompare(b.choice.page.displayTitle)
            if order != .orderedSame { return order == .orderedAscending }
            return WikiTree.precedes(a.choice.page, b.choice.page)
        }
        return found.prefix(limit).map(\.choice)
    }

    /// 「最上位」 is offered to someone who may make top-level pages (not a guest, §4.4) for a page that is not there
    /// already, while nothing is typed.
    static func offersTopLevel(_ tree: WikiTree, pageId: String, isGuest: Bool, query: String) -> Bool {
        guard !isGuest, query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, let page = tree.page(pageId) else { return false }
        return !tree.isTopLevel(page)
    }

    /// Where the page goes under `parentId`: after the last of its children here; at the top level, first among the
    /// roots of its own heading (共有 / プライベート is who can read it, not a place: the desktop's `rootTarget`).
    static func endOf(_ tree: WikiTree, pageId: String, parentId: String?) -> WikiMoveTarget {
        guard let parentId else {
            let wanted = tree.page(pageId)?.isPrivate ?? false
            let first = tree.roots(private: wanted).first { $0.id != pageId }
            return WikiMoveTarget(parentId: nil, beforeId: first?.id)
        }
        let last = tree.children(of: parentId).filter { $0.id != pageId }.last
        return WikiMoveTarget(parentId: parentId, afterId: last?.id)
    }

    static func levelRank(_ level: String?) -> Int {
        switch level {
        case "full": 3
        case "edit": 2
        case "view": 1
        default: 0
        }
    }

    /// Who would see more and who less (each person / group / everyone once), in the server's order.
    static func effects(_ changes: [WikiAccessChange]) -> (gains: [WikiAccessChange], losses: [WikiAccessChange]) {
        (changes.filter { levelRank($0.after) > levelRank($0.before) }, changes.filter { levelRank($0.after) < levelRank($0.before) })
    }

    /// A move that changes who sees the page (or would leave nobody to manage it) is confirmed first (§34.6 U7); one
    /// that changes nothing goes at once.
    static func needsConfirmation(_ dry: WikiMoveOut) -> Bool { !dry.changes.isEmpty || dry.managerLost }

    // MARK: who has access (§4.1, §4.2; read only on the phone)

    /// 閲覧 / 編集 / フルアクセス / なし.
    static func levelName(_ level: String?) -> String {
        switch level {
        case "full": tr("フルアクセス")
        case "edit": tr("編集")
        case "view": tr("閲覧")
        default: tr("なし")
        }
    }

    /// Everyone first, then groups, then people; the stronger level first; then by name (the desktop's order).
    static func sortedEntries(_ entries: [WikiEffectiveGrant], name: (WikiPrincipal) -> String) -> [WikiEffectiveGrant] {
        func kind(_ entry: WikiEffectiveGrant) -> Int { entry.principalType == "workspace" ? 0 : entry.principalType == "group" ? 1 : 2 }
        return entries.sorted { a, b in
            if kind(a) != kind(b) { return kind(a) < kind(b) }
            if levelRank(a.level) != levelRank(b.level) { return levelRank(a.level) > levelRank(b.level) }
            return name(a.principal).localizedStandardCompare(name(b.principal)) == .orderedAscending
        }
    }

    /// Where an entry comes from: 「「題名」から」, 「上位のページから」 for an ancestor I cannot read, 「このページで共有」
    /// for this page's own (Android's words).
    static func sourceLine(_ entry: WikiEffectiveGrant) -> String {
        guard entry.inherited else { return tr("このページで共有") }
        if let title = entry.sourceTitle {
            let shown = title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? tr("無題") : title
            return tr("「\(shown)」から")
        }
        return tr("上位のページから")
    }

    /// The line over the list: whether the page takes its parent's sharing (shown when anything is inherited or the
    /// page stopped taking it).
    static func inheritLine(_ access: WikiAccessOut) -> String? {
        if !access.inheritAccess { return tr("親ページから受け継いでいません") }
        return access.effective.contains(where: \.inherited) ? tr("親ページの共有を受け継いでいます") : nil
    }
}

extension WikiTree {
    /// Every page below `id` here (children, their children …), parents before their children.
    func descendants(of id: String) -> [String] {
        var out: [String] = []
        var seen: Set<String> = [id]
        var queue = [id]
        while !queue.isEmpty {
            let next = queue.removeFirst()
            for child in children(of: next) where seen.insert(child.id).inserted {
                out.append(child.id)
                queue.append(child.id)
            }
        }
        return out
    }
}

// MARK: the text a reader sees (find in the page, 「ページの情報」's counts)

/// M225: the words of a page as the reader draws them, block by block — what 「ページ内を検索」 finds and what
/// 「ページの情報」 counts (§34.3-6: the text a reader sees, without the dialect's signs; a mention by its name).
enum WikiPageText {
    /// A run of text a reader sees: the top-level block it is drawn in (its line: what the reader scrolls to), and the
    /// toggles around it (opened before scrolling: a closed toggle does not draw what is inside).
    struct Piece: Equatable {
        let top: Int
        let toggles: [Int]
        let text: String
    }

    /// Every run of text of `body`, in order; a line break ends a run (a match never joins two lines).
    static func pieces(_ body: String, user: (String) -> String?, group: (String) -> String?) -> [Piece] {
        var out: [Piece] = []
        func text(_ tokens: [BodyToken]) -> String {
            tokens.map { token in
                switch token {
                case .mention(let id): "@" + (user(id) ?? "unknown")
                case .mentionGroup(let id): "@" + (group(id) ?? tr("グループ"))
                case .mentionAll(let target): "@" + target
                case .math: ""
                case .color(_, let inner): text(inner) // M230: its words (mentions by name), without the braces
                default: BodyTokenizer.inlineText(token)
                }
            }.joined()
        }
        func add(_ value: String, top: Int, toggles: [Int]) {
            for line in value.split(separator: "\n", omittingEmptySubsequences: true) where !line.trimmingCharacters(in: .whitespaces).isEmpty {
                out.append(Piece(top: top, toggles: toggles, text: String(line)))
            }
        }
        func walk(_ block: BodyBlock, line: Int, top: Int, toggles: [Int]) {
            switch block {
            case .heading(_, let tokens): add(text(tokens), top: top, toggles: toggles)
            case .paragraph(let lines): for tokens in lines { add(text(tokens), top: top, toggles: toggles) }
            case .quote(let blocks): for inner in blocks { walk(inner, line: line, top: top, toggles: toggles) }
            case .list(_, _, let items): for item in items { add(text(item.tokens), top: top, toggles: toggles) }
            case .codeBlock(let code, _): add(code, top: top, toggles: toggles)
            case .table(_, let header, let rows):
                for cell in header { add(text(cell), top: top, toggles: toggles) }
                for row in rows { for cell in row { add(text(cell), top: top, toggles: toggles) } }
            case .task(let items): for item in items { add(text(item.tokens), top: top, toggles: toggles) }
            case .image(let alt, _, _, _, _): add(alt, top: top, toggles: toggles)
            case .callout(_, _, let blocks): for inner in blocks { walk(inner.block, line: inner.line, top: top, toggles: toggles) }
            case .toggle(let title, _, let blocks):
                add(text(title), top: top, toggles: toggles)
                for inner in blocks { walk(inner.block, line: inner.line, top: top, toggles: toggles + [line]) }
            case .bookmark(let url, _, _): add(url, top: top, toggles: toggles)
            case .file(let name, _, _): add(name, top: top, toggles: toggles)
            case .math, .rule, .embed, .toc: break
            }
        }
        for entry in BodyTokenizer.parseLinedBlocks(body, canvas: true) {
            walk(entry.block, line: entry.line, top: entry.line, toggles: [])
        }
        return out
    }

    /// A match of 「ページ内を検索」: the block it is in and the toggles to open.
    struct Match: Equatable {
        let top: Int
        let toggles: [Int]
    }

    /// Every match of `query` (any case, as typed: spaces included; matches do not overlap), in order.
    static func matches(_ pieces: [Piece], query: String) -> [Match] {
        guard !query.trimmingCharacters(in: .whitespaces).isEmpty else { return [] }
        var out: [Match] = []
        for piece in pieces {
            var rest = piece.text[...]
            while let range = rest.range(of: query, options: [.caseInsensitive]) {
                out.append(Match(top: piece.top, toggles: piece.toggles))
                rest = rest[range.upperBound...]
            }
        }
        return out
    }

    /// The match after (`step` 1) or before (−1) `index`, round the end.
    static func step(_ index: Int, by step: Int, count: Int) -> Int {
        guard count > 0 else { return 0 }
        return ((index + step) % count + count) % count
    }

    /// 「3 / 12」, or 「0 件」.
    static func counter(index: Int, count: Int) -> String {
        count == 0 ? tr("0 件") : "\(index + 1) / \(count)"
    }

    /// The characters (what shows as one, without spaces and line breaks) and the words (the system's word breaks: a
    /// Japanese sentence by its dictionary, English by spaces) of the pieces.
    static func counts(_ pieces: [Piece]) -> (chars: Int, words: Int) {
        let text = pieces.map(\.text).joined(separator: "\n")
        let chars = text.reduce(0) { $0 + ($1.isWhitespace || $1.isNewline ? 0 : 1) }
        var words = 0
        text.enumerateSubstrings(in: text.startIndex..., options: [.byWords, .substringNotRequired]) { _, _, _, _ in words += 1 }
        return (chars, words)
    }

    // MARK: 「ページの記録」 (§34.10)

    /// Where a page was or went: 「最上位」, 「…」 (a page I cannot read now) or its title.
    static func placeName(_ crumb: WikiCrumb?) -> String {
        guard let crumb else { return tr("最上位") }
        guard crumb.readable else { return "…" }
        let title = (crumb.title ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return title.isEmpty ? tr("無題") : title
    }

    /// One entry of 「ページの記録」 as a sentence (the icons of an icon change are drawn beside it).
    static func activity(_ item: WikiActivityItem, name: (String?) -> String) -> String {
        let who = name(item.actorId)
        func titled(_ text: String?) -> String {
            let trimmed = (text ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? tr("無題") : trimmed
        }
        switch item.kind {
        case "created": return tr("\(who) がページを作成")
        case "edited": return item.count > 1 ? tr("\(who) が編集（\(item.count) 版）") : tr("\(who) が編集")
        case "imported": return tr("\(who) が取り込み")
        case "version_restored": return tr("\(who) が前の版に戻した")
        case "revision_erased": return tr("\(who) が版の本文を消去")
        case "renamed": return tr("\(who) が題名を「\(titled(item.titleBefore))」から「\(titled(item.titleAfter))」に変更")
        case "icon_changed": return tr("\(who) がアイコンを変更")
        case "moved": return tr("\(who) が「\(placeName(item.fromParent))」から「\(placeName(item.toParent))」へ移動")
        case "trashed":
            return item.count > 1 ? tr("\(who) がゴミ箱に移動（下のページを含めて \(item.count) ページ）") : tr("\(who) がゴミ箱に移動")
        case "restored": return tr("\(who) がゴミ箱から戻した")
        case "locked": return tr("\(who) がロック")
        case "unlocked": return tr("\(who) がロックを解除")
        case "access_changed": return tr("\(who) が共有の設定を変更")
        case "schema_changed": return tr("\(who) がプロパティを変更")
        case "view_changed": return tr("\(who) がビューを変更")
        default: return who
        }
    }
}
