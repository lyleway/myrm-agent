// [INPUT] `SealedHTTPClient`, UniFFI `parseToolApprovalEvent` / `buildApprovalEditPayload`.
// [OUTPUT] `ApprovalCoordinator` tracking pending batches and resolving chat approvals.
// [POS] Thread-safe approval store per host session; cleared on host switch and never auto-approves on lock screen.

import Foundation

public final class ApprovalCoordinator: @unchecked Sendable {
    private let http: SealedHTTPClient
    private let lock = NSLock()
    private var batches: [String: ApprovalBatchView] = [:]
    private var desktopOnlyByChat: [String: Int] = [:]

    public init(http: SealedHTTPClient) {
        self.http = http
    }

    /// Parses one decrypted SSE event block and stores a batch when it is `tool_approval_request`.
    @discardableResult
    public func ingest(eventBlock: String) throws -> ApprovalBatchView? {
        guard let dto = try parseToolApprovalEvent(plaintextEventBlock: eventBlock) else {
            return nil
        }
        let view = ApprovalBatchView(dto: dto)
        lock.lock()
        batches[view.requestID] = view
        lock.unlock()
        return view
    }

    public func store(_ dto: ToolApprovalBatchDto) -> ApprovalBatchView {
        let view = ApprovalBatchView(dto: dto)
        lock.lock()
        batches[view.requestID] = view
        lock.unlock()
        return view
    }

    public func pendingBatches() -> [ApprovalBatchView] {
        lock.lock()
        defer { lock.unlock() }
        return batches.values.sorted { lhs, rhs in
            if (lhs.expiresAt ?? 0) != (rhs.expiresAt ?? 0) {
                return (lhs.expiresAt ?? 0) < (rhs.expiresAt ?? 0)
            }
            return lhs.requestID < rhs.requestID
        }
    }

    public func pendingItems() -> [ApprovalItemView] {
        pendingBatches().flatMap { $0.items }
    }

    public func batch(id: String) -> ApprovalBatchView? {
        lock.lock()
        defer { lock.unlock() }
        return batches[id]
    }

    public func remove(requestID: String) {
        lock.lock()
        batches.removeValue(forKey: requestID)
        lock.unlock()
    }

    public func clear() {
        lock.lock()
        batches.removeAll()
        desktopOnlyByChat.removeAll()
        lock.unlock()
    }

    public func desktopOnlyCount(chatID: String) -> Int {
        lock.lock()
        defer { lock.unlock() }
        return desktopOnlyByChat[chatID] ?? 0
    }

    /// Loads chat-scoped pending approvals through the paired-phone route.
    public func loadChatApprovals(chatID: String) async throws -> ChatApprovalList {
        let target = "/api/v1/chats/\(SealedHTTPClient.encodePathComponent(chatID))/approvals"
        let response = try await http.send(method: "GET", target: target)
        guard response.isSuccess else {
            throw SealedClientError.requestFailed(status: response.status, body: response.body)
        }
        let list: ChatApprovalList
        do {
            list = try response.decodeJSON(ChatApprovalList.self)
        } catch {
            throw SealedClientError.handshake("invalid approval list payload")
        }
        setDesktopOnly(list.desktopOnly, chatID: chatID)
        return list
    }

    private func setDesktopOnly(_ count: Int, chatID: String) {
        lock.lock()
        desktopOnlyByChat[chatID] = count
        lock.unlock()
    }

    /// Resolves one approval. `editedPayloadJSON` is the `payloadJson` returned by `buildApprovalEditPayload`.
    public func resolveApproval(
        chatID: String,
        approvalID: String,
        decision: ApprovalDecision,
        editedPayloadJSON: String? = nil
    ) async throws -> ApprovalResolveOutcome {
        var body: [String: JSONValue] = [
            "decision": .string(decision.rawValue),
        ]
        if decision == .approve,
           let editedPayloadJSON,
           let edited = try? JSONDecoder().decode(JSONValue.self, from: Data(editedPayloadJSON.utf8)),
           case .object = edited {
            body["edited_payload"] = edited
        }
        let target = "/api/v1/chats/\(SealedHTTPClient.encodePathComponent(chatID))/approvals/\(SealedHTTPClient.encodePathComponent(approvalID))/resolve"
        let response = try await http.postJSON(target: target, jsonObject: body)
        if response.status == 404 {
            removeItem(approvalID: approvalID)
            return .alreadyResolved
        }
        guard response.isSuccess else {
            throw SealedClientError.requestFailed(status: response.status, body: response.body)
        }
        removeItem(approvalID: approvalID)
        return .resolved
    }

    /// Edits then approves one item: invalid field types fail closed before any network write.
    public func approveWithEdits(
        chatID: String,
        item: ApprovalItemView,
        changedTexts: [String: String]
    ) async throws -> ApprovalResolveOutcome {
        let outcome = try item.editOutcome(changedTexts: changedTexts)
        guard outcome.invalidFields.isEmpty else {
            throw ApprovalEditError.invalidFields(outcome.invalidFields)
        }
        return try await resolveApproval(
            chatID: chatID,
            approvalID: item.dto.requestId,
            decision: .approve,
            editedPayloadJSON: outcome.payloadJson
        )
    }

    /// Removes only the resolved item; a multi-item batch keeps its other pending cards visible.
    private func removeItem(approvalID: String) {
        lock.lock()
        var remainingBatches: [String: ApprovalBatchView] = [:]
        for (batchID, batch) in batches {
            if batch.requestID == approvalID && batch.dto.items.count <= 1 {
                continue
            }
            let remainingItems = batch.dto.items.filter { $0.requestId != approvalID }
            if remainingItems.isEmpty {
                continue
            }
            if remainingItems.count == batch.dto.items.count {
                remainingBatches[batchID] = batch
                continue
            }
            var updated = batch.dto
            updated.items = remainingItems
            updated.batchSize = UInt32(remainingItems.count)
            remainingBatches[batchID] = ApprovalBatchView(dto: updated)
        }
        batches = remainingBatches
        lock.unlock()
    }
}

public enum ApprovalEditError: Error, LocalizedError, Equatable {
    case invalidFields([String])

    public var errorDescription: String? {
        switch self {
        case .invalidFields(let fields):
            return "These fields cannot be converted back to their original type: \(fields.joined(separator: ", "))."
        }
    }
}
