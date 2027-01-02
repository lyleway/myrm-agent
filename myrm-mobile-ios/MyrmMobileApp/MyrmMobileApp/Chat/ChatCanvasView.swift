// [INPUT] `AppModel` conversation state, streaming updates, approval state and drawer callback.
// [OUTPUT] Minimal top bar, editorial markdown chat stream, inline approval sheet and composer bar.
// [POS] Primary iOS conversation canvas replacing the old Chat tab and `<pre>` preview fallback.

import MyrmMobileKit
import SwiftUI

struct ChatCanvasView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.myrmPalette) private var palette
    let showsMenuButton: Bool
    let onOpenDrawer: () -> Void

    @State private var showTakeover = false
    @State private var previewHTML: String?

    private var activeTitle: String {
        guard let chatID = model.activeChatID else { return model.localized("chat.new_title") }
        if let recent = model.hubSessions?.recentSessions.first(where: { $0.chatId == chatID }),
           let title = recent.title, !title.isEmpty {
            return title
        }
        if let active = model.hubSessions?.activeSessions.first(where: { $0.chatId == chatID }),
           let agentName = active.agentName, !agentName.isEmpty {
            return agentName
        }
        return model.localized("chat.new_title")
    }

    // Reserved slot for WORKBENCH R4 persisted executor badge.
    private var executorBadge: String {
        let id = model.activeChatAgentID ?? model.spawnAgentID
        return model.spawnOptions?.agents.first(where: { $0.id == id })?.name ?? ""
    }

    var body: some View {
        VStack(spacing: 0) {
            topBar
            Rectangle().fill(palette.border).frame(height: 0.75)

            if model.chatLines.isEmpty && model.activeChatID == nil {
                EmptyChatCanvasView()
            } else {
                messageScroll
            }

            VStack(spacing: 6) {
                InlineApprovalSheet()
                if let banner = model.errorMessage ?? model.infoMessage {
                    HStack {
                        Text(banner)
                            .font(.system(size: 12))
                            .foregroundStyle(model.errorMessage != nil ? palette.destructiveText : palette.primary)
                        Spacer()
                        Button(model.localized("common.close")) {
                            model.clearMessages()
                        }
                        .font(.system(size: 12))
                        .foregroundStyle(palette.mutedForeground)
                    }
                    .padding(.horizontal, 18)
                }
                ComposerBarView(
                    text: $model.composerText,
                    isStreaming: model.isStreaming || model.turnState?.running == true,
                    isBusy: model.isSpawning,
                    language: model.language,
                    onSend: {
                        Task { await model.submitComposer() }
                    },
                    onStop: {
                        Task { await model.cancelTurn() }
                    }
                )
            }
        }
        .background(palette.background.ignoresSafeArea())
        .sheet(isPresented: $showTakeover) {
            if let chatID = model.activeChatID {
                TakeoverSnapshotSheet(chatID: chatID)
            }
        }
        .sheet(isPresented: Binding(
            get: { previewHTML != nil },
            set: { if !$0 { previewHTML = nil } }
        )) {
            NavigationStack {
                ReadOnlyWebPreview(html: previewHTML ?? "")
                    .navigationTitle(model.localized("chat.preview_title"))
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .cancellationAction) {
                            Button(model.localized("common.done")) { previewHTML = nil }
                        }
                    }
            }
        }
    }

    private var topBar: some View {
        HStack(spacing: 8) {
            if showsMenuButton {
                Button(action: onOpenDrawer) {
                    Image(systemName: "line.3.horizontal")
                        .font(.system(size: 19, weight: .regular))
                        .foregroundStyle(palette.foreground)
                        .frame(width: 38, height: 38)
                }
            }
            VStack(alignment: .leading, spacing: 1) {
                Text(activeTitle)
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(palette.foreground)
                    .lineLimit(1)
                if !executorBadge.isEmpty {
                    Text(executorBadge)
                        .font(.system(size: 11))
                        .foregroundStyle(palette.primary)
                        .lineLimit(1)
                }
            }
            Spacer()
            if model.activeChatID != nil {
                Button {
                    showTakeover = true
                } label: {
                    Image(systemName: "eye")
                        .font(.system(size: 17))
                        .foregroundStyle(palette.mutedForeground)
                        .frame(width: 36, height: 36)
                }
                .accessibilityLabel(model.localized("chat.takeover_title"))
            }
            Button {
                model.startNewChat()
            } label: {
                Image(systemName: "plus")
                    .font(.system(size: 18, weight: .regular))
                    .foregroundStyle(palette.foreground)
                    .frame(width: 36, height: 36)
            }
            .accessibilityLabel(model.localized("drawer.new_chat"))
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
    }

    private var messageScroll: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 16) {
                    if model.historyHasMore, model.activeChatID != nil {
                        HStack {
                            Spacer()
                            Button {
                                Task { await model.loadOlderMessages() }
                            } label: {
                                Text(model.localized(model.isLoadingOlderMessages ? "common.loading" : "chat.load_older"))
                                    .font(.system(size: 13))
                                    .foregroundStyle(palette.primary)
                            }
                            .disabled(model.isLoadingOlderMessages)
                            Spacer()
                        }
                    }

                    ToolProgressPillView(progress: model.turnProgress, language: model.language)

                    ForEach(model.chatLines) { line in
                        ChatMessageRowView(line: line, language: model.language) { source in
                            previewHTML = HTMLPreviewDocument.make(
                                title: model.localized("chat.preview_title"),
                                bodyHTML: source
                            )
                        }
                        .id(line.id)
                    }

                    if model.isStreaming && !model.chatLines.contains(where: { $0.streaming }) {
                        Text(model.localized("chat.streaming"))
                            .font(.system(size: 13))
                            .foregroundStyle(palette.mutedForeground)
                    }
                    Color.clear.frame(height: 1).id("bottom-anchor")
                }
                .padding(.horizontal, 18)
                .padding(.vertical, 16)
            }
            .scrollDismissesKeyboard(.interactively)
            .onChange(of: ChatPresentationHelpers.scrollTriggerKey(
                lastID: model.chatLines.last?.id.uuidString,
                lastLength: model.chatLines.last?.text.count ?? 0
            )) { _, newKey in
                guard !newKey.isEmpty else { return }
                withAnimation(.easeOut(duration: 0.16)) {
                    proxy.scrollTo("bottom-anchor", anchor: .bottom)
                }
            }
        }
    }
}
