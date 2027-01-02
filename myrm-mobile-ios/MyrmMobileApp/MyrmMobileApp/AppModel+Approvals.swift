// [INPUT] `ApprovalCoordinator` (external permission records + LangGraph tool batches) and edit outcomes.
// [OUTPUT] Two-channel approval actions: strict external decisions and batch tool decisions resumed via agent-stream.
// [POS] Approval actions extension of `AppModel`; invalid edits fail before network and batches wait for every item.

import Foundation
import MyrmMobileKit

extension AppModel {
    func approve(_ item: ApprovalItemView, chatIDOverride: String? = nil) async -> Bool {
        await recordToolDecision(
            .approve(actionDigest: item.dto.actionDigest),
            for: item,
            chatIDOverride: chatIDOverride
        )
    }

    func deny(_ item: ApprovalItemView, chatIDOverride: String? = nil) async -> Bool {
        await recordToolDecision(.reject(), for: item, chatIDOverride: chatIDOverride)
    }

    func approveWithEdits(
        _ item: ApprovalItemView,
        changedTexts: [String: String],
        chatIDOverride: String? = nil
    ) async -> Bool {
        let outcome: ApprovalEditOutcome
        do {
            outcome = try item.editOutcome(changedTexts: changedTexts)
        } catch {
            errorMessage = Self.describe(error)
            return false
        }
        guard outcome.invalidFields.isEmpty else {
            errorMessage = ApprovalEditError.invalidFields(outcome.invalidFields).localizedDescription
            return false
        }
        if let payloadJSON = outcome.payloadJson,
           let value = try? JSONDecoder().decode(JSONValue.self, from: Data(payloadJSON.utf8)),
           case .object = value {
            return await recordToolDecision(
                .edit(editedArgs: value, actionDigest: item.dto.actionDigest),
                for: item,
                chatIDOverride: chatIDOverride
            )
        }
        return await recordToolDecision(
            .approve(actionDigest: item.dto.actionDigest),
            for: item,
            chatIDOverride: chatIDOverride
        )
    }

    func resolveExternalApproval(
        _ record: ChatApprovalRecord,
        decision: ApprovalDecision
    ) async -> Bool {
        guard let session = currentSession, session.isActive else { return false }
        let chatID = record.chatID ?? activeChatID
        guard let chatID, !chatID.isEmpty else {
            errorMessage = "This approval has no chat context."
            return false
        }
        do {
            try await session.activateChatToken(for: chatID)
        } catch {
            guard isCurrentSession(session) else { return false }
            errorMessage = Self.describe(error)
            return false
        }
        guard isCurrentSession(session) else { return false }
        isBusy = true
        defer { isBusy = false }
        do {
            let outcome = try await session.approvals.resolveExternalApproval(
                chatID: chatID,
                approvalID: record.id,
                decision: decision
            )
            guard isCurrentSession(session) else { return false }
            refreshExternalApprovals(session: session, chatID: chatID)
            if outcome == .alreadyResolved {
                infoMessage = "Approval was already resolved."
            }
            return true
        } catch {
            guard isCurrentSession(session) else { return false }
            handleApprovalError(error)
            return false
        }
    }

    func refreshApprovals() async {
        await loadChatApprovals()
        if let session = currentSession, let chatID = activeChatID {
            pendingApprovals = pendingBatches(for: chatID, session: session)
        }
    }

    private func recordToolDecision(
        _ decision: ToolApprovalDecisionInput,
        for item: ApprovalItemView,
        chatIDOverride: String?
    ) async -> Bool {
        guard let session = currentSession, session.isActive else { return false }
        guard let chatID = resolveChatID(for: item, override: chatIDOverride) else {
            errorMessage = "This approval has no chat context."
            return false
        }
        guard let batch = session.approvals.batch(id: item.batchID)
            ?? pendingApprovals.first(where: { $0.requestID == item.batchID }) else {
            errorMessage = "This approval batch is no longer pending."
            return false
        }
        pendingToolDecisions[item.id] = decision
        var decisions: [String: ToolApprovalDecisionInput] = [:]
        for dto in batch.dto.items {
            if let selected = pendingToolDecisions[dto.requestId] {
                decisions[dto.requestId] = selected
            }
        }
        let remaining = batch.dto.items.count - decisions.count
        if remaining > 0 {
            infoMessage = "Waiting for \(remaining) more decision(s) in this batch."
            return true
        }
        return await submitToolApprovalBatch(batch, chatID: chatID, decisions: decisions)
    }

    private func resolveChatID(for item: ApprovalItemView, override: String?) -> String? {
        if let override, !override.isEmpty {
            return override
        }
        if let batchChat = pendingApprovals.first(where: { $0.requestID == item.batchID })?.chatID,
           !batchChat.isEmpty {
            return batchChat
        }
        return activeChatID
    }

    private func refreshExternalApprovals(session: HostSession, chatID: String) {
        let current = session.approvals.externalApprovals(chatID: chatID)
        if activeChatID == chatID {
            externalApprovals = current
        }
    }

    private func handleApprovalError(_ error: Error) {
        if let editError = error as? ApprovalEditError {
            errorMessage = Self.describe(editError)
            return
        }
        if let clientError = error as? SealedClientError,
           case .requestFailed(let status, _) = clientError {
            errorMessage = "Approval request failed (HTTP \(status))."
            return
        }
        errorMessage = Self.describe(error)
    }
}
