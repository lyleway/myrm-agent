// [INPUT] APNs notification requests and `NotificationPayloadProcessor`.
// [OUTPUT] `NotificationService` notification service extension with sanitized lock-screen-safe content.
// [POS] Notification Service Extension; rejects oversized payloads, redacts secrets and never auto-approves.

import Foundation
import UserNotifications
import MyrmMobileKit

final class NotificationService: UNNotificationServiceExtension {
    private static let approvalCategory = "MYRM_APPROVAL"
    private static let generalCategory = "MYRM_GENERAL"

    private var contentHandler: ((UNNotificationContent) -> Void)?
    private var bestAttemptContent: UNMutableNotificationContent?
    private let processor = NotificationPayloadProcessor()

    override func didReceive(
        _ request: UNNotificationRequest,
        withContentHandler contentHandler: @escaping (UNNotificationContent) -> Void
    ) {
        self.contentHandler = contentHandler
        let content = (request.content.mutableCopy() as? UNMutableNotificationContent)
            ?? UNMutableNotificationContent()
        bestAttemptContent = content

        // Extensions cannot reliably observe unlock state; treat every delivery as lock-screen review-only.
        let context = NotificationContext(isDeviceLocked: true, allowsDirectApproval: false)
        do {
            let payloadData = try Self.serialize(userInfo: request.content.userInfo)
            let decision = try processor.process(rawPayload: payloadData, context: context)
            content.title = decision.title
            content.subtitle = ""
            content.body = decision.body
            content.attachments = []
            content.summaryArgument = ""
            content.summaryArgumentCount = 0
            content.categoryIdentifier = decision.kind == .approvalRequest
                ? Self.approvalCategory
                : Self.generalCategory
            content.threadIdentifier = decision.chatID ?? "myrm"
            var sanitized: [String: String] = [
                "kind": decision.kind.rawValue,
                "requiresUnlock": decision.requiresUnlockToAct ? "true" : "false",
            ]
            if let chatID = decision.chatID {
                sanitized["chatId"] = chatID
            }
            if let approvalID = decision.approvalID {
                sanitized["approvalId"] = approvalID
            }
            content.userInfo = Self.bridge(sanitized)
            deliver(content)
        } catch {
            // Never let the original payload through after an oversized or malformed delivery.
            let fallback = UNMutableNotificationContent()
            fallback.title = "Myrm"
            fallback.subtitle = ""
            fallback.body = "Open Myrm to review the update."
            fallback.attachments = []
            fallback.summaryArgument = ""
            fallback.summaryArgumentCount = 0
            fallback.threadIdentifier = "myrm"
            fallback.categoryIdentifier = Self.generalCategory
            fallback.userInfo = Self.bridge(["kind": "unknown", "requiresUnlock": "true"])
            deliver(fallback)
        }
    }

    override func serviceExtensionTimeWillExpire() {
        guard contentHandler != nil else { return }
        let fallback = bestAttemptContent ?? UNMutableNotificationContent()
        fallback.title = "Myrm"
        fallback.subtitle = ""
        fallback.body = "Open Myrm to review the update."
        fallback.attachments = []
        fallback.summaryArgument = ""
        fallback.summaryArgumentCount = 0
        fallback.threadIdentifier = "myrm"
        fallback.categoryIdentifier = Self.generalCategory
        fallback.userInfo = Self.bridge(["kind": "unknown", "requiresUnlock": "true"])
        deliver(fallback)
    }

    private func deliver(_ content: UNNotificationContent) {
        guard let handler = contentHandler else { return }
        contentHandler = nil
        handler(content)
    }

    private static func serialize(userInfo: [AnyHashable: Any]) throws -> Data {
        guard JSONSerialization.isValidJSONObject(userInfo) else {
            throw NotificationPayloadError.invalidPayload
        }
        return try JSONSerialization.data(withJSONObject: userInfo)
    }

    private static func bridge(_ values: [String: String]) -> [AnyHashable: Any] {
        var bridged: [AnyHashable: Any] = [:]
        for (key, value) in values {
            bridged[AnyHashable(key)] = value
        }
        return bridged
    }
}
