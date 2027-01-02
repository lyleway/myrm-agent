// [INPUT] `ApprovalCoordinator` (external permission records + LangGraph tool batches) and edit outcomes.
// [OUTPUT] Two-channel approval actions with `WORKBENCH R12` receipts and ToC-safe error messaging.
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
            errorMessage = localized("approval.invalid_edit")
            return false
        }
        guard outcome.invalidFields.isEmpty else {
            errorMessage = localized("approval.invalid_edit")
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
            errorMessage = localized("chat.error_banner")
            return false
        }
        do {
            try await session.activateChatToken(for: chatID)
        } catch {
            guard isCurrentSession(session) else { return false }
            errorMessage = localized("chat.error_banner")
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
                recordReceipt(id: record.id, label: record.displayTitle, status: .handledOnDesktop)
                infoMessage = localized("approval.state_handled_desktop")
            } else {
                recordReceipt(id: record.id, label: record.displayTitle, status: .confirmed)
                infoMessage = localized("approval.state_confirmed")
            }
            return true
        } catch {
            guard isCurrentSession(session) else { return false }
            errorMessage = localized("chat.error_banner")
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
            errorMessage = localized("chat.error_banner")
            return false
        }
        guard let batch = session.approvals.batch(id: item.batchID)
            ?? pendingApprovals.first(where: { $0.requestID == item.batchID }) else {
            errorMessage = localized("approval.state_pending_check")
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
            infoMessage = "\(remaining) / \(batch.dto.items.count)"
            return true
        }
        let ok = await submitToolApprovalBatch(batch, chatID: chatID, decisions: decisions)
        if ok {
            recordReceipt(id: batch.requestID, label: item.dto.toolName, status: .confirmed)
        }
        return ok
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
}
