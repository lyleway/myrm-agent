// [INPUT] UniFFI `ToolApprovalBatchDto` / `ToolApprovalItemDto` and `buildApprovalEditPayload`.
// [OUTPUT] `ApprovalRiskFlag`, `ApprovalField`, `ApprovalBatchView`, `ApprovalItemView`, decision types.
// [POS] Presentation-safe approval models; every item of a batch is exposed, edits delegate to the shared Rust core.

import Foundation

public enum ApprovalRiskFlag: String, CaseIterable, Sendable, Equatable, Hashable, Identifiable {
    case smartDenied
    case heldForPerson
    case spend
    case irreversibleDestructive
    case sociallyIrreversible
    case requiresDualInsurance
    case domainApproval

    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .smartDenied:
            return "Smart review denied"
        case .heldForPerson:
            return "Held for a person"
        case .spend:
            return "Spending money"
        case .irreversibleDestructive:
            return "Irreversible"
        case .sociallyIrreversible:
            return "Public or social"
        case .requiresDualInsurance:
            return "Dual confirmation"
        case .domainApproval:
            return "Domain approval"
        }
    }
}

public enum ApprovalDecision: String, Sendable, Equatable, CaseIterable {
    case approve
    case deny
}

public struct ApprovalField: Equatable, Sendable, Identifiable {
    public let key: String
    public let text: String
    public let isMultiline: Bool

    public var id: String { key }

    public init(key: String, text: String) {
        self.key = key
        self.text = text
        self.isMultiline = text.contains("\n")
    }
}

public struct ApprovalItemView: Equatable, Sendable, Identifiable {
    public let batchID: String
    public let dto: ToolApprovalItemDto

    public init(batchID: String, dto: ToolApprovalItemDto) {
        self.batchID = batchID
        self.dto = dto
    }

    public var id: String { dto.requestId }
    public var index: Int { Int(dto.index) }
    public var toolName: String { dto.toolName }
    public var descriptionText: String { dto.description }
    public var argsJSON: String { dto.argsJson }
    public var domains: [String] { dto.domains }

    public var riskFlags: [ApprovalRiskFlag] {
        var flags: [ApprovalRiskFlag] = []
        if dto.smartDenied { flags.append(.smartDenied) }
        if dto.heldForPerson { flags.append(.heldForPerson) }
        if dto.isSpend { flags.append(.spend) }
        if dto.irreversibleDestructive { flags.append(.irreversibleDestructive) }
        if dto.sociallyIrreversible { flags.append(.sociallyIrreversible) }
        if dto.requiresDualInsurance { flags.append(.requiresDualInsurance) }
        if dto.domainApproval { flags.append(.domainApproval) }
        return flags
    }

    public var spendSummary: String? {
        guard dto.isSpend else { return nil }
        let amount = dto.spendAmount ?? "?"
        let currency = dto.spendCurrency ?? ""
        return "\(amount) \(currency)".trimmingCharacters(in: .whitespaces)
    }

    public var allowsApprove: Bool {
        dto.allowedDecisions.isEmpty || dto.allowedDecisions.contains("approve")
    }

    public var allowsDeny: Bool {
        dto.allowedDecisions.isEmpty || dto.allowedDecisions.contains("deny") || dto.allowedDecisions.contains("reject")
    }

    /// Parses `argsJson` into editable fields; values keep the same text rules as the Rust edit contract.
    public var fields: [ApprovalField] {
        guard let value = try? JSONDecoder().decode(JSONValue.self, from: Data(dto.argsJson.utf8)),
              case .object(let object) = value
        else {
            return []
        }
        return object.keys.sorted().map { key in
            ApprovalField(key: key, text: ApprovalItemView.stringify(object[key] ?? .null))
        }
    }

    /// Applies only the edited field texts (keys not present keep their original value) through the Rust core.
    public func editOutcome(changedTexts: [String: String]) throws -> ApprovalEditOutcome {
        let editsJSON: String
        if let data = try? JSONEncoder().encode(changedTexts),
           let text = String(data: data, encoding: .utf8) {
            editsJSON = text
        } else {
            editsJSON = "{}"
        }
        return try buildApprovalEditPayload(shownJson: dto.argsJson, editsJson: editsJSON)
    }

    private static func stringify(_ value: JSONValue) -> String {
        switch value {
        case .string(let text):
            return text
        case .null:
            return ""
        case .bool(let flag):
            return flag ? "true" : "false"
        case .integer(let number):
            return String(number)
        case .number(let number):
            return String(number)
        case .array, .object:
            if let data = try? JSONEncoder().encode(value),
               let object = try? JSONSerialization.jsonObject(with: data),
               let pretty = try? JSONSerialization.data(
                   withJSONObject: object,
                   options: [.prettyPrinted, .sortedKeys]
               ),
               let text = String(data: pretty, encoding: .utf8) {
                return text
            }
            return ""
        }
    }
}

public struct ApprovalBatchView: Equatable, Sendable, Identifiable {
    public let dto: ToolApprovalBatchDto
    /// Top-level `messageId` of the SSE envelope, needed to resume the parked turn.
    public let messageID: String?

    public init(dto: ToolApprovalBatchDto, messageID: String? = nil) {
        self.dto = dto
        self.messageID = messageID
    }

    public var id: String { dto.requestId }
    public var requestID: String { dto.requestId }
    public var chatID: String? { dto.chatId }
    public var interruptID: String? { dto.interruptId }
    public var isBatch: Bool { dto.items.count > 1 || dto.batchSize > 1 }
    public var expiresAt: Int64? { dto.expiresAt }
    public var timeoutSeconds: Int64? { dto.timeoutSeconds }
    public var timeoutBehavior: TimeoutBehavior { dto.timeoutBehavior }
    public var displayMode: DisplayMode { dto.displayMode }

    public var items: [ApprovalItemView] {
        dto.items.map { ApprovalItemView(batchID: dto.requestId, dto: $0) }
    }

    public var requiresReviewOnLockScreen: Bool {
        displayMode == .approval || !dto.items.isEmpty
    }
}

public struct ChatApprovalRecord: Decodable, Equatable, Sendable, Identifiable {
    public let id: String
    public let actionType: String
    public let reason: String?
    public let severity: String
    public let payload: JSONValue?
    public let status: String
    public let createdAt: String
    public let chatID: String?
    public let expiresAt: String?

    enum CodingKeys: String, CodingKey {
        case id
        case actionType = "action_type"
        case reason
        case severity
        case payload
        case status
        case createdAt = "created_at"
        case chatID = "chat_id"
        case expiresAt = "expires_at"
    }

    private var payloadObject: [String: JSONValue] {
        payload?.objectValue ?? [:]
    }

    public var displayTitle: String {
        if let title = payloadObject["title"]?.stringValue, !title.isEmpty {
            return title
        }
        if let reason, !reason.isEmpty {
            return reason
        }
        return "Permission request"
    }

    public var agentName: String? {
        nonEmpty(payloadObject["agent"]?.stringValue)
    }

    public var actionKind: String? {
        nonEmpty(payloadObject["kind"]?.stringValue)
    }

    public var command: String? {
        nonEmpty(payloadObject["command"]?.stringValue)
    }

    public var workspace: String? {
        nonEmpty(payloadObject["workspace"]?.stringValue)
    }

    public var subject: String? {
        nonEmpty(payloadObject["subject"]?.stringValue)
    }

    public var paths: [String] {
        payloadObject["paths"]?.arrayValue?.compactMap(\.stringValue).filter { !$0.isEmpty } ?? []
    }

    public var detailFields: [ApprovalField] {
        var fields: [ApprovalField] = []
        if let agentName { fields.append(ApprovalField(key: "agent", text: agentName)) }
        if let actionKind { fields.append(ApprovalField(key: "kind", text: actionKind)) }
        if let command { fields.append(ApprovalField(key: "command", text: command)) }
        if !paths.isEmpty { fields.append(ApprovalField(key: "paths", text: paths.joined(separator: "\n"))) }
        if let workspace { fields.append(ApprovalField(key: "workspace", text: workspace)) }
        if let subject { fields.append(ApprovalField(key: "subject", text: subject)) }
        return fields
    }

    private func nonEmpty(_ value: String?) -> String? {
        guard let trimmed = value?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }
}

public struct ChatApprovalList: Decodable, Equatable, Sendable {
    public let approvals: [ChatApprovalRecord]
    public let desktopOnly: Int

    enum CodingKeys: String, CodingKey {
        case approvals
        case desktopOnly = "desktop_only"
    }
}

public enum ApprovalResolveOutcome: Equatable, Sendable {
    case resolved
    case alreadyResolved
}
