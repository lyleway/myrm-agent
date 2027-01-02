// [INPUT] Chat detail/messages routes, sealed agent-stream POST and approval resume streams.
// [OUTPUT] Chat context loading, new turns, attach/resume stream consumption and tool approval batch submission.
// [POS] Turn lifecycle extension of `AppModel`; starts idle turns via agent-stream and resumes parked approvals correctly.

import Foundation
import MyrmMobileKit

extension AppModel {
    func loadChatContext(
        chatID: String,
        session: HostSession,
        fallbackAgentID: String?
    ) async {
        let encoded = SealedHTTPClient.encodePathComponent(chatID)
        if let response = try? await session.http.send(method: "GET", target: "/api/v1/chats/\(encoded)"),
           response.isSuccess,
           let envelope = try? response.decodeJSON(ChatDetailEnvelope.self) {
            guard isCurrentSession(session), activeChatID == chatID else { return }
            let mode = envelope.data.chat.actionMode
            if mode == "agent" || mode == "fast" {
                activeChatActionMode = mode ?? "agent"
            }
            if let agentID = envelope.data.chat.agentId, !agentID.isEmpty {
                activeChatAgentID = agentID
            } else if let fallbackAgentID, !fallbackAgentID.isEmpty {
                activeChatAgentID = fallbackAgentID
            }
        }
        guard isCurrentSession(session), activeChatID == chatID else { return }
        if let response = try? await session.http.send(
            method: "GET",
            target: "/api/v1/chats/\(encoded)/messages?limit=50"
        ), response.isSuccess,
           let envelope = try? response.decodeJSON(ChatMessagesEnvelope.self) {
            guard isCurrentSession(session), activeChatID == chatID else { return }
            chatLines = envelope.data.displayLines.map { ChatLine($0) }
            historyHasMore = envelope.data.hasMore
            historyNextCursor = envelope.data.nextCursor
        }
        guard isCurrentSession(session), activeChatID == chatID else { return }
        await loadChatApprovals()
        await refreshTurnState(chatID: chatID)
    }

    func startAgentTurn(query: String, chatID: String, session: HostSession) async {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        do {
            try await session.activateChatToken(for: chatID)
        } catch {
            guard isCurrentSession(session) else { return }
            errorMessage = localized("chat.error_banner")
            return
        }
        guard isCurrentSession(session), activeChatID == chatID else { return }
        closeChatStream()
        turnProgress.reset()
        if composerText.trimmingCharacters(in: .whitespacesAndNewlines) == trimmed {
            composerText = ""
        }
        chatLines.append(ChatLine(role: .user, text: trimmed))
        isStreaming = true
        let payload = AgentStreamRequestBuilder.buildTurnPayload(
            query: trimmed,
            chatID: chatID,
            messageID: UUID().uuidString.lowercased(),
            actionMode: activeChatActionMode,
            timezone: TimeZone.current.identifier,
            agentID: activeChatAgentID
        )
        let stream: AsyncThrowingStream<DecodedEvent, Error>
        do {
            stream = try await session.postEventStream(
                target: "/api/v1/agents/agent-stream",
                jsonObject: payload
            )
        } catch {
            guard isCurrentSession(session), activeChatID == chatID else { return }
            isStreaming = false
            if let index = chatLines.lastIndex(where: { $0.role == .user && $0.text == trimmed }) {
                chatLines.remove(at: index)
            }
            if composerText.isEmpty {
                composerText = trimmed
            }
            errorMessage = localized("chat.notice_send_failed")
            return
        }
        guard isCurrentSession(session), activeChatID == chatID else { return }
        streamTask = Task { [weak self] in
            guard let self else { return }
            do {
                try await self.consumeStream(stream, chatID: chatID, session: session)
            } catch {
                self.handleTurnStreamError(error, chatID: chatID, session: session)
            }
        }
    }

    func startAttachStream(chatID: String, session: HostSession) {
        streamTask?.cancel()
        let target = "/api/v1/agents/chat/\(SealedHTTPClient.encodePathComponent(chatID))/attach"
        streamTask = Task { [weak self] in
            guard let self else { return }
            do {
                let stream = try await session.openEventStream(target: target)
                guard self.isCurrentSession(session), self.activeChatID == chatID else { return }
                self.isStreaming = true
                try await self.consumeStream(stream, chatID: chatID, session: session)
            } catch {
                guard !Task.isCancelled, !(error is CancellationError),
                      self.isCurrentSession(session), self.activeChatID == chatID
                else { return }
                if let clientError = error as? SealedClientError,
                   case .requestFailed(let status, _) = clientError,
                   status == 404 {
                    self.isStreaming = false
                    return
                }
                self.isStreaming = false
                self.errorMessage = self.localized("chat.error_banner")
            }
        }
    }

    func consumeStream(
        _ stream: AsyncThrowingStream<DecodedEvent, Error>,
        chatID: String,
        session: HostSession
    ) async throws {
        for try await event in stream {
            guard !Task.isCancelled, isCurrentSession(session), activeChatID == chatID else { return }
            let block = String(decoding: event.plaintext, as: UTF8.self)
            handleStreamBlock(block, session: session)
        }
        guard isCurrentSession(session), activeChatID == chatID else { return }
        isStreaming = false
        await refreshTurnState(chatID: chatID)
        await loadChatApprovals()
    }

    private func handleTurnStreamError(_ error: Error, chatID: String, session: HostSession) {
        guard !Task.isCancelled, !(error is CancellationError),
              isCurrentSession(session), activeChatID == chatID
        else { return }
        isStreaming = false
        errorMessage = localized("chat.error_banner")
    }

    func submitToolApprovalBatch(
        _ batch: ApprovalBatchView,
        chatID: String,
        decisions: [String: ToolApprovalDecisionInput]
    ) async -> Bool {
        guard let session = currentSession, session.isActive else { return false }
        do {
            try await session.activateChatToken(for: chatID)
        } catch {
            guard isCurrentSession(session) else { return false }
            errorMessage = localized("chat.error_banner")
            return false
        }
        guard isCurrentSession(session) else { return false }
        guard let messageID = batch.messageID, !messageID.isEmpty else {
            errorMessage = localized("approval.state_pending_check")
            return false
        }
        isBusy = true
        defer { isBusy = false }
        do {
            let stream = try await session.approvals.resumeToolApproval(
                batch: batch,
                chatID: chatID,
                decisions: decisions,
                timezone: TimeZone.current.identifier,
                actionMode: activeChatActionMode
            )
            guard isCurrentSession(session), activeChatID == chatID else { return false }
            session.approvals.remove(requestID: batch.requestID)
            pendingApprovals = pendingBatches(for: chatID, session: session)
            for item in batch.items {
                pendingToolDecisions.removeValue(forKey: item.id)
            }
            closeChatStream()
            turnProgress.reset()
            isStreaming = true
            streamTask = Task { [weak self] in
                guard let self else { return }
                do {
                    try await self.consumeStream(stream, chatID: chatID, session: session)
                } catch {
                    self.handleTurnStreamError(error, chatID: chatID, session: session)
                }
            }
            return true
        } catch {
            guard isCurrentSession(session) else { return false }
            if let clientError = error as? SealedClientError,
               case .requestFailed(let status, _) = clientError,
               status == 409 {
                session.approvals.remove(requestID: batch.requestID)
                pendingApprovals = pendingBatches(for: chatID, session: session)
                for item in batch.items {
                    pendingToolDecisions.removeValue(forKey: item.id)
                }
                let label = batch.items.first?.dto.toolName ?? "approval"
                recordReceipt(id: batch.requestID, label: label, status: .handledOnDesktop)
                infoMessage = localized("approval.state_handled_desktop")
                return true
            }
            recordReceipt(
                id: batch.requestID,
                label: batch.items.first?.dto.toolName ?? "approval",
                status: .pendingCheck
            )
            errorMessage = localized("chat.error_banner")
            return false
        }
    }
}
