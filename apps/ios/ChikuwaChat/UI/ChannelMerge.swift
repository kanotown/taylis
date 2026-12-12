import SwiftUI

/// M245 (docs/MEMBERSHIP.md §7): a channel merged into another. The merge itself is done on the desktop / web
/// (administrators); a phone shows where a merged channel went, in place of its input, and the way there.
enum ChannelMerge {
    /// What a merged channel shows in place of its input: where it went (by its name today) and, when I may open it,
    /// the button there. The desktop's `MergedNotice`.
    struct Notice: Equatable {
        let text: String
        /// The channel to open with 「#A を開く」; nil = no button.
        let openId: String?
        let openLabel: String?
    }

    /// nil when the channel is not a merged one (not archived, or archived without `merged_into_id`): the archived
    /// notice as before. The channel merged into (`target`, as the store holds it): unknown (or without a name) only
    /// says that it went into another one; known, its name, and 「#A を開く」 when it is not archived and I may open it
    /// (a member, or a public channel and I am not a guest).
    static func notice(_ channel: ChannelOut, target: ChannelState?, isGuest: Bool) -> Notice? {
        guard channel.archived, let targetId = channel.mergedIntoId else { return nil }
        guard let target, target.id == targetId, let name = target.channel.name, !name.isEmpty else {
            return Notice(text: tr("このチャンネルは別のチャンネルに統合されました（過去のメッセージは読めます）"), openId: nil, openLabel: nil)
        }
        let reachable = !target.channel.archived && (target.isMember || (target.channel.type == "public" && !isGuest))
        return Notice(text: tr("このチャンネルは #\(name) に統合されました（過去のメッセージは読めます）"),
                      openId: reachable ? target.id : nil, openLabel: reachable ? tr("#\(name) を開く") : nil)
    }

    /// `notice` with the target looked up in the store.
    @MainActor static func notice(_ channel: ChannelOut, store: Store, isGuest: Bool) -> Notice? {
        notice(channel, target: channel.mergedIntoId.flatMap { store.channel($0) }, isGuest: isGuest)
    }
}

/// M245: the notice in place of a merged channel's input (the conversation, the preview's join bar); the caller pads it.
struct MergedChannelNotice: View {
    let notice: ChannelMerge.Notice

    var body: some View {
        VStack(spacing: 8) {
            Label(notice.text, systemImage: "arrow.triangle.merge")
                .font(.footnote)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
            if let id = notice.openId, let label = notice.openLabel {
                Button(label) {
                    NotificationCenter.default.post(name: .chikuwaOpenChannel, object: nil, userInfo: ["id": id])
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
            }
        }
        .frame(maxWidth: .infinity)
    }
}
