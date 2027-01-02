// [INPUT] `SealedHTTPClient`, UniFFI `parseToolApprovalEvent` and chat approval list/decsion routes.
// [OUTPUT] `ApprovalCoordinator` tracking tool batches and external-agent permissions per host session.
// [POS] Thread-safe approval store per host session; clears on host switch and never auto-approves on lock screen.

import Foundation

public final class ApprovalCoordinator: @unchecked Sendable {
    let http: SealedHTTPClient
    private let lock = NSLock()
    private var batches: [String: ApprovalBatchView] = [:]
    private var externalApprovalsByChat: [String: [ChatApprovalRecord]] = [:]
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
        let view = ApprovalBatchView(dto: dto, messageID: Self.messageID(from: eventBlock))
        lock.lock()
        batches[view.requestID] = view
        lock.unlock()
        return view
    }

    public func store(_ dto: ToolApprovalBatchDto, messageID: String? = nil) -> ApprovalBatchView {
        let view = ApprovalBatchView(dto: dto, messageID: messageID)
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
        externalApprovalsByChat.removeAll()
        desktopOnlyByChat.removeAll()
        lock.unlock()
    }

    public func desktopOnlyCount(chatID: String) -> Int {
        lock.lock()
        defer { lock.unlock() }
        return desktopOnlyByChat[chatID] ?? 0
    }

    public func externalApprovals(chatID: String) -> [ChatApprovalRecord] {
        lock.lock()
        defer { lock.unlock() }
        return externalApprovalsByChat[chatID] ?? []
    }

    /// Loads chat-scoped pending external-agent approvals through the paired-phone route.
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
        storeChatApprovals(list, chatID: chatID)
        return list
    }

    /// Decides one external-agent permission request; the phone route accepts only `decision`.
    public func resolveExternalApproval(
        chatID: String,
        approvalID: String,
        decision: ApprovalDecision
    ) async throws -> ApprovalResolveOutcome {
        let payload = AgentStreamRequestBuilder.buildExternalDecisionPayload(decision: decision)
        let target = "/api/v1/chats/\(SealedHTTPClient.encodePathComponent(chatID))/approvals/\(SealedHTTPClient.encodePathComponent(approvalID))/resolve"
        let response = try await http.postJSON(target: target, jsonObject: payload)
        if response.status == 404 {
            removeExternalApproval(chatID: chatID, approvalID: approvalID)
            return .alreadyResolved
        }
        guard response.isSuccess else {
            throw SealedClientError.requestFailed(status: response.status, body: response.body)
        }
        removeExternalApproval(chatID: chatID, approvalID: approvalID)
        return .resolved
    }

    private func storeChatApprovals(_ list: ChatApprovalList, chatID: String) {
        lock.lock()
        externalApprovalsByChat[chatID] = list.approvals
        desktopOnlyByChat[chatID] = list.desktopOnly
        lock.unlock()
    }

    private func removeExternalApproval(chatID: String, approvalID: String) {
        lock.lock()
        externalApprovalsByChat[chatID]?.removeAll { $0.id == approvalID }
        lock.unlock()
    }

    private static func messageID(from eventBlock: String) -> String? {
        var dataLines: [String] = []
        for rawLine in eventBlock.split(separator: "\n", omittingEmptySubsequences: false) {
            var line = String(rawLine)
            if line.hasSuffix("\r") {
                line.removeLast()
            }
            guard line.hasPrefix("data:") else { continue }
            var rest = String(line.dropFirst("data:".count))
            if rest.hasPrefix(" ") {
                rest.removeFirst()
            }
            dataLines.append(rest)
        }
        guard !dataLines.isEmpty else { return nil }
        let joined = dataLines.joined(separator: "\n")
        guard let value = try? JSONDecoder().decode(JSONValue.self, from: Data(joined.utf8)),
              let object = value.objectValue
        else {
            return nil
        }
        if let messageID = object["messageId"]?.stringValue, !messageID.isEmpty {
            return messageID
        }
        if let messageID = object["message_id"]?.stringValue, !messageID.isEmpty {
            return messageID
        }
        return nil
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
