// [INPUT] `ApprovalCoordinator`, batch/item DTO views and edited-field outcomes.
// [OUTPUT] Approve, deny and edit-then-approve actions with pending list synchronization.
// [POS] Approval actions extension of `AppModel`; ensures chat token, guards host identity and fails closed on invalid edits.

import Foundation
import MyrmMobileKit

extension AppModel {
    func approve(_ item: ApprovalItemView, chatIDOverride: String? = nil) async -> Bool {
        await resolve(item: item, decision: .approve, chatIDOverride: chatIDOverride)
    }

    func deny(_ item: ApprovalItemView, chatIDOverride: String? = nil) async -> Bool {
        await resolve(item: item, decision: .deny, chatIDOverride: chatIDOverride)
    }

    func approveWithEdits(
        _ item: ApprovalItemView,
        changedTexts: [String: String],
        chatIDOverride: String? = nil
    ) async -> Bool {
        guard let session = currentSession, session.isActive else { return false }
        guard let chatID = resolveChatID(for: item, override: chatIDOverride) else {
            errorMessage = "This approval has no chat context."
            return false
        }
        if !(await prepareChatToken(session: session, chatID: chatID)) {
            return false
        }
        guard isCurrentSession(session) else { return false }
        isBusy = true
        defer { isBusy = false }
        do {
            let outcome = try await session.approvals.approveWithEdits(
                chatID: chatID,
                item: item,
                changedTexts: changedTexts
            )
            guard isCurrentSession(session) else { return false }
            removePending(item)
            if outcome == .alreadyResolved {
                infoMessage = "Approval was already resolved."
            }
            return true
        } catch {
            guard isCurrentSession(session) else { return false }
            handleApprovalError(error, item: item)
            return false
        }
    }

    func refreshApprovals() async {
        await loadChatApprovals()
        if let session = currentSession {
            pendingApprovals = session.approvals.pendingBatches()
        }
    }

    private func resolve(
        item: ApprovalItemView,
        decision: ApprovalDecision,
        chatIDOverride: String?
    ) async -> Bool {
        guard let session = currentSession, session.isActive else { return false }
        guard let chatID = resolveChatID(for: item, override: chatIDOverride) else {
            errorMessage = "This approval has no chat context."
            return false
        }
        if !(await prepareChatToken(session: session, chatID: chatID)) {
            return false
        }
        guard isCurrentSession(session) else { return false }
        isBusy = true
        defer { isBusy = false }
        do {
            let outcome = try await session.approvals.resolveApproval(
                chatID: chatID,
                approvalID: item.dto.requestId,
                decision: decision
            )
            guard isCurrentSession(session) else { return false }
            removePending(item)
            if outcome == .alreadyResolved {
                infoMessage = "Approval was already resolved."
            }
            return true
        } catch {
            guard isCurrentSession(session) else { return false }
            handleApprovalError(error, item: item)
            return false
        }
    }

    private func prepareChatToken(session: HostSession, chatID: String) async -> Bool {
        do {
            try await session.activateChatToken(for: chatID)
            return isCurrentSession(session)
        } catch {
            guard isCurrentSession(session) else { return false }
            errorMessage = Self.describe(error)
            return false
        }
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

    private func removePending(_ item: ApprovalItemView) {
        guard let session = currentSession else { return }
        pendingApprovals = session.approvals.pendingBatches()
    }

    private func handleApprovalError(_ error: Error, item: ApprovalItemView) {
        if let editError = error as? ApprovalEditError {
            errorMessage = Self.describe(editError)
            return
        }
        if let clientError = error as? SealedClientError,
           case .requestFailed(let status, _) = clientError {
            if status == 404 {
                removePending(item)
                infoMessage = "Approval was already resolved elsewhere."
                return
            }
            if status == 422 {
                errorMessage = "This host refuses edited approvals on the phone route (HTTP 422). Approve without edits or decide on the desktop."
                return
            }
            errorMessage = "Approval request failed (HTTP \(status))."
            return
        }
        errorMessage = Self.describe(error)
    }
}
