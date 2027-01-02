// [INPUT] UniFFI approval parsing/editing, `ApprovalCoordinator`, request builders and synthetic approval events.
// [OUTPUT] XCTest coverage for batch ingestion, risk flags, edit payloads, strict external decisions and resume schema.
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

    func testIngestsEveryItemOfBatchWithRiskFlagsAndMessageID() throws {
        let (coordinator, _) = try makeOfflineCoordinator()
        let batch = try XCTUnwrap(coordinator.ingest(eventBlock: TestFixtures.approvalEventBlock()))
        XCTAssertEqual(batch.requestID, "req-1")
        XCTAssertEqual(batch.chatID, "chat-1")
        XCTAssertEqual(batch.messageID, "msg-1")
        XCTAssertEqual(batch.interruptID, "int-1")
        XCTAssertTrue(batch.isBatch)
        XCTAssertEqual(batch.displayMode, .approval)
        XCTAssertEqual(batch.timeoutBehavior, .deny)
        XCTAssertEqual(batch.expiresAt, 1_900_000_000)
        XCTAssertEqual(batch.items.count, 2)
        XCTAssertEqual(batch.items.map(\.id), ["req-1_0", "req-1_1"])
        XCTAssertEqual(batch.items.map(\.index), [0, 1])
        XCTAssertEqual(batch.items[0].toolName, "files_write")
        XCTAssertEqual(batch.items[1].toolName, "shell_exec")
        XCTAssertEqual(batch.items[0].dto.actionDigest, "digest-0")
        XCTAssertNil(batch.items[1].dto.actionDigest)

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
        XCTAssertEqual(item.fields.map(\.key), ["count", "dry_run", "path"])
        XCTAssertEqual(item.fields.first { $0.key == "count" }?.text, "2")
        XCTAssertEqual(item.fields.first { $0.key == "dry_run" }?.text, "false")
        XCTAssertEqual(item.fields.first { $0.key == "path" }?.text, "/tmp/a")

        let outcome = try item.editOutcome(changedTexts: ["path": "/tmp/b"])
        XCTAssertTrue(outcome.invalidFields.isEmpty)
        let payloadJSON = try XCTUnwrap(outcome.payloadJson)
        let decoded = try JSONDecoder().decode(JSONValue.self, from: Data(payloadJSON.utf8))
        let object = try XCTUnwrap(decoded.objectValue)
        XCTAssertEqual(object["path"]?.stringValue, "/tmp/b")
        XCTAssertEqual(object["count"], .integer(2))
        XCTAssertEqual(object["dry_run"], .bool(false))
    }

    func testNothingEditedProducesNoPayload() throws {
        let (coordinator, _) = try makeOfflineCoordinator()
        let batch = try XCTUnwrap(coordinator.ingest(eventBlock: TestFixtures.approvalEventBlock()))
        let outcome = try batch.items[0].editOutcome(changedTexts: [:])
        XCTAssertNil(outcome.payloadJson)
        XCTAssertTrue(outcome.invalidFields.isEmpty)
    }

    func testInvalidEditTypeFailsClosed() throws {
        let (coordinator, _) = try makeOfflineCoordinator()
        let batch = try XCTUnwrap(coordinator.ingest(eventBlock: TestFixtures.approvalEventBlock()))
        let outcome = try batch.items[0].editOutcome(changedTexts: ["count": "two"])
        XCTAssertNil(outcome.payloadJson)
        XCTAssertEqual(outcome.invalidFields, ["count"])
        XCTAssertThrowsError(
            try AgentStreamRequestBuilder.buildToolResumePayload(
                batch: batch,
                chatID: "chat-1",
                messageID: "msg-1",
                decisions: ["req-1_0": .edit(editedArgs: .object([:]))],
                timezone: "UTC"
            )
        ) { error in
            XCTAssertEqual(error as? ApprovalToolResumeError, .missingDecisions(["req-1_1"]))
        }
        XCTAssertThrowsError(
            try AgentStreamRequestBuilder.buildToolResumePayload(
                batch: batch,
                chatID: "chat-1",
                messageID: "msg-1",
                decisions: [
                    "req-1_0": .edit(editedArgs: .string("not-an-object")),
                    "req-1_1": .reject(),
                ],
                timezone: "UTC"
            )
        ) { error in
            XCTAssertEqual(error as? ApprovalToolResumeError, .missingEditedArgs(requestID: "req-1_0"))
        }
    }

    func testToolResumePayloadMatchesLangGraphSchema() throws {
        let (coordinator, _) = try makeOfflineCoordinator()
        let batch = try XCTUnwrap(coordinator.ingest(eventBlock: TestFixtures.approvalEventBlock()))
        let editedArgs: JSONValue = .object([
            "path": .string("/tmp/b"),
            "count": .integer(2),
            "dry_run": .bool(false),
        ])
        let decisions: [String: ToolApprovalDecisionInput] = [
            "req-1_0": .edit(editedArgs: editedArgs, actionDigest: "digest-0"),
            "req-1_1": .reject(),
        ]
        let payload = try AgentStreamRequestBuilder.buildToolResumePayload(
            batch: batch,
            chatID: "chat-1",
            messageID: "msg-1",
            decisions: decisions,
            timezone: "UTC"
        )
        XCTAssertEqual(payload["query"]?.stringValue, "")
        XCTAssertEqual(payload["message_id"]?.stringValue, "msg-1")
        XCTAssertEqual(payload["chat_id"]?.stringValue, "chat-1")
        XCTAssertEqual(payload["action_mode"]?.stringValue, "agent")
        XCTAssertEqual(payload["timezone"]?.stringValue, "UTC")
        let resumeValue = try XCTUnwrap(payload["resume_value"]?.objectValue)
        XCTAssertEqual(resumeValue["interruptId"]?.stringValue, "int-1")
        let decisionValues = try XCTUnwrap(resumeValue["decisions"]?.arrayValue)
        XCTAssertEqual(decisionValues.count, 2)
        let first = try XCTUnwrap(decisionValues[0].objectValue)
        XCTAssertEqual(first["type"]?.stringValue, "edit")
        XCTAssertEqual(first["args"]?.objectValue?["path"]?.stringValue, "/tmp/b")
        XCTAssertEqual(first["action_digest"]?.stringValue, "digest-0")
        XCTAssertEqual(first["actionDigest"]?.stringValue, "digest-0")
        let firstExtensions = try XCTUnwrap(first["extensions"]?.objectValue)
        XCTAssertEqual(firstExtensions["allowAlways"], .bool(false))
        XCTAssertEqual(firstExtensions["actionDigest"]?.stringValue, "digest-0")
        let second = try XCTUnwrap(decisionValues[1].objectValue)
        XCTAssertEqual(second["type"]?.stringValue, "reject")
        XCTAssertEqual(second["extensions"]?.objectValue?["allowAlways"], .bool(false))
        XCTAssertNil(second["action_digest"])

        let encoded = try JSONEncoder().encode(payload)
        let decoded = try JSONDecoder().decode(JSONValue.self, from: encoded)
        XCTAssertEqual(decoded.objectValue?["resume_value"], payload["resume_value"])
    }

    func testApproveDecisionCarriesActionDigest() throws {
        let (coordinator, _) = try makeOfflineCoordinator()
        let batch = try XCTUnwrap(coordinator.ingest(eventBlock: TestFixtures.approvalEventBlock()))
        let payload = try AgentStreamRequestBuilder.buildToolResumePayload(
            batch: batch,
            chatID: "chat-1",
            messageID: "msg-1",
            decisions: [
                "req-1_0": .approve(),
                "req-1_1": .approve(),
            ],
            timezone: "UTC"
        )
        let decisionValues = try XCTUnwrap(payload["resume_value"]?.objectValue?["decisions"]?.arrayValue)
        let first = try XCTUnwrap(decisionValues[0].objectValue)
        XCTAssertEqual(first["type"]?.stringValue, "approve")
        XCTAssertEqual(first["action_digest"]?.stringValue, "digest-0")
        XCTAssertEqual(first["extensions"]?.objectValue?["action_digest"]?.stringValue, "digest-0")
        let second = try XCTUnwrap(decisionValues[1].objectValue)
        XCTAssertNil(second["action_digest"])
    }

    func testExternalDecisionBodyIsStrictAndRecordDecodesDetails() throws {
        XCTAssertEqual(
            AgentStreamRequestBuilder.buildExternalDecisionPayload(decision: .approve),
            ["decision": .string("approve")]
        )
        XCTAssertEqual(
            AgentStreamRequestBuilder.buildExternalDecisionPayload(decision: .deny),
            ["decision": .string("deny")]
        )
        let json = """
        {"approvals":[{"id":"ap-1","action_type":"external_agent_permission","reason":"Agent: run","severity":"high","payload":{"agent":"claude","kind":"execute","command":"rm -rf build","paths":["/tmp/x"],"workspace":"/tmp","subject":"Clean"},"status":"PENDING","created_at":"2027-01-01T00:00:00Z","chat_id":"chat-1","expires_at":null}],"desktop_only":2}
        """
        let list = try JSONDecoder().decode(ChatApprovalList.self, from: Data(json.utf8))
        XCTAssertEqual(list.desktopOnly, 2)
        let record = try XCTUnwrap(list.approvals.first)
        XCTAssertEqual(record.id, "ap-1")
        XCTAssertEqual(record.actionType, "external_agent_permission")
        XCTAssertEqual(record.displayTitle, "Agent: run")
        XCTAssertEqual(record.agentName, "claude")
        XCTAssertEqual(record.actionKind, "execute")
        XCTAssertEqual(record.command, "rm -rf build")
        XCTAssertEqual(record.paths, ["/tmp/x"])
        XCTAssertEqual(record.detailFields.map(\.key), ["agent", "kind", "command", "paths", "workspace", "subject"])
    }

    func testStoreAndClearResetPendingState() throws {
        let (coordinator, _) = try makeOfflineCoordinator()
        let batch = try XCTUnwrap(coordinator.ingest(eventBlock: TestFixtures.approvalEventBlock()))
        coordinator.remove(requestID: batch.requestID)
        let stored = coordinator.store(batch.dto, messageID: "msg-2")
        XCTAssertEqual(stored.messageID, "msg-2")
        XCTAssertEqual(coordinator.batch(id: stored.requestID), stored)
        coordinator.clear()
        XCTAssertTrue(coordinator.pendingBatches().isEmpty)
        XCTAssertNil(coordinator.batch(id: stored.requestID))
    }
}
