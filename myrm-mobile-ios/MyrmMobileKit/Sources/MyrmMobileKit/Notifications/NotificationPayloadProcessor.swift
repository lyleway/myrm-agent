// [INPUT] APNs userInfo JSON (serialized to `Data` by the host) and device lock context.
// [OUTPUT] `NotificationDecision`, `NotificationPayloadProcessor`, `NotificationRedactor`.
// [POS] Pure notification policy: size ceiling, secret redaction and lock-screen review-required decisions.

import Foundation

public enum NotificationKind: String, Codable, Sendable, Equatable {
    case approvalRequest = "approval_request"
    case turnComplete = "turn_complete"
    case message
    case unknown
}

public enum NotificationPayloadError: Error, LocalizedError, Equatable {
    case payloadTooLarge(limit: Int)
    case invalidPayload
    case emptyPayload

    public var errorDescription: String? {
        switch self {
        case .payloadTooLarge(let limit):
            return "Notification payload exceeds the \(limit)-byte extension budget."
        case .invalidPayload:
            return "Notification payload is not valid JSON."
        case .emptyPayload:
            return "Notification payload is empty."
        }
    }
}

public struct NotificationContext: Equatable, Sendable {
    public let isDeviceLocked: Bool
    public let allowsDirectApproval: Bool

    public init(isDeviceLocked: Bool, allowsDirectApproval: Bool = false) {
        self.isDeviceLocked = isDeviceLocked
        self.allowsDirectApproval = allowsDirectApproval
    }
}

public enum NotificationDisposition: String, Equatable, Sendable {
    /// The phone must show/review the approval; no automatic decision is ever taken.
    case reviewRequired
    case informational
}

public struct NotificationDecision: Equatable, Sendable {
    public let title: String
    public let body: String
    public let kind: NotificationKind
    public let chatID: String?
    public let approvalID: String?
    public let disposition: NotificationDisposition
    public let requiresUnlockToAct: Bool
    public let allowsDirectApproval: Bool
    public let canAutoApprove: Bool
    public let redactedTitle: Bool
    public let redactedBody: Bool

    public init(
        title: String,
        body: String,
        kind: NotificationKind,
        chatID: String?,
        approvalID: String?,
        disposition: NotificationDisposition,
        requiresUnlockToAct: Bool,
        allowsDirectApproval: Bool,
        canAutoApprove: Bool,
        redactedTitle: Bool,
        redactedBody: Bool
    ) {
        self.title = title
        self.body = body
        self.kind = kind
        self.chatID = chatID
        self.approvalID = approvalID
        self.disposition = disposition
        self.requiresUnlockToAct = requiresUnlockToAct
        self.allowsDirectApproval = allowsDirectApproval
        self.canAutoApprove = canAutoApprove
        self.redactedTitle = redactedTitle
        self.redactedBody = redactedBody
    }
}

public enum NotificationRedactor {
    private struct Pattern {
        let regex: NSRegularExpression
        let replacement: String
    }

    private static let patterns: [Pattern] = {
        let specs: [(String, String)] = [
            ("(?i)\\b(pair|e2ee|token|access_token|desktop_public_key)=([^\\s&#]+)", "$1=[redacted]"),
            ("(?i)\\bBearer\\s+[A-Za-z0-9._~+/=-]+", "Bearer [redacted]"),
            ("\\bmyrm-mobile-core:[A-Za-z0-9_\\-:]+", "[redacted]"),
            ("[A-Za-z0-9_\\-]{32,}={0,2}", "[redacted]"),
        ]
        return specs.compactMap { pattern, replacement in
            guard let regex = try? NSRegularExpression(pattern: pattern) else { return nil }
            return Pattern(regex: regex, replacement: replacement)
        }
    }()

    public static func sanitize(_ text: String) -> (text: String, redacted: Bool) {
        var current = text
        var changed = false
        for pattern in patterns {
            let range = NSRange(current.startIndex..<current.endIndex, in: current)
            let next = pattern.regex.stringByReplacingMatches(
                in: current,
                options: [],
                range: range,
                withTemplate: pattern.replacement
            )
            if next != current {
                changed = true
                current = next
            }
        }
        let cleaned = current
            .components(separatedBy: .controlCharacters)
            .joined(separator: " ")
            .split(whereSeparator: { $0.isWhitespace })
            .joined(separator: " ")
        return (cleaned, changed)
    }
}

public struct NotificationPayloadProcessor: Sendable {
    /// Default memory ceiling for the notification extension (~24 MB); oversized payloads are rejected before parsing.
    public static let defaultMaxPayloadBytes = 24 * 1024 * 1024
    public static let maxTitleCharacters = 120
    public static let maxBodyCharacters = 320

    private let maxPayloadBytes: Int

    public init(maxPayloadBytes: Int = NotificationPayloadProcessor.defaultMaxPayloadBytes) {
        self.maxPayloadBytes = maxPayloadBytes
    }

    public func process(
        rawPayload: Data,
        context: NotificationContext
    ) throws -> NotificationDecision {
        guard !rawPayload.isEmpty else {
            throw NotificationPayloadError.emptyPayload
        }
        guard rawPayload.count <= maxPayloadBytes else {
            throw NotificationPayloadError.payloadTooLarge(limit: maxPayloadBytes)
        }
        let envelope: PayloadEnvelope
        do {
            envelope = try JSONDecoder().decode(PayloadEnvelope.self, from: rawPayload)
        } catch {
            throw NotificationPayloadError.invalidPayload
        }
        let custom = envelope.myrm
        let alert = envelope.aps?.alert
        let kind = Self.resolveKind(custom: custom)
        let approvalID = Self.clean(custom?.approvalID ?? custom?.approvalId)
        let chatID = Self.clean(custom?.chatID ?? custom?.chatId)

        let rawTitle = custom?.title ?? alert?.title ?? Self.defaultTitle(for: kind)
        let rawBody = custom?.body ?? alert?.body ?? ""
        let title = NotificationRedactor.sanitize(rawTitle)
        let body = NotificationRedactor.sanitize(rawBody)

        let isApproval = kind == .approvalRequest
        let locked = context.isDeviceLocked
        let requiresUnlock = isApproval && locked
        let allowsDirect = isApproval && !locked && context.allowsDirectApproval

        return NotificationDecision(
            title: Self.truncate(title.text, limit: Self.maxTitleCharacters),
            body: Self.truncate(body.text, limit: Self.maxBodyCharacters),
            kind: kind,
            chatID: chatID,
            approvalID: approvalID,
            disposition: isApproval ? .reviewRequired : .informational,
            requiresUnlockToAct: requiresUnlock,
            allowsDirectApproval: allowsDirect,
            canAutoApprove: false,
            redactedTitle: title.redacted,
            redactedBody: body.redacted
        )
    }

    private static func resolveKind(custom: CustomPayload?) -> NotificationKind {
        guard let raw = custom?.kind?.lowercased() else {
            if custom?.approvalID != nil || custom?.approvalId != nil {
                return .approvalRequest
            }
            return .unknown
        }
        switch raw {
        case "approval_request", "approval", "tool_approval_request":
            return .approvalRequest
        case "turn_complete", "turn-complete", "turn_finished":
            return .turnComplete
        case "message", "chat_message":
            return .message
        default:
            return .unknown
        }
    }

    private static func defaultTitle(for kind: NotificationKind) -> String {
        switch kind {
        case .approvalRequest:
            return "Approval needed"
        case .turnComplete:
            return "Turn finished"
        case .message:
            return "New message"
        case .unknown:
            return "Myrm"
        }
    }

    private static func clean(_ value: String?) -> String? {
        guard let trimmed = value?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }

    private static func truncate(_ text: String, limit: Int) -> String {
        guard text.count > limit else { return text }
        return String(text.prefix(limit)) + "…"
    }
}

private struct PayloadEnvelope: Decodable {
    let aps: APS?
    let myrm: CustomPayload?
}

private struct APS: Decodable {
    let alert: Alert?

    private enum CodingKeys: String, CodingKey {
        case alert
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        if let object = try? container.decode(Alert.self, forKey: .alert) {
            alert = object
        } else if let text = try? container.decode(String.self, forKey: .alert) {
            alert = Alert(title: nil, body: text)
        } else {
            alert = nil
        }
    }
}

private struct Alert: Decodable {
    let title: String?
    let body: String?
}

private struct CustomPayload: Decodable {
    let kind: String?
    let chatID: String?
    let chatId: String?
    let approvalID: String?
    let approvalId: String?
    let title: String?
    let body: String?
}
