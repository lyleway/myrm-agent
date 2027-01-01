// [INPUT] `NotificationPayloadProcessor`, `NotificationRedactor` and synthetic APNs payloads.
// [OUTPUT] XCTest coverage for the size ceiling, secret redaction and lock-screen review policy.
// [POS] Pure unit tests; notifications never auto-approve and never echo secret material.

import Foundation
import XCTest
@testable import MyrmMobileKit

final class NotificationPayloadProcessorTests: XCTestCase {
    private func data(_ object: JSONValue) -> Data {
        (try? JSONEncoder().encode(object)) ?? Data()
    }

    private func approvalPayload(
        title: String = "Permission requested",
        body: String = "Open Myrm to review"
    ) -> Data {
        data(.object([
            "aps": .object([
                "alert": .object([
                    "title": .string(title),
                    "body": .string(body),
                ]),
            ]),
            "myrm": .object([
                "kind": .string("approval_request"),
                "chatId": .string("chat-1"),
                "approvalId": .string("appr-9"),
                "title": .string(title),
                "body": .string(body),
            ]),
        ]))
    }

    func testOversizedPayloadIsRejectedBeforeParsing() {
        let processor = NotificationPayloadProcessor(maxPayloadBytes: 32)
        let payload = Data(repeating: 0x41, count: 64)
        XCTAssertThrowsError(try processor.process(
            rawPayload: payload,
            context: NotificationContext(isDeviceLocked: true)
        )) { error in
            XCTAssertEqual(error as? NotificationPayloadError, .payloadTooLarge(limit: 32))
        }
    }

    func testEmptyAndMalformedPayloadsFailClosed() {
        let processor = NotificationPayloadProcessor()
        XCTAssertThrowsError(try processor.process(
            rawPayload: Data(),
            context: NotificationContext(isDeviceLocked: false)
        )) { error in
            XCTAssertEqual(error as? NotificationPayloadError, .emptyPayload)
        }
        XCTAssertThrowsError(try processor.process(
            rawPayload: Data("not json".utf8),
            context: NotificationContext(isDeviceLocked: false)
        )) { error in
            XCTAssertEqual(error as? NotificationPayloadError, .invalidPayload)
        }
    }

    func testSecretsAreRedactedFromTitleAndBody() throws {
        let processor = NotificationPayloadProcessor()
        let title = "pair=abc123 e2ee=DESKTOPKEY"
        let body = "Authorization Bearer super.secret.token myrm-mobile-core:host-1:pair_token"
        let decision = try processor.process(
            rawPayload: approvalPayload(title: title, body: body),
            context: NotificationContext(isDeviceLocked: true)
        )
        XCTAssertTrue(decision.redactedTitle)
        XCTAssertTrue(decision.redactedBody)
        XCTAssertFalse(decision.title.contains("abc123"))
        XCTAssertFalse(decision.title.contains("DESKTOPKEY"))
        XCTAssertFalse(decision.body.contains("super.secret.token"))
        XCTAssertFalse(decision.body.contains("myrm-mobile-core:host-1:pair_token"))
        XCTAssertTrue(decision.title.contains("[redacted]"))
        XCTAssertTrue(decision.body.contains("[redacted]"))
    }

    func testLongOpaqueTokensAreRedacted() throws {
        let processor = NotificationPayloadProcessor()
        let opaque = String(repeating: "A", count: 48)
        let decision = try processor.process(
            rawPayload: approvalPayload(title: "Notice", body: "token \(opaque)"),
            context: NotificationContext(isDeviceLocked: false)
        )
        XCTAssertFalse(decision.body.contains(opaque))
        XCTAssertTrue(decision.body.contains("[redacted]"))
        XCTAssertTrue(decision.redactedBody)
    }

    func testLockScreenApprovalRequiresReviewAndNeverAutoApproves() throws {
        let processor = NotificationPayloadProcessor()
        let decision = try processor.process(
            rawPayload: approvalPayload(),
            context: NotificationContext(isDeviceLocked: true, allowsDirectApproval: true)
        )
        XCTAssertEqual(decision.kind, .approvalRequest)
        XCTAssertEqual(decision.disposition, .reviewRequired)
        XCTAssertTrue(decision.requiresUnlockToAct)
        XCTAssertFalse(decision.allowsDirectApproval)
        XCTAssertFalse(decision.canAutoApprove)
        XCTAssertEqual(decision.chatID, "chat-1")
        XCTAssertEqual(decision.approvalID, "appr-9")
    }

    func testUnlockedApprovalStillNeedsExplicitReview() throws {
        let processor = NotificationPayloadProcessor()
        let decision = try processor.process(
            rawPayload: approvalPayload(),
            context: NotificationContext(isDeviceLocked: false, allowsDirectApproval: true)
        )
        XCTAssertEqual(decision.disposition, .reviewRequired)
        XCTAssertFalse(decision.requiresUnlockToAct)
        XCTAssertTrue(decision.allowsDirectApproval)
        XCTAssertFalse(decision.canAutoApprove)
    }

    func testInformationalNotificationIsNotAnApproval() throws {
        let payload = data(.object([
            "aps": .object(["alert": .string("Turn complete")]),
            "myrm": .object(["kind": .string("turn_complete"), "chatId": .string("chat-2")]),
        ]))
        let decision = try NotificationPayloadProcessor().process(
            rawPayload: payload,
            context: NotificationContext(isDeviceLocked: true, allowsDirectApproval: true)
        )
        XCTAssertEqual(decision.kind, .turnComplete)
        XCTAssertEqual(decision.disposition, .informational)
        XCTAssertFalse(decision.requiresUnlockToAct)
        XCTAssertFalse(decision.allowsDirectApproval)
        XCTAssertFalse(decision.canAutoApprove)
        XCTAssertEqual(decision.title, "Turn finished")
        XCTAssertEqual(decision.body, "Turn complete")
    }

    func testLongTextIsTruncated() throws {
        let longTitle = String(repeating: "word ", count: 60)
        let longBody = String(repeating: "body ", count: 120)
        let decision = try NotificationPayloadProcessor().process(
            rawPayload: approvalPayload(title: longTitle, body: longBody),
            context: NotificationContext(isDeviceLocked: true)
        )
        XCTAssertLessThanOrEqual(decision.title.count, NotificationPayloadProcessor.maxTitleCharacters + 1)
        XCTAssertLessThanOrEqual(decision.body.count, NotificationPayloadProcessor.maxBodyCharacters + 1)
        XCTAssertTrue(decision.title.hasSuffix("…"))
        XCTAssertTrue(decision.body.hasSuffix("…"))
    }
}
