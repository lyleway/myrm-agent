// [INPUT] Real Python E2EE server, `HostSession` streams and host-switch lifecycle.
// [OUTPUT] XCTest coverage for incremental SSE delivery and cancellation/cleanup on switching hosts.
// [POS] Stream/host-switch integration tests split from `PythonInteropTests` to keep files under 400 lines.

import Foundation
import XCTest
@testable import MyrmMobileKit

final class PythonInteropStreamTests: XCTestCase {
    private func makeRecordingRegistry(
        transport: RecordingTransport
    ) -> (HostRegistry, MemoryCredentialStore) {
        let credentials = MemoryCredentialStore()
        let registry = HostRegistry(
            credentials: credentials,
            hostStore: MemoryHostStore(),
            transportFactory: { transport }
        )
        return (registry, credentials)
    }

    private func attachHost(
        server: PythonInteropServer,
        registry: HostRegistry,
        chatID: String = "chat-live"
    ) throws -> HostSession {
        let token = server.makePairToken(chatID: chatID, jti: "interop-\(chatID)")
        let record = try registry.addHost(pairingLink: server.pairingLink(token: token))
        return try registry.selectHost(id: record.profileID)
    }

    func testSseStreamDeliversIncrementalDecodedEvents() async throws {
        let server = try await PythonInteropServer.start()
        defer { server.stop() }
        let transport = RecordingTransport()
        let (registry, _) = makeRecordingRegistry(transport: transport)
        let session = try attachHost(server: server, registry: registry)
        let stream = try await session.openEventStream(target: "/api/v1/agents/chat/c1/attach")
        var plaintexts: [String] = []
        var timestamps: [Date] = []
        for try await event in stream {
            plaintexts.append(String(decoding: event.plaintext, as: UTF8.self))
            timestamps.append(Date())
        }
        XCTAssertEqual(plaintexts.count, 3)
        XCTAssertTrue(plaintexts[0].contains("hello"))
        XCTAssertTrue(plaintexts[1].contains("你好"))
        XCTAssertEqual(plaintexts[2], ": ping\n\n")
        XCTAssertGreaterThanOrEqual(
            timestamps[1].timeIntervalSince(timestamps[0]),
            0.15,
            "second SSE event must arrive after the server delay, not buffered until close"
        )
        XCTAssertEqual(transport.streamCount(method: "GET", pathSuffix: "/attach"), 1)
        let streamRecord = try XCTUnwrap(transport.streams.first)
        XCTAssertTrue(streamRecord.responseHeaders.value(for: "content-type")?.hasPrefix("text/event-stream") == true)
    }

    func testSseSessionUnknownRecoversReadOnce() async throws {
        let server = try await PythonInteropServer.start()
        defer { server.stop() }
        let transport = RecordingTransport()
        let (registry, _) = makeRecordingRegistry(transport: transport)
        let session = try attachHost(server: server, registry: registry)
        let initial = try await session.http.send(
            method: "GET",
            target: "/api/v1/remote-access/mobile/sessions"
        )
        XCTAssertEqual(initial.status, 200)
        transport.reset()

        let forgot = try await server.postRaw("/__test/forget_sessions")
        XCTAssertEqual(forgot, 200)
        let stream = try await session.openEventStream(target: "/api/v1/agents/chat/c1/attach")
        var plaintexts: [String] = []
        for try await event in stream {
            plaintexts.append(String(decoding: event.plaintext, as: UTF8.self))
        }
        XCTAssertEqual(plaintexts.count, 3)
        XCTAssertTrue(plaintexts[0].contains("hello"))
        XCTAssertTrue(plaintexts[1].contains("你好"))
        XCTAssertEqual(plaintexts[2], ": ping\n\n")
        XCTAssertEqual(transport.sendCount(method: "POST", pathSuffix: "/e2ee/handshake"), 1)
        XCTAssertEqual(transport.streamCount(method: "GET", pathSuffix: "/attach"), 2)
        XCTAssertEqual(transport.streams.map(\.status), [409, 200])
    }

    func testHostSwitchCancelsStreamsAndClearsApprovals() async throws {
        let serverA = try await PythonInteropServer.start()
        defer { serverA.stop() }
        let serverB = try await PythonInteropServer.start()
        defer { serverB.stop() }
        let registry = HostRegistry(
            credentials: MemoryCredentialStore(),
            hostStore: MemoryHostStore(),
            transportFactory: { URLSessionTransport() }
        )
        let recordA = try registry.addHost(
            pairingLink: serverA.pairingLink(token: serverA.makePairToken(jti: "a"))
        )
        let recordB = try registry.addHost(
            pairingLink: serverB.pairingLink(token: serverB.makePairToken(jti: "b"))
        )
        let sessionA = try registry.selectHost(id: recordA.profileID)
        let firstEvent = expectation(description: "first SSE event")
        let streamClosed = expectation(description: "stream closed")
        let consumer = Task {
            do {
                let stream = try await sessionA.openEventStream(target: "/api/v1/agents/chat/c1/attach")
                var sawFirst = false
                for try await _ in stream {
                    if !sawFirst {
                        sawFirst = true
                        firstEvent.fulfill()
                    }
                }
                streamClosed.fulfill()
            } catch {
                streamClosed.fulfill()
            }
        }
        await fulfillment(of: [firstEvent], timeout: 5)
        _ = try sessionA.approvals.ingest(eventBlock: TestFixtures.approvalEventBlock())
        XCTAssertEqual(sessionA.approvals.pendingBatches().count, 1)

        let sessionB = try registry.selectHost(id: recordB.profileID)
        XCTAssertFalse(sessionA.isActive)
        XCTAssertTrue(sessionA.approvals.pendingBatches().isEmpty)
        XCTAssertTrue(sessionB.isActive)
        await fulfillment(of: [streamClosed], timeout: 3)
        consumer.cancel()

        XCTAssertNotNil(sessionB.client.pairTokenClaims())
        let refreshed = try await sessionB.http.mobileSessions()
        XCTAssertEqual(refreshed.activeSessions.first?.chatId, "chat-live")
    }
}
