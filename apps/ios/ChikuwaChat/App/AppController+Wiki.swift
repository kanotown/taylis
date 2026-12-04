import Foundation
import UIKit

/// M122: a wiki page opened from outside the wiki's screens (a link in a message or a canvas, a notice).
struct PageLinkTarget: Identifiable, Equatable {
    let id: String
}

/// M122 (docs/WIKI.md §9.2 / §9.3): the wiki calls the screens make besides the hub's; failures show as the usual error.
extension AppController {
    var wiki: WikiHub? { engine?.wiki }

    /// wiki.mentioned / wiki.shared while the app is open: the push's words, unless I do not want to be disturbed now
    /// or the page is on screen already. Tapping the notice opens the page.
    func sayWikiNotice(_ notice: WikiNotice, shared: Bool) {
        guard !DND.isActive(currentMe?.asPublic), !(wiki?.isShown(notice.pageId) ?? false) else { return }
        let text = "📄 " + notice.text(shared: shared) { [store] id in store.users[id]?.displayName }
        noticePage = (text, notice.pageId, nil)
        self.notice = text
    }

    /// M227: wiki.commented while the app is open (a comment mentions me or answers a thread I wrote in): the push's
    /// words, unless I do not want to be disturbed now or the page is on screen (its comments are read again there).
    /// Tapping the notice opens the page at the thread.
    func sayWikiComment(_ notice: WikiCommentNotice) {
        guard !DND.isActive(currentMe?.asPublic), !(wiki?.isShown(notice.pageId) ?? false) else { return }
        let text = "💬 " + notice.text { [store] id in store.users[id]?.displayName }
        noticePage = (text, notice.pageId, notice.threadId)
        self.notice = text
    }

    /// The tapped notice's page (and a comment's thread).
    func openNoticePage(_ notice: String) {
        guard let entry = noticePage, entry.notice == notice else { return }
        noticePage = nil
        self.notice = nil
        if let threadId = entry.threadId { wiki?.comments.requestThread(pageId: entry.pageId, threadId: threadId) }
        pageLink = PageLinkTarget(id: entry.pageId)
    }

    /// M228 (docs/WIKI.md §34.3-9): ⋯ 「フォロー」 / 「フォローをやめる」 — a short notice after it, a refusal as the usual
    /// error (404 page_not_found from a server before M228).
    func setPageFollow(_ pageId: String, _ on: Bool) async {
        guard let wiki else { return }
        do {
            let following = try await wiki.setFollowing(pageId, on)
            notice = following ? tr("このページをフォローしました") : tr("フォローをやめました")
        } catch {
            self.error = describe(error)
        }
    }

    /// The page's permalink on the clipboard (`<server>/p/<id>`: the same card in messages and canvases).
    func copyPageLink(_ pageId: String) {
        guard let api else { return }
        copyToClipboard(PageLink.url(base: api.baseUrl, pageId: pageId), notice: tr("リンクをコピーしました"))
    }

    // M225 (docs/WIKI.md §34.3-7): a page's history on the phone, as a canvas's (CanvasHistory.swift); a refusal shows
    // as the usual error (409 wiki_page_locked on a locked page).

    func restorePageRevision(_ pageId: String, revisionId: String) async -> WikiPageOut? {
        guard let wiki else { return nil }
        do {
            return try await wiki.restoreRevision(pageId, revisionId: revisionId)
        } catch {
            self.error = describe(error)
            return nil
        }
    }

    func labelPageRevision(_ pageId: String, revisionId: String, label: String?) async -> CanvasRevisionMeta? {
        guard let wiki else { return nil }
        do {
            return try await wiki.labelRevision(pageId, revisionId: revisionId, label: label)
        } catch {
            self.error = describe(error)
            return nil
        }
    }

    func erasePageRevision(_ pageId: String, revisionId: String) async -> CanvasRevisionMeta? {
        guard let wiki else { return nil }
        do {
            return try await wiki.eraseRevision(pageId, revisionId: revisionId)
        } catch {
            self.error = describe(error)
            return nil
        }
    }

    /// A page's file (`[name](attachment:<id>)`): read and kept in the temporary folder to preview or share.
    func downloadPageFile(_ attachmentId: String) async -> URL? {
        guard let api else { return nil }
        do {
            let attachment = try await api.attachment(id: attachmentId)
            return await downloadAttachment(attachment)
        } catch {
            self.error = describe(error)
            return nil
        }
    }
}
