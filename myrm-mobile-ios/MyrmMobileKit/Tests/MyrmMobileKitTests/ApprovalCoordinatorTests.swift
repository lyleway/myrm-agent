// [INPUT] UniFFI approval parsing/editing, `ApprovalCoordinator` and synthetic `tool_approval_request` events.
// [OUTPUT] XCTest coverage for full batch ingestion, risk flags, edit-then-approve payloads and invalid-field refusal.
// [POS] Pure unit tests against the shared Rust core; network paths are observed with an offline transport.

import Foundation
import XCTest
@testable import MyrmMobileKit

final class ApprovalCoordinatorTests: XCTestCase {
    private func makeOfflineCoordinator() throws -> (ApprovalCoordinator, FailingTransport) {
        let client = try MobileClient(
            profile: TestFixtures.hostProfile(),
            credentials: MemoryCredentialStore()
        )
        let transport = FailingTransport()
        let http = SealedHTTPClient(client: client, transport: transport)
        return (ApprovalCoordinator(http: http), transport)
    }

    func testIngestsEveryItemOfBatchWithRiskFlags() throws {
        let (coordinator, _) = try makeOfflineCoordinator()
        let batch = try XCTUnwrap(coordinator.ingest(eventBlock: TestFixtures.approvalEventBlock()))
        XCTAssertEqual(batch.requestID, "req-1")
        XCTAssertEqual(batch.chatID, "chat-1")
        XCTAssertTrue(batch.isBatch)
        XCTAssertEqual(batch.displayMode, .approval)
        XCTAssertEqual(batch.timeoutBehavior, .deny)
        XCTAssertEqual(batch.expiresAt, 1_900_000_000)
        XCTAssertEqual(batch.items.count, 2)
        XCTAssertEqual(batch.items.map(\.id), ["req-1_0", "req-1_1"])
        XCTAssertEqual(batch.items.map(\.index), [0, 1])
        XCTAssertEqual(batch.items[0].toolName, "files_write")
        XCTAssertEqual(batch.items[1].toolName, "shell_exec")

        let first = batch.items[0]
        XCTAssertTrue(first.riskFlags.contains(.spend))
        XCTAssertTrue(first.riskFlags.contains(.irreversibleDestructive))
        XCTAssertTrue(first.riskFlags.contains(.heldForPerson))
        XCTAssertEqual(first.spendSummary, "12 USD")
        XCTAssertTrue(first.allowsApprove)
        XCTAssertTrue(first.allowsDeny)

        let second = batch.items[1]
        XCTAssertTrue(second.riskFlags.contains(.smartDenied))
        XCTAssertTrue(second.riskFlags.contains(.requiresDualInsurance))
        XCTAssertTrue(second.riskFlags.contains(.domainApproval))
        XCTAssertTrue(second.riskFlags.contains(.sociallyIrreversible))
        XCTAssertFalse(second.allowsApprove)
        XCTAssertTrue(second.allowsDeny)

        XCTAssertEqual(coordinator.pendingBatches().count, 1)
        XCTAssertEqual(coordinator.pendingItems().count, 2)
        coordinator.remove(requestID: "req-1")
        XCTAssertTrue(coordinator.pendingBatches().isEmpty)
    }

    func testNonApprovalEventIsIgnored() throws {
        let (coordinator, _) = try makeOfflineCoordinator()
        XCTAssertNil(try coordinator.ingest(eventBlock: "data: {\"type\":\"text\",\"data\":\"hello\"}\n\n"))
        XCTAssertTrue(coordinator.pendingBatches().isEmpty)
    }

    func testFieldsAreEditableAndChangedPayloadComesFromRustCore() throws {
        let (coordinator, _) = try makeOfflineCoordinator()
        let batch = try XCTUnwrap(coordinator.ingest(eventBlock: TestFixtures.approvalEventBlock()))
        let item = batch.items[0]
        let fieldKeys = item.fields.map(\.key)
        XCTAssertEqual(fieldKeys, ["count", "dry_run", "path"])
        XCTAssertEqual(item.fields.first { $0.key == "count" }?.text, "2")
        XCTAssertEqual(item.fields.first { $0.key == "dry_run" }?.text, "false")
        XCTAssertEqual(item.fields.first { $0.key == "path" }?.text, "/tmp/a")

        let outcome = try item.editOutcome(changedTexts: ["path": "/tmp/b"])
        XCTAssertTrue(outcome.invalidFields.isEmpty)
        let payloadJSON = try XCTUnwrap(outcome.payloadJson)
        let decoded = try JSONDecoder().decode(JSONValue.self, from: Data(payloadJSON.utf8))
        let object = try XCTUnwrap(decoded.objectValue)
        XCTAssertEqual(object["path"]?.stringValue, "/tmp/b")
        if case .integer(let count) = object["count"] {
            XCTAssertEqual(count, 2)
        } else {
            XCTFail("count retains integer type")
        }
        if case .bool(let flag) = object["dry_run"] {
            XCTAssertFalse(flag)
        } else {
            XCTFail("dry_run retains boolean type")
        }
    }

    func testNothingEditedProducesNoPayload() throws {
        let (coordinator, _) = try makeOfflineCoordinator()
        let batch = try XCTUnwrap(coordinator.ingest(eventBlock: TestFixtures.approvalEventBlock()))
        let item = batch.items[0]
        let outcome = try item.editOutcome(changedTexts: [:])
        XCTAssertNil(outcome.payloadJson)
        XCTAssertTrue(outcome.invalidFields.isEmpty)
    }

    func testInvalidEditTypeFailsClosedBeforeNetwork() async throws {
        let (coordinator, transport) = try makeOfflineCoordinator()
        let batch = try XCTUnwrap(coordinator.ingest(eventBlock: TestFixtures.approvalEventBlock()))
        let item = batch.items[0]

        let outcome = try item.editOutcome(changedTexts: ["count": "two"])
        XCTAssertNil(outcome.payloadJson)
        XCTAssertEqual(outcome.invalidFields, ["count"])

        do {
            _ = try await coordinator.approveWithEdits(
                chatID: "chat-1",
                item: item,
                changedTexts: ["count": "two"]
            )
            XCTFail("invalid edited fields must be rejected")
        } catch let error as ApprovalEditError {
            XCTAssertEqual(error, .invalidFields(["count"]))
        }
        XCTAssertEqual(transport.calls, 0)
    }

    func testStoreAndClearResetPendingState() throws {
        let (coordinator, _) = try makeOfflineCoordinator()
        let batch = try XCTUnwrap(coordinator.ingest(eventBlock: TestFixtures.approvalEventBlock()))
        XCTAssertEqual(coordinator.batch(id: batch.requestID), batch)
        coordinator.clear()
        XCTAssertTrue(coordinator.pendingBatches().isEmpty)
        XCTAssertNil(coordinator.batch(id: batch.requestID))
    }
}
