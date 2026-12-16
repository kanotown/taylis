import SwiftUI

/// M241 (docs/AI.md §15.14, the phone column): the channel details' 「AI の定期のしごと」 — every AI task posting here (an
/// administrator's and members'), shown only while there is one. Each row: name, schedule and next time, who made it,
/// the last result, the database its papers also go to and how the last run's went there (M248), 停止中 /
/// 実行しています…; for those who manage it (`can_manage`) a tap offers 今すぐ試す, 止める / 再開 and 削除 (asked first).
/// Adding and editing (the database too) stay on the desktop and the web (the owner's decision); the footer says so
/// while members may make tasks (/ai/status member_tasks).
struct AiTasksSection: View {
    @Bindable var controller: AppController
    let model: ChannelAiTasks
    let memberTasks: Bool
    /// The administrator's switch is off (AI works) and I am not an administrator: only 止める and 削除.
    var membersOff = false
    @State private var deleting: AiTaskOut?
    @State private var preview: AiTaskPreview?

    var body: some View {
        if !model.tasks.isEmpty {
            Section {
                ForEach(model.tasks) { task in
                    let actions = AiTaskRules.actions(task, membersOff: membersOff)
                    let lines = AiTaskRules.lines(task) { controller.store.users[$0]?.displayName }
                    if actions.isEmpty {
                        AiTaskRow(task: task, lines: lines)
                    } else {
                        Menu { menu(task, actions) } label: { AiTaskRow(task: task, lines: lines, busy: model.busy == task.id) }
                            .buttonStyle(.plain)
                            .accessibilityHint("操作を表示")
                    }
                }
                if let result = model.result {
                    Text(result.text).font(.footnote).foregroundStyle(result.ok ? Color.secondary : Color.red)
                }
            } header: {
                Text("AI の定期のしごと")
            } footer: {
                if memberTasks { Text("追加・編集はパソコンか Web のチャンネルの設定から") }
            }
            .alert("「\(deleting?.name ?? "")」を削除しますか？", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
                   presenting: deleting) { task in
                Button("キャンセル", role: .cancel) {}
                Button("削除", role: .destructive) { Task { await model.delete(task) } }
            } message: { _ in
                Text("これまでの投稿は残ります。投稿した論文の記録も消えるので、同じしごとを作り直すと同じ論文をもう一度紹介することがあります。")
            }
            .sheet(item: $preview, onDismiss: { Task { await model.load() } }) { preview in
                AiTaskPreviewSheet(controller: controller, preview: preview, api: model.api)
            }
        }
    }

    @ViewBuilder
    private func menu(_ task: AiTaskOut, _ actions: [AiTaskRules.Action]) -> some View {
        ForEach(actions, id: \.self) { action in
            switch action {
            case .preview:
                Button("今すぐ試す", systemImage: "wand.and.stars") { Task { preview = await model.startPreview(task) } }
            case .pause:
                Button("止める", systemImage: "pause.circle") { Task { await model.setEnabled(task, false) } }
            case .resume:
                Button("再開", systemImage: "play.circle") { Task { await model.setEnabled(task, true) } }
            case .delete:
                Button("削除", systemImage: "trash", role: .destructive) { deleting = task }
            }
        }
    }
}

/// One task in the list.
struct AiTaskRow: View {
    let task: AiTaskOut
    let lines: AiTaskRules.Lines
    var busy = false

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "sparkles")
                .foregroundStyle(task.enabled ? Color.accentColor : Color.secondary)
                .frame(width: 24)
                .padding(.top, 1)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(task.name).font(.body.weight(.semibold)).foregroundStyle(Color.primary).lineLimit(1)
                    if !task.enabled {
                        Text("停止中").font(.caption2.bold()).foregroundStyle(.secondary)
                            .padding(.horizontal, 5).padding(.vertical, 1)
                            .background(Color.secondary.opacity(0.15), in: RoundedRectangle(cornerRadius: 4))
                    }
                    Spacer(minLength: 0)
                    if busy { ProgressView().controlSize(.small) }
                }
                Text(lines.schedule).font(.footnote).foregroundStyle(.secondary)
                Text(lines.maker).font(.footnote).foregroundStyle(.secondary).lineLimit(1)
                if let last = lines.last {
                    Text(last).font(.footnote).foregroundStyle(lines.lastFailed ? Color.red : Color.secondary).lineLimit(3)
                }
                if let database = lines.database {
                    HStack(alignment: .firstTextBaseline, spacing: 4) {
                        Image(systemName: "tablecells").imageScale(.small).accessibilityHidden(true)
                        Text(database).lineLimit(3)
                    }
                    .font(.footnote)
                    .foregroundStyle(lines.databaseFailed ? Color.red : Color.secondary)
                }
                if task.openRunId != nil {
                    Text("実行しています…").font(.footnote).foregroundStyle(Color.accentColor)
                }
            }
        }
        .padding(.vertical, 2)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }
}

/// 今すぐ試す: progress while the run is pending / running, then the would-be post drawn as a message body is (nothing is
/// posted), the candidate and picked counts and what the try cost; or why it failed.
struct AiTaskPreviewSheet: View {
    @Bindable var controller: AppController
    let preview: AiTaskPreview
    let api: AiTaskApi?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text(preview.task.name).font(.subheadline).foregroundStyle(.secondary)
                    content
                    Text("試しです。チャンネルには投稿されません。").font(.caption).foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(16)
            }
            .navigationTitle("今すぐ試す")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("閉じる") { dismiss() } }
            }
        }
        .presentationDragIndicator(.visible)
        .task {
            guard let api else { return }
            await preview.follow(api: api)
        }
    }

    @ViewBuilder
    private var content: some View {
        switch preview.phase {
        case .working:
            HStack(spacing: 10) {
                ProgressView()
                Text("試しています…（論文を集めて、AI が選んでいます。1〜2 分かかることがあります）").foregroundStyle(.secondary)
            }
            .padding(.vertical, 24)
            .frame(maxWidth: .infinity)
        case .ready(let run):
            if let body = run.body, !body.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                Text("投稿される内容").font(.headline)
                MessageBodyView(text: body, users: controller.store.users, groups: controller.store.groups, internalBase: controller.api?.baseUrl)
                    .textSelection(.enabled)
            } else {
                Text("紹介する新しい論文は見つかりませんでした（この設定では何も投稿しません）").foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(AiTaskRules.countsText(run))
                Text(AiTaskRules.costText(run))
            }
            .font(.footnote).foregroundStyle(.secondary)
        case .failed(let message):
            Label(message, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
        }
    }
}
