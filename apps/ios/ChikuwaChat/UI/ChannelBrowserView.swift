import SwiftUI

/// M244 (docs/SECURITY.md §3.1, MOBILE_UI.md 「参加できるチャンネル」): channels open to guests. A guest browses them (no
/// 「作成」, no preview: a row they are not in opens nothing, 「参加」 joins); everyone else sees which channels are open;
/// administrators and managers switch it in the channel's info.
enum GuestJoinable {
    /// Whether I may open the channel to guests (or close it): administrators and managers (channels.manage), for a
    /// public channel that is not a times and not archived (the desktop's `canSetGuestJoinable`).
    static func canSwitch(_ channel: ChannelOut, can: (String) -> Bool) -> Bool {
        channel.type == "public" && !channel.isTimes && !channel.archived && can("channels.manage")
    }

    /// Whether a row of the browser opens its channel: one I am in, or a public one to read before joining (M27). Not
    /// for a guest, who reads a channel only once in (its people are not theirs to see before), nor an archived one.
    static func opensRow(_ channel: ChannelOut, mine: Bool, guest: Bool) -> Bool {
        mine || (channel.type == "public" && !channel.archived && !guest)
    }

    /// 「ゲストも参加可」 on a row: not for a guest (every row they can join is).
    static func showsBadge(_ channel: ChannelOut, guest: Bool) -> Bool { channel.isGuestJoinable && !guest }

    /// The line under the browser's rows.
    enum Empty: Equatable {
        /// 「チャンネルはありません」: the server listed none.
        case noChannels
        /// 「見つかりません」: the filter matches none.
        case notFound
        /// A guest with nothing to join (and no filter): where such channels come from.
        case nothingForGuests

        var text: String {
            switch self {
            case .noChannels: tr("チャンネルはありません")
            case .notFound: tr("見つかりません")
            case .nothingForGuests: tr("参加できるチャンネルはまだありません。管理者がゲストにも開いたチャンネルがここに出ます。")
            }
        }
    }

    /// nil: no line. `rows` are those the filter (`query`) left; `mine`: whether I am in a channel.
    static func empty(listed: [ChannelOut], rows: [ChannelOut], query: String, guest: Bool, mine: (ChannelOut) -> Bool) -> Empty? {
        if guest && query.trimmingCharacters(in: .whitespaces).isEmpty {
            return rows.allSatisfy(mine) ? .nothingForGuests : nil
        }
        guard rows.isEmpty else { return nil }
        return listed.isEmpty ? .noChannels : .notFound
    }
}

/// 「チャンネルを探す」 (M11h): every public channel plus my private ones, with member counts; join, leave or create. A guest
/// (M244): their channels and those open to guests; join or leave only.
struct ChannelBrowserView: View {
    @Bindable var controller: AppController
    let onOpen: (String) -> Void
    /// Rows to show before the first load (previews and snapshot tests).
    var initial: [ChannelOut]? = nil
    @Environment(\.dismiss) private var dismiss
    @State private var listed: [ChannelOut]?
    @State private var query = ""
    @State private var busy: String?
    @State private var showCreate = false

    private var guest: Bool { controller.isGuest }

    private var rows: [ChannelOut] {
        let needle = query.trimmingCharacters(in: .whitespaces).lowercased()
        return (listed ?? []).filter { channel in
            needle.isEmpty || (channel.name ?? "").lowercased().contains(needle)
                || (channel.topic ?? "").lowercased().contains(needle) || (channel.purpose ?? "").lowercased().contains(needle)
        }.sorted { a, b in
            if a.archived != b.archived { return !a.archived }
            if (a.memberCount ?? 0) != (b.memberCount ?? 0) { return (a.memberCount ?? 0) > (b.memberCount ?? 0) }
            return (a.name ?? "") < (b.name ?? "")
        }
    }

    var body: some View {
        NavigationStack {
            List {
                if guest {
                    Text("ゲストが参加できるチャンネルです。参加すると、メッセージとメンバーが見えるようになります。")
                        .font(.footnote).foregroundStyle(.secondary)
                        .listRowSeparator(.hidden)
                }
                if let listed {
                    ForEach(rows) { channel in row(channel) }
                    if let empty = GuestJoinable.empty(listed: listed, rows: rows, query: query, guest: guest, mine: isMember) {
                        Text(empty.text).foregroundStyle(.secondary)
                    }
                } else {
                    ProgressView()
                }
            }
            .listStyle(.plain)
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always), prompt: "名前やトピックで絞り込む")
            .navigationTitle("チャンネルを探す")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("閉じる") { dismiss() } }
                if !guest {
                    ToolbarItem(placement: .confirmationAction) { Button("作成", systemImage: "plus") { showCreate = true } }
                }
            }
            .task { if listed == nil { listed = initial }; await load() }
            .refreshable { await load() }
            .sheet(isPresented: $showCreate) {
                NewChannelView(controller: controller) { id in onOpen(id); dismiss() }
            }
        }
    }

    private func isMember(_ channel: ChannelOut) -> Bool {
        controller.store.channel(channel.id)?.isMember ?? (channel.membership != nil)
    }

    private func row(_ channel: ChannelOut) -> some View {
        let mine = isMember(channel)
        return HStack(spacing: 12) {
            Image(systemName: channel.type == "private" ? "lock" : "number").foregroundStyle(.secondary).frame(width: 24)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(channel.name ?? "").fontWeight(.medium)
                    if channel.archived {
                        Text("アーカイブ済み").font(.caption2).foregroundStyle(.secondary)
                    } else if mine {
                        Text("参加中").font(.caption2).foregroundStyle(Color.accentColor)
                    }
                    if GuestJoinable.showsBadge(channel, guest: guest) {
                        Text("ゲストも参加可").font(.caption2).foregroundStyle(.secondary)
                    }
                }
                HStack(spacing: 4) {
                    Image(systemName: "person.2").font(.caption2)
                    Text("\(channel.memberCount ?? 0) 人")
                    if let text = channel.purpose ?? channel.topic, !text.isEmpty { Text("· \(text)").lineLimit(1) }
                }
                .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            if !channel.archived {
                if mine {
                    Button("退出") { Task { await leave(channel) } }
                        .buttonStyle(.bordered).controlSize(.small).disabled(busy == channel.id)
                } else {
                    Button("参加") { Task { await join(channel) } }
                        .buttonStyle(.borderedProminent).prominentTint().controlSize(.small).disabled(busy == channel.id)
                }
            }
        }
        .contentShape(Rectangle())
        .onTapGesture {
            // M27: a public channel I have not joined opens read-only first (its preview, Slack); M244: not for a guest.
            guard GuestJoinable.opensRow(channel, mine: mine, guest: guest) else { return }
            if !mine, controller.store.channel(channel.id) == nil { controller.store.upsertChannel(channel, isMember: false) }
            onOpen(channel.id)
            dismiss()
        }
        .opacity(channel.archived ? 0.6 : 1)
    }

    private func load() async {
        guard let api = controller.api else { return }
        do {
            listed = try await api.channels(includePublic: true).filter { $0.type == "public" || $0.type == "private" }
        } catch { controller.error = controller.describe(error) }
    }

    private func join(_ channel: ChannelOut) async {
        guard let api = controller.api else { return }
        busy = channel.id
        defer { busy = nil }
        do {
            let joined = try await api.joinChannel(id: channel.id)
            controller.store.upsertChannel(joined, isMember: true)
            onOpen(channel.id)
            dismiss()
        } catch { controller.error = controller.describe(error) }
    }

    private func leave(_ channel: ChannelOut) async {
        busy = channel.id
        if await controller.leaveChannel(channel.id) { await load() }
        busy = nil
    }
}
