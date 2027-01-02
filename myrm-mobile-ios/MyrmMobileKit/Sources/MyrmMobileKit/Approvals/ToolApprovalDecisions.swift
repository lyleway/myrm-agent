// [INPUT] `ApprovalBatchView`, per-item decisions and `SealedHTTPClient` POST SSE support.
// [OUTPUT] LangGraph tool-approval resume payload builder, agent-stream turn payload builder and resume streaming.
// [POS] Tool approval cards resume parked turns through POST /api/v1/agents/agent-stream; external permissions stay on their own route.

import Foundation

public enum ApprovalToolResumeError: Error, LocalizedError, Equatable {
    case missingMessageID
    case missingChatID
    case missingDecisions([String])
    case missingEditedArgs(requestID: String)

    public var errorDescription: String? {
        switch self {
        case .missingMessageID:
            return "The approval event carried no message id to resume."
        case .missingChatID:
            return "This approval has no chat context."
        case .missingDecisions(let ids):
            return "Decide every item before resuming: \(ids.joined(separator: ", "))."
        case .missingEditedArgs(let requestID):
            return "The edited arguments for \(requestID) must be a JSON object."
        }
    }
}

public struct ToolApprovalDecisionInput: Equatable, Sendable {
    public enum Kind: String, Equatable, Sendable {
        case approve
        case edit
        case reject
    }

    public let kind: Kind
    public let editedArgs: JSONValue?
    public let actionDigest: String?

    public init(kind: Kind, editedArgs: JSONValue? = nil, actionDigest: String? = nil) {
        self.kind = kind
        self.editedArgs = editedArgs
        self.actionDigest = actionDigest
    }

    public static func approve(actionDigest: String? = nil) -> ToolApprovalDecisionInput {
        ToolApprovalDecisionInput(kind: .approve, actionDigest: actionDigest)
    }

    public static func reject() -> ToolApprovalDecisionInput {
        ToolApprovalDecisionInput(kind: .reject)
    }

    public static func edit(editedArgs: JSONValue, actionDigest: String? = nil) -> ToolApprovalDecisionInput {
        ToolApprovalDecisionInput(kind: .edit, editedArgs: editedArgs, actionDigest: actionDigest)
    }
}

public enum AgentStreamRequestBuilder {
    /// New user turn payload for `POST /api/v1/agents/agent-stream`.
    public static func buildTurnPayload(
        query: String,
        chatID: String,
        messageID: String,
        actionMode: String,
        timezone: String,
        agentID: String?
    ) -> [String: JSONValue] {
        var payload: [String: JSONValue] = [
            "query": .string(query),
            "message_id": .string(messageID),
            "chat_id": .string(chatID),
            "action_mode": .string(actionMode),
            "timezone": .string(timezone),
        ]
        if let agentID, !agentID.isEmpty {
            payload["agent_id"] = .string(agentID)
        }
        return payload
    }

    /// LangGraph tool-approval resume payload for `POST /api/v1/agents/agent-stream`.
    public static func buildToolResumePayload(
        batch: ApprovalBatchView,
        chatID: String,
        messageID: String,
        decisions: [String: ToolApprovalDecisionInput],
        timezone: String,
        actionMode: String = "agent"
    ) throws -> [String: JSONValue] {
        guard !messageID.isEmpty else {
            throw ApprovalToolResumeError.missingMessageID
        }
        guard !chatID.isEmpty else {
            throw ApprovalToolResumeError.missingChatID
        }
        let orderedItems = batch.dto.items.sorted { $0.index < $1.index }
        let missing = orderedItems.filter { decisions[$0.requestId] == nil }.map(\.requestId)
        guard missing.isEmpty else {
            throw ApprovalToolResumeError.missingDecisions(missing)
        }
        var decisionValues: [JSONValue] = []
        for item in orderedItems {
            guard let decision = decisions[item.requestId] else {
                throw ApprovalToolResumeError.missingDecisions([item.requestId])
            }
            if decision.kind == .edit {
                guard let edited = decision.editedArgs, case .object = edited else {
                    throw ApprovalToolResumeError.missingEditedArgs(requestID: item.requestId)
                }
            }
            var extensions: [String: JSONValue] = ["allowAlways": .bool(false)]
            var object: [String: JSONValue] = ["type": .string(decision.kind.rawValue)]
            let digest = decision.actionDigest ?? item.actionDigest
            switch decision.kind {
            case .approve:
                applyDigest(digest, to: &object, extensions: &extensions)
            case .edit:
                object["args"] = decision.editedArgs
                applyDigest(digest, to: &object, extensions: &extensions)
            case .reject:
                break
            }
            object["extensions"] = .object(extensions)
            decisionValues.append(.object(object))
        }
        var resumeValue: [String: JSONValue] = [
            "decisions": .array(decisionValues),
        ]
        if let interruptID = batch.dto.interruptId, !interruptID.isEmpty {
            resumeValue["interruptId"] = .string(interruptID)
        }
        return [
            "query": .string(""),
            "message_id": .string(messageID),
            "chat_id": .string(chatID),
            "action_mode": .string(actionMode),
            "timezone": .string(timezone),
            "resume_value": .object(resumeValue),
        ]
    }

    /// External-agent permission decision body; the phone route forbids any extra field.
    public static func buildExternalDecisionPayload(decision: ApprovalDecision) -> [String: JSONValue] {
        ["decision": .string(decision.rawValue)]
    }

    private static func applyDigest(
        _ digest: String?,
        to object: inout [String: JSONValue],
        extensions: inout [String: JSONValue]
    ) {
        guard let digest, !digest.isEmpty else { return }
        object["action_digest"] = .string(digest)
        object["actionDigest"] = .string(digest)
        extensions["actionDigest"] = .string(digest)
        extensions["action_digest"] = .string(digest)
    }
}

extension ApprovalCoordinator {
    public func resumeToolApproval(
        batch: ApprovalBatchView,
        chatID: String,
        decisions: [String: ToolApprovalDecisionInput],
        timezone: String = TimeZone.current.identifier,
        actionMode: String = "agent"
    ) async throws -> AsyncThrowingStream<DecodedEvent, Error> {
        let payload = try AgentStreamRequestBuilder.buildToolResumePayload(
            batch: batch,
            chatID: chatID,
            messageID: batch.messageID ?? "",
            decisions: decisions,
            timezone: timezone,
            actionMode: actionMode
        )
        let body: Data
        do {
            body = try JSONEncoder().encode(payload)
        } catch {
            throw SealedClientError.handshake("could not encode approval resume")
        }
        return try await http.openEventStream(
            method: "POST",
            target: "/api/v1/agents/agent-stream",
            body: body,
            extraHeaders: [HttpHeader(name: "Content-Type", value: "application/json")]
        )
    }
}
