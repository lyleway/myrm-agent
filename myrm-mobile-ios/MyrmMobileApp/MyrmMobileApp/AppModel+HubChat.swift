// [INPUT] `HostSession` sealed HTTP/SSE APIs, spawn endpoints and chat stream events.
// [OUTPUT] Hub loading, session spawn, chat stream lifecycle, turn steering/cancellation and SSE handling.
// [POS] Chat/logic extension of `AppModel`; all writes rely on the kit's no-replay policy.

import Foundation
import MyrmMobileKit

extension AppModel {
    func loadHub() async {
        guard let session = currentSession, session.isActive else { return }
        hubLoading = true
        defer { hubLoading = false }
        do {
            hubSessions = try await session.http.mobileSessions()
        } catch {
            errorMessage = Self.describe(error)
        }
    }

    func loadSpawnOptions() async {
        guard let session = currentSession, session.isActive else { return }
        do {
            let response = try await session.http.send(
                method: "GET",
                target: "/api/v1/remote-access/mobile/spawn-options"
            )
            guard response.isSuccess else { return }
            let envelope = try response.decodeJSON(SpawnOptionsEnvelope.self)
            spawnOptions = envelope.data
            if spawnAgentID.isEmpty, let defaultAgent = envelope.data.defaultAgentId {
                spawnAgentID = defaultAgent
            }
        } catch {
            // Agent choices are optional; spawn errors surface on the action itself.
        }
    }

    func spawnSession() async {
        guard let session = currentSession, session.isActive else { return }
        let message = spawnMessage.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !message.isEmpty else {
            errorMessage = "Write an initial message first."
            return
        }
        let agentID = spawnAgentID.isEmpty ? (spawnOptions?.defaultAgentId ?? "") : spawnAgentID
        guard !agentID.isEmpty else {
            errorMessage = "Choose an agent first."
            return
        }
        isBusy = true
        defer { isBusy = false }
        do {
            let spawned = try await session.spawnSession(
                agentID: agentID,
                projectID: spawnProjectID.isEmpty ? nil : spawnProjectID,
                initialMessage: message
            )
            spawnMessage = ""
            selectedTab = .chat
            await enterChat(chatID: spawned.chatID, session: session, mintToken: false)
        } catch {
            errorMessage = Self.describe(error)
        }
    }

    func openExistingChat(_ chatID: String) async {
        guard let session = currentSession, session.isActive else { return }
        selectedTab = .chat
        await enterChat(chatID: chatID, session: session, mintToken: true)
    }

    private func enterChat(chatID: String, session: HostSession, mintToken: Bool) async {
        if mintToken {
            do {
                try await session.adoptControlToken(for: chatID)
            } catch {
                errorMessage = Self.describe(error)
                return
            }
        }
        closeChatStream()
        activeChatID = chatID
        chatLines = []
        pendingApprovals = []
        desktopOnlyApprovals = 0
        turnState = nil
        isStreaming = true
        await loadChatApprovals()
        await refreshTurnState(chatID: chatID)
        startStream(chatID: chatID, session: session)
    }

    func startStream(chatID: String, session: HostSession) {
        streamTask?.cancel()
        let target = "/api/v1/agents/chat/\(SealedHTTPClient.encodePathComponent(chatID))/attach"
        streamTask = Task { [weak self] in
            guard let self else { return }
            do {
                let stream = try await session.openEventStream(target: target)
                for try await event in stream {
                    let block = String(decoding: event.plaintext, as: UTF8.self)
                    self.handleStreamBlock(block, session: session)
                }
                if self.activeChatID == chatID {
                    self.isStreaming = false
                }
            } catch {
                if !Task.isCancelled, !(error is CancellationError), self.activeChatID == chatID {
                    self.isStreaming = false
                }
            }
        }
    }

    func handleStreamBlock(_ block: String, session: HostSession) {
        if let batch = try? session.approvals.ingest(eventBlock: block) {
            pendingApprovals = session.approvals.pendingBatches()
            if activeChatID == nil, let chatID = batch.chatID {
                activeChatID = chatID
            }
            return
        }
        guard let payload = SSEEventParser.jsonObject(from: block) else { return }
        let type = payload["type"]?.stringValue?.lowercased() ?? ""
        if type == "tool_approval_request" {
            return
        }
        if ["text", "delta", "token", "message", "assistant_message"].contains(type) {
            let text = payload["data"]?.stringValue
                ?? payload["content"]?.stringValue
                ?? payload["text"]?.stringValue
                ?? ""
            if !text.isEmpty {
                appendAssistant(text)
            }
            return
        }
        if ["turn_complete", "done", "completed", "finish", "end"].contains(type) {
            isStreaming = false
            if let chatID = activeChatID {
                Task { [weak self] in
                    await self?.refreshTurnState(chatID: chatID)
                }
            }
            return
        }
        if ["error", "turn_error"].contains(type) {
            let detail = payload["data"]?.stringValue
                ?? payload["message"]?.stringValue
                ?? "Turn error"
            chatLines.append(ChatLine(role: .error, text: detail))
        }
    }

    private func appendAssistant(_ text: String) {
        if let index = chatLines.indices.last,
           chatLines[index].role == .assistant,
           chatLines[index].streaming {
            chatLines[index].text += text
        } else {
            chatLines.append(ChatLine(role: .assistant, text: text, streaming: true))
        }
    }

    func sendMessage() async {
        guard let session = currentSession, session.isActive, let chatID = activeChatID else { return }
        let text = composerText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        composerText = ""
        chatLines.append(ChatLine(role: .user, text: text))
        let target = "/api/v1/agents/chats/\(SealedHTTPClient.encodePathComponent(chatID))/steer"
        do {
            let response = try await session.http.postJSON(
                target: target,
                jsonObject: ["message": .string(text)]
            )
            guard response.isSuccess else {
                throw SealedClientError.requestFailed(status: response.status, body: response.body)
            }
            let payload = try? response.decodeJSON(JSONValue.self)
            if payload?.objectValue?["success"]?.boolValue == false {
                errorMessage = payload?.objectValue?["message"]?.stringValue
                    ?? "No active turn accepted the message."
                return
            }
            isStreaming = true
        } catch {
            errorMessage = Self.describe(error)
        }
    }

    func cancelTurn() async {
        guard let session = currentSession, let chatID = activeChatID else { return }
        let target = "/api/v1/agents/chats/\(SealedHTTPClient.encodePathComponent(chatID))/cancel"
        _ = try? await session.http.postJSON(target: target, jsonObject: [:])
        isStreaming = false
        await refreshTurnState(chatID: chatID)
    }

    func refreshTurnState(chatID: String) async {
        guard let session = currentSession, session.isActive else { return }
        do {
            turnState = try await session.http.turnState(chatID: chatID)
        } catch {
            // Turn state is advisory; the stream remains authoritative.
        }
    }

    func loadChatApprovals() async {
        guard let session = currentSession, session.isActive, let chatID = activeChatID else { return }
        do {
            let list = try await session.approvals.loadChatApprovals(chatID: chatID)
            desktopOnlyApprovals = list.desktopOnly
        } catch {
            // Approval refresh is best-effort; pending cards arrive on the stream.
        }
    }
}
