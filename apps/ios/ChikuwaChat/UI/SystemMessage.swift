import SwiftUI

/// M88 / M89 (docs/MEMBERSHIP.md §1, §5): the line a system message (type "system": the join / leave lines, M245's merge
/// lines) shows.
/// Written from its `system_event` with the names in the directory today (a renamed person reads with the new name);
/// the body (names as they were, written by the server) stands in when the event is missing, of a kind this version
/// does not know, or names someone the directory does not have. The web's `systemMessageText`.
enum SystemMessage {
    /// 「A、B」 as the server writes the list (the Japanese comma, no 「と」).
    static func joinNames(_ names: [String]) -> String { names.joined(separator: tr("、")) }

    /// `channelOf` (M245, MEMBERSHIP.md §7): a channel's name for the merge lines; a channel it does not know (or one
    /// without a name) leaves the body.
    static func text(body: String, event: SystemEvent?, nameOf: (String) -> String?,
                     channelOf: (String) -> String? = { _ in nil }) -> String {
        guard let event, let actor = nameOf(event.actorId) else { return body }
        let others = event.userIds.map(nameOf)
        if others.contains(where: { $0 == nil }) { return body }
        let list = joinNames(others.compactMap { $0 })
        switch event.kind {
        case "member_joined": return tr("\(actor) が参加しました")
        case "member_left": return tr("\(actor) が退出しました")
        case "members_added": return tr("\(actor) が \(list) を追加しました")
        case "member_removed": return tr("\(actor) が \(list) を外しました")
        case "channels_merged":
            guard let channels = channelList(event.channelIds, channelOf: channelOf) else { return body }
            let line = tr("\(actor) が \(channels) を統合しました")
            return others.isEmpty ? line : line + tr("（\(list) が加わりました）")
        case "channel_merged_into":
            guard let channel = channelList(event.channelIds, channelOf: channelOf) else { return body }
            return tr("\(actor) がこのチャンネルを \(channel) に統合しました")
        default: return body
        }
    }

    /// 「#a、#b」, or nil when there is none or one of them is unknown.
    private static func channelList(_ ids: [String]?, channelOf: (String) -> String?) -> String? {
        guard let ids, !ids.isEmpty else { return nil }
        var names: [String] = []
        for id in ids {
            guard let name = channelOf(id), !name.isEmpty else { return nil }
            names.append("#" + name)
        }
        return joinNames(names)
    }

    static func text(_ message: MessageState, users: [String: UserPublic], channelOf: (String) -> String? = { _ in nil }) -> String {
        text(body: message.body, event: message.systemEvent, nameOf: { users[$0]?.displayName }, channelOf: channelOf)
    }
}

/// M89 (MEMBERSHIP.md §5 3.): a system line in a timeline: one centred, small, muted line with its time. No avatar, no
/// name header, no reactions or thread line, and a tap or a long press opens nothing (no action sheet, so no
/// 「ここから未読にする」 either). The conversation lays it out as any other row (D23: one row of the upside-down list).
struct SystemMessageRow: View {
    let message: MessageState
    let store: Store
    var margin: CGFloat = 0
    var focused = false

    var body: some View {
        let text = SystemMessage.text(message, users: store.users) { store.channel($0)?.channel.name }
        (Text(text) + Text("  " + Timeline.timeLabel(message.createdAt)).foregroundStyle(.tertiary))
            .font(.caption)
            .foregroundStyle(.secondary)
            .multilineTextAlignment(.center)
            .frame(maxWidth: .infinity, alignment: .center)
            .padding(.vertical, 5)
            .padding(.horizontal, margin)
            .background(focused ? Color.yellow.opacity(0.18) : Color.clear)
            .contentShape(Rectangle())
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("\(text)、\(Timeline.fullLabel(message.createdAt))")
    }
}
