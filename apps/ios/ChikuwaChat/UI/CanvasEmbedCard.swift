import SafariServices
import SwiftUI
import UIKit

/// M223 (docs/WIKI.md §34.3-5, apps/shared/embed-providers.json): a bookmark of an allowed provider (YouTube, Vimeo,
/// Google マップ / ドキュメント / スライド / スプレッドシート, Figma) — the provider's kind of picture (drawn by the app)
/// and name, the page's title as the server's link preview has it (GET /link-previews: the server's request, as for any
/// bookmark card), the host, and 「▶ 開く」, which opens the URL as written in the in-app browser. The phones never put
/// the provider in a web view of their own, and nothing of the provider is loaded before the tap (not its picture).
struct CanvasEmbedCard: View {
    let url: String
    let provider: EmbedProviderData
    @Bindable var controller: AppController

    /// The title the server's preview found; nil while it is not known (or the page gives none).
    private var title: String? {
        guard case .card(let preview) = controller.linkPreviewSlot(url),
              let title = preview.title?.trimmingCharacters(in: .whitespacesAndNewlines), !title.isEmpty else { return nil }
        return title
    }

    var body: some View {
        let name = EmbedProviders.name(provider)
        let title = self.title
        let host = LinkPreviewCard.host(url)
        Button(action: open) {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: EmbedProviders.symbol(provider.icon))
                    .font(.title2)
                    .foregroundStyle(.secondary)
                    .frame(width: 48, height: 48)
                    .background(Color.secondary.opacity(0.12), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                VStack(alignment: .leading, spacing: 3) {
                    Text(verbatim: name + " · " + host).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    // The title, else the URL (the card keeps its height when the title comes).
                    Text(verbatim: title ?? url)
                        .font(title == nil ? .footnote : .subheadline.weight(.semibold))
                        .foregroundStyle(title == nil ? .secondary : .primary)
                        .lineLimit(2, reservesSpace: true)
                        .truncationMode(title == nil ? .middle : .tail)
                        .multilineTextAlignment(.leading)
                    Label("開く", systemImage: "play.fill")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(Color.accentColor)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 4)
                        .background(Color.accentColor.opacity(0.12), in: Capsule())
                        .padding(.top, 3)
                }
                Spacer(minLength: 0)
            }
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(Color(.separator), lineWidth: 1))
            .contentShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        }
        .buttonStyle(.plain)
        .disabled(LinkPreviewCard.destination(url) == nil)
        .frame(maxWidth: MessageLinkCard.maxWidth, alignment: .leading)
        .accessibilityHint(Text("アプリ内のブラウザで開きます"))
        .accessibilityAddTraits(.isLink)
        .task(id: url) { await controller.loadLinkPreview(url) }
    }

    private func open() {
        guard let destination = LinkPreviewCard.destination(url) else { return }
        InAppBrowser.open(destination)
    }
}

/// M223: an outside page in the app (SFSafariViewController), over whatever is on screen — the embed card's 「▶ 開く」
/// and the bundled editor's links. http(s) with a host only (ExternalLink); the page's own buttons close it.
@MainActor
enum InAppBrowser {
    @discardableResult
    static func open(_ url: URL) -> Bool {
        guard ExternalLink.isAllowed(url), let top = topViewController() else { return false }
        let safari = SFSafariViewController(url: url)
        safari.dismissButtonStyle = .close
        top.present(safari, animated: true)
        return true
    }

    /// The front window's top-most presented controller (a sheet's, when one is up).
    private static func topViewController() -> UIViewController? {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = scenes.first { $0.activationState == .foregroundActive } ?? scenes.first
        guard let window = scene?.keyWindow ?? scene?.windows.first, var top = window.rootViewController else { return nil }
        var seen: Set<ObjectIdentifier> = []
        while let presented = top.presentedViewController, !presented.isBeingDismissed, seen.insert(ObjectIdentifier(presented)).inserted {
            top = presented
        }
        return top
    }
}
