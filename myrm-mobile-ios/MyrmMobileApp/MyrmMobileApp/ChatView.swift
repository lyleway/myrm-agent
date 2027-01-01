// [INPUT] `AppModel` active chat id, decrypted stream lines, turn state and composer text.
// [OUTPUT] `ChatView` showing the live SSE transcript with send and stop controls.
// [POS] Chat surface; messages travel through sealed writes and are never replayed automatically.

import SwiftUI
import MyrmMobileKit

struct ChatView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        NavigationStack {
            Group {
                if let chatID = model.activeChatID {
                    chatContent(chatID: chatID)
                } else {
                    HostRequiredView(
                        title: "No active chat",
                        message: "Start a new session or open one from the Hub to stream its conversation."
                    )
                }
            }
            .navigationTitle("Chat")
            .toolbar {
                if model.activeChatID != nil {
                    ToolbarItem(placement: .primaryAction) {
                        Button("Approvals") {
                            model.selectedTab = .approvals
                        }
                    }
                }
            }
        }
    }

    private func chatContent(chatID: String) -> some View {
        VStack(spacing: 0) {
            chatHeader(chatID: chatID)
            Divider()
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        if model.chatLines.isEmpty {
                            Text("Waiting for events…")
                                .foregroundStyle(.secondary)
                                .frame(maxWidth: .infinity, alignment: .center)
                                .padding(.top, 24)
                        }
                        ForEach(model.chatLines) { line in
                            ChatBubble(line: line)
                        }
                        Color.clear
                            .frame(height: 1)
                            .id("bottom")
                    }
                    .padding()
                }
                .onChange(of: model.chatLines.count) { _, _ in
                    withAnimation {
                        proxy.scrollTo("bottom", anchor: .bottom)
                    }
                }
            }
            Divider()
            composer
        }
    }

    private func chatHeader(chatID: String) -> some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(chatID)
                    .font(.subheadline.weight(.semibold))
                    .lineLimit(1)
                if let turn = model.turnState {
                    Text(turn.awaitingApproval ? "Awaiting approval" : (turn.running ? "Running" : "Idle"))
                        .font(.caption)
                        .foregroundStyle(turn.awaitingApproval ? Color.orange : Color.secondary)
                }
            }
            Spacer()
            if model.isStreaming {
                ProgressView()
                    .controlSize(.small)
            }
            Button("Refresh") {
                Task { await model.refreshTurnState(chatID: chatID) }
            }
            .font(.caption)
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
    }

    private var composer: some View {
        HStack(alignment: .bottom, spacing: 8) {
            TextField("Send a message…", text: $model.composerText, axis: .vertical)
                .lineLimit(1...4)
                .textFieldStyle(.roundedBorder)
            Button("Send") {
                Task { await model.sendMessage() }
            }
            .disabled(
                model.isBusy || model.composerText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            )
            Button("Stop") {
                Task { await model.cancelTurn() }
            }
            .tint(.red)
            .disabled(!model.isStreaming)
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
    }
}

private struct ChatBubble: View {
    let line: ChatLine

    var body: some View {
        HStack {
            if line.role == .user {
                Spacer(minLength: 32)
            }
            Text(line.text)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(background, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                .foregroundStyle(foreground)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: line.role == .user ? .trailing : .leading)
            if line.role != .user {
                Spacer(minLength: 32)
            }
        }
    }

    private var background: Color {
        switch line.role {
        case .user:
            return .accentColor
        case .assistant:
            return Color.secondary.opacity(0.15)
        case .error:
            return Color.red.opacity(0.15)
        }
    }

    private var foreground: Color {
        switch line.role {
        case .user:
            return .white
        case .assistant, .error:
            return .primary
        }
    }
}
