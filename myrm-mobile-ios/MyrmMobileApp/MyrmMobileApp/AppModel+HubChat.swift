// [INPUT] `HostSession` sealed HTTP APIs, spawn endpoints and chat stream events.
// [OUTPUT] Hub loading, project sync, session spawn, chat entry, steering, turn state and approvals refresh.
// [POS] Hub/chat extension of `AppModel`; guards async results by host/chat identity and restores hub/chat tokens.

import Foundation
import MyrmMobileKit

extension AppModel {
    func loadHub() async {
        guard let session = currentSession, session.isActive else { return }
        _ = session.activateHubToken()
        hubLoading = true
        defer {
            if isCurrentSession(session) {
                hubLoading = false
            }
        }
        do {
            let dto = try await session.http.mobileSessions()
            guard isCurrentSession(session), !Task.isCancelled else { return }
            hubSessions = dto
        } catch {
            guard isCurrentSession(session), !Task.isCancelled else { return }
            errorMessage = Self.describe(error)
        }
    }

    func loadSpawnOptions() async {
        guard let session = currentSession, session.isActive else { return }
        _ = session.activateHubToken()
        do {
            let response = try await session.http.send(
                method: "GET",
                target: "/api/v1/remote-access/mobile/spawn-options"
            )
            guard isCurrentSession(session), !Task.isCancelled, response.isSuccess else { return }
            let envelope = try response.decodeJSON(SpawnOptionsEnvelope.self)
            guard isCurrentSession(session), !Task.isCancelled else { return }
            let registered = envelope.data.projects.map {
                RegisteredProject(id: $0.id, name: $0.name)
            }
            if (try? registry.updateProjects(
                hostID: session.record.profileID,
                projects: registered
            )) != nil {
                refreshHosts()
            }
            guard isCurrentSession(session), !Task.isCancelled else { return }
            spawnOptions = envelope.data
            if spawnAgentID.isEmpty {
                spawnAgentID = envelope.data.defaultAgentId
                    ?? envelope.data.agents.first?.id
                    ?? ""
            }
            if !spawnProjectID.isEmpty,
               !activeHostProjects.contains(where: { $0.id == spawnProjectID }) {
                spawnProjectID = ""
            }
        } catch {
            // Agent and project options are optional; spawn errors surface on the action itself.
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
        _ = session.activateHubToken()
        do {
            let spawned = try await session.spawnSession(
                agentID: agentID,
                projectID: spawnProjectID.isEmpty ? nil : spawnProjectID,
                initialMessage: message
            )
            guard isCurrentSession(session) else { return }
            spawnMessage = ""
            selectedTab = .chat
            await enterChat(
                chatID: spawned.chatID,
                session: session,
                initialMessage: message,
                fallbackAgentID: agentID
            )
        } catch {
            guard isCurrentSession(session) else { return }
            errorMessage = Self.describe(error)
        }
    }

    func openExistingChat(_ chatID: String) async {
        guard let session = currentSession, session.isActive else { return }
        selectedTab = .chat
        await enterChat(chatID: chatID, session: session)
    }

    private func enterChat(
        chatID: String,
        session: HostSession,
        initialMessage: String? = nil,
        fallbackAgentID: String? = nil
    ) async {
        do {
            try await session.activateChatToken(for: chatID)
        } catch {
            guard isCurrentSession(session) else { return }
            errorMessage = Self.describe(error)
            return
        }
        guard isCurrentSession(session) else { return }
        closeChatStream()
        activeChatID = chatID
        activeChatActionMode = "agent"
        activeChatAgentID = fallbackAgentID
        chatLines = []
        pendingApprovals = []
        pendingToolDecisions = [:]
        externalApprovals = []
        desktopOnlyApprovals = 0
        turnState = nil
        isStreaming = false
        historyHasMore = false
        historyNextCursor = nil
        isLoadingOlderMessages = false
        turnProgress.reset()
        takeoverSnapshot = nil
        takeoverSnapshotUnavailable = false
        takeoverSnapshotLoading = false
        takeoverSnapshotError = nil
        await loadChatContext(chatID: chatID, session: session, fallbackAgentID: fallbackAgentID)
        guard isCurrentSession(session), activeChatID == chatID else { return }
        if turnState?.running == true || turnState?.awaitingApproval == true {
            isStreaming = true
            startAttachStream(chatID: chatID, session: session)
        }
        if let initialMessage, !initialMessage.isEmpty {
            await startAgentTurn(query: initialMessage, chatID: chatID, session: session)
        }
    }

    func handleStreamBlock(_ block: String, session: HostSession) {
        if let batch = try? session.approvals.ingest(eventBlock: block) {
            if activeChatID == nil, let chatID = batch.chatID {
                activeChatID = chatID
            }
            if let activeChatID {
                pendingApprovals = pendingBatches(for: activeChatID, session: session)
            }
            return
        }
        guard let payload = SSEEventParser.jsonObject(from: block) else { return }
        turnProgress.consume(eventBlock: block)
        let type = payload["type"]?.stringValue?.lowercased() ?? ""
        if type == "tool_approval_request" {
            return
        }
        if type == "catchup_snapshot" {
            if let snapshot = payload["data"]?.objectValue,
               let content = snapshot["content"]?.stringValue,
               !content.isEmpty {
                if let last = chatLines.indices.last,
                   chatLines[last].role == .assistant,
                   chatLines[last].streaming {
                    chatLines[last].text = content
                } else {
                    chatLines.append(ChatLine(role: .assistant, text: content, streaming: true))
                }
            }
            return
        }
        if type == "message_end" {
            isStreaming = false
            if let last = chatLines.indices.last, chatLines[last].role == .assistant {
                chatLines[last].streaming = false
            }
            return
        }
        if type == "cancelled" || type == "agent_cancelled" {
            isStreaming = false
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
            return
        }
        if ["error", "turn_error"].contains(type) {
            let detail = payload["data"]?.stringValue
                ?? payload["message"]?.stringValue
                ?? "Turn error"
            chatLines.append(ChatLine(role: .error, text: detail))
            return
        }
        if type == "approval_resolved" || type == "approval_timeout", let activeChatID {
            pendingApprovals = pendingBatches(for: activeChatID, session: session)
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
        let turnRunning = (turnState?.running ?? false) || isStreaming
        if !turnRunning {
            await startAgentTurn(query: text, chatID: chatID, session: session)
            return
        }
        do {
            try await session.activateChatToken(for: chatID)
        } catch {
            guard isCurrentSession(session) else { return }
            errorMessage = Self.describe(error)
            return
        }
        guard isCurrentSession(session), activeChatID == chatID else { return }
        let target = "/api/v1/agents/chats/\(SealedHTTPClient.encodePathComponent(chatID))/steer"
        do {
            let response = try await session.http.postJSON(
                target: target,
                jsonObject: ["message": .string(text)]
            )
            guard isCurrentSession(session), activeChatID == chatID else { return }
            guard response.isSuccess else {
                throw SealedClientError.requestFailed(status: response.status, body: response.body)
            }
            let payload = try? response.decodeJSON(JSONValue.self)
            if payload?.objectValue?["success"]?.boolValue == false {
                errorMessage = payload?.objectValue?["message"]?.stringValue
                    ?? "No active turn accepted the message."
                return
            }
            composerText = ""
            chatLines.append(ChatLine(role: .user, text: text))
        } catch {
            guard isCurrentSession(session), activeChatID == chatID else { return }
            errorMessage = Self.describe(error)
        }
    }

    func cancelTurn() async {
        guard let session = currentSession, session.isActive, let chatID = activeChatID else { return }
        do {
            try await session.activateChatToken(for: chatID)
        } catch {
            guard isCurrentSession(session) else { return }
            errorMessage = Self.describe(error)
            return
        }
        guard isCurrentSession(session), activeChatID == chatID else { return }
        let target = "/api/v1/agents/chats/\(SealedHTTPClient.encodePathComponent(chatID))/cancel"
        let response = try? await session.http.postJSON(target: target, jsonObject: [:])
        guard isCurrentSession(session), activeChatID == chatID else { return }
        if response?.isSuccess == true {
            closeChatStream()
        }
        await refreshTurnState(chatID: chatID)
    }

    func refreshTurnState(chatID: String) async {
        guard let session = currentSession, session.isActive, activeChatID == chatID else { return }
        try? await session.activateChatToken(for: chatID)
        guard isCurrentSession(session), activeChatID == chatID else { return }
        do {
            let state = try await session.http.turnState(chatID: chatID)
            guard isCurrentSession(session), activeChatID == chatID else { return }
            turnState = state
        } catch {
            // Turn state is advisory; the streams remain authoritative.
        }
    }

    func pendingBatches(for chatID: String, session: HostSession) -> [ApprovalBatchView] {
        session.approvals.pendingBatches().filter {
            $0.chatID == nil || $0.chatID == chatID
        }
    }

    func loadChatApprovals() async {
        guard let session = currentSession, session.isActive, let chatID = activeChatID else { return }
        do {
            try await session.activateChatToken(for: chatID)
        } catch {
            return
        }
        guard isCurrentSession(session), activeChatID == chatID else { return }
        do {
            let list = try await session.approvals.loadChatApprovals(chatID: chatID)
            guard isCurrentSession(session), activeChatID == chatID else { return }
            desktopOnlyApprovals = list.desktopOnly
            externalApprovals = session.approvals.externalApprovals(chatID: chatID)
            pendingApprovals = pendingBatches(for: chatID, session: session)
        } catch {
            // Approval refresh is best-effort; pending cards also arrive on the stream.
        }
    }
}
