// [INPUT] Real Python E2EE interop server and the Swift `MyrmMobileKit` stack over loopback HTTP.
// [OUTPUT] XCTest end-to-end coverage for handshake single-flight, sealed GET/POST, SSE, 409 recovery and host switching.
// [POS] Cross-language integration tests; require `MYRM_MOBILE_PYTHON` or a server venv with interop dependencies.

import Foundation
import XCTest
@testable import MyrmMobileKit

final class PythonInteropTests: XCTestCase {
    private func attachHost(
        server: PythonInteropServer,
        registry: HostRegistry,
        transport: HTTPTransport,
        chatID: String = "chat-live"
    ) throws -> HostSession {
        let token = server.makePairToken(chatID: chatID, jti: "interop-\(chatID)")
        let record = try registry.addHost(pairingLink: server.pairingLink(token: token))
        return try registry.selectHost(id: record.profileID)
    }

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

    func testConcurrentFirstRequestsShareSingleHandshake() async throws {
        let server = try await PythonInteropServer.start()
        defer { server.stop() }
        let transport = RecordingTransport(handshakeDelay: 0.05)
        let (registry, _) = makeRecordingRegistry(transport: transport)
        let session = try attachHost(server: server, registry: registry, transport: transport)

        let responses = try await withThrowingTaskGroup(of: UInt16.self) { group in
            for _ in 0..<8 {
                group.addTask {
                    let response = try await session.http.send(
                        method: "GET",
                        target: "/api/v1/remote-access/mobile/sessions"
                    )
                    return response.status
                }
            }
            var statuses: [UInt16] = []
            for try await status in group {
                statuses.append(status)
            }
            return statuses
        }
        XCTAssertEqual(responses.count, 8)
        XCTAssertTrue(responses.allSatisfy { $0 == 200 })
        XCTAssertEqual(transport.sendCount(method: "POST", pathSuffix: "/e2ee/handshake"), 1)
        XCTAssertEqual(transport.maxConcurrentHandshakes, 1)

        let sessions = try await session.http.mobileSessions()
        XCTAssertEqual(sessions.activeSessions.first?.chatId, "chat-live")
        XCTAssertEqual(transport.sendCount(method: "POST", pathSuffix: "/e2ee/handshake"), 1)
    }

    func testHandshakeTicketLeaderAndFollowerShareAttempt() async throws {
        let server = try await PythonInteropServer.start()
        defer { server.stop() }
        let client = try MobileClient(
            profile: HostProfile(
                profileId: "raw-interop",
                baseUrl: server.baseURL,
                channel: .lan,
                relayDeviceId: nil,
                registeredProjects: []
            ),
            credentials: MemoryCredentialStore()
        )
        let token = server.makePairToken()
        _ = try client.adoptPairingLink(link: server.pairingLink(token: token))

        let leader = try client.beginHandshake()
        let follower = try client.beginHandshake()
        XCTAssertTrue(leader.isLeader())
        XCTAssertFalse(follower.isLeader())
        XCTAssertEqual(leader.attemptId(), follower.attemptId())

        let spec = try leader.attempt().request()
        let response = try await URLSessionTransport().send(spec)
        XCTAssertEqual(response.status, 200)
        let state = try leader.attempt().complete(response: response)
        XCTAssertTrue(state.established)
        XCTAssertEqual(state.generation, 1)
        XCTAssertThrowsError(try follower.attempt().complete(response: response)) { error in
            guard case CoreError.HandshakeAlreadyConsumed = error else {
                XCTFail("expected HandshakeAlreadyConsumed, got \(error)")
                return
            }
        }
    }

    func testSealedGetPostUnicodeWireSecrecyAndPolicies() async throws {
        let server = try await PythonInteropServer.start()
        defer { server.stop() }
        let transport = RecordingTransport()
        let (registry, _) = makeRecordingRegistry(transport: transport)
        let session = try attachHost(server: server, registry: registry, transport: transport)

        let sessions = try await session.http.send(
            method: "GET",
            target: "/api/v1/remote-access/mobile/sessions"
        )
        XCTAssertEqual(sessions.status, 200)
        XCTAssertEqual(sessions.kind, .json)
        let parsed = try sessions.mobileSessions()
        XCTAssertEqual(parsed.activeSessions.first?.chatId, "chat-live")
        let sessionsRecord = try XCTUnwrap(transport.sends.last { $0.url.contains("/mobile/sessions") })
        XCTAssertEqual(sessionsRecord.responseHeaders.value(for: "content-type"), "application/e2ee+json")
        let sessionsWire = String(decoding: sessionsRecord.responseBody ?? Data(), as: UTF8.self)
        XCTAssertFalse(sessionsWire.contains("activeSessions"))
        XCTAssertFalse(sessionsWire.contains("chat-live"))

        let payload = try JSONEncoder().encode(JSONValue.object([
            "message": .string("hello"),
            "count": .integer(2),
        ]))
        let echo = try await session.http.send(
            method: "POST",
            target: "/api/v1/echo",
            body: payload,
            headers: [HttpHeader(name: "Content-Type", value: "application/json")]
        )
        XCTAssertEqual(echo.status, 200)
        let echoJSON = try JSONDecoder().decode(JSONValue.self, from: echo.body)
        let data = try XCTUnwrap(echoJSON.objectValue?["data"]?.objectValue)
        XCTAssertEqual(data["received"]?.objectValue?["message"]?.stringValue, "hello")
        let echoRecord = try XCTUnwrap(transport.sends.last { $0.url.contains("/api/v1/echo") })
        XCTAssertEqual(echoRecord.requestHeaders.value(for: "Content-Type"), "application/e2ee+json")
        XCTAssertNotNil(echoRecord.requestHeaders.value(for: "X-E2EE-Session"))
        let pairHeader = try XCTUnwrap(echoRecord.requestHeaders.value(for: "X-E2EE-Pair-Token"))
        XCTAssertFalse(pairHeader.isEmpty)
        XCTAssertFalse(pairHeader.contains("."))
        let requestWire = String(decoding: echoRecord.requestBody ?? Data(), as: UTF8.self)
        let responseWire = String(decoding: echoRecord.responseBody ?? Data(), as: UTF8.self)
        XCTAssertFalse(requestWire.contains("hello"))
        XCTAssertFalse(responseWire.contains("hello"))
        XCTAssertFalse(responseWire.contains("pairToken"))

        let unicode = try await session.http.send(
            method: "GET",
            target: "/api/v1/chats/%E4%BD%A0%E5%A5%BD/echo"
        )
        XCTAssertEqual(unicode.status, 200)
        let unicodeJSON = try JSONDecoder().decode(JSONValue.self, from: unicode.body)
        XCTAssertEqual(unicodeJSON.objectValue?["data"]?.objectValue?["name"]?.stringValue, "你好")

        let turn = try await session.http.turnState(chatID: "c1")
        XCTAssertTrue(turn.running)
        XCTAssertFalse(turn.awaitingApproval)

        let conflict = try await session.http.send(
            method: "POST",
            target: "/api/v1/conflict",
            body: Data("{}".utf8),
            headers: [HttpHeader(name: "Content-Type", value: "application/json")]
        )
        XCTAssertEqual(conflict.status, 409)
        XCTAssertEqual(transport.sendCount(method: "POST", pathSuffix: "/api/v1/conflict"), 1)

        do {
            _ = try await session.http.send(method: "POST", target: "/api/v1/redirect-post")
            XCTFail("write redirect must be rejected")
        } catch let error as SealedClientError {
            guard case .core(.RedirectForbidden(let status)) = error else {
                XCTFail("expected RedirectForbidden, got \(error)")
                return
            }
            XCTAssertEqual(status, 307)
        }
    }

    func testReadRetriesOnceOnTimeoutButWriteNeverRetries() async throws {
        let server = try await PythonInteropServer.start()
        defer { server.stop() }
        let registryCredentials = MemoryCredentialStore()
        let registry = HostRegistry(
            credentials: registryCredentials,
            hostStore: MemoryHostStore(),
            transportFactory: { URLSessionTransport() }
        )
        let record = try registry.addHost(
            pairingLink: server.pairingLink(token: server.makePairToken())
        )
        let baseSession = try registry.selectHost(id: record.profileID)
        _ = try await baseSession.http.establishSession()

        let readTransport = RecordingTransport(inner: FailOnceTransport(
            inner: URLSessionTransport(),
            failures: ["GET \(server.url("/api/v1/remote-access/mobile/sessions"))": 1]
        ))
        let readSession = try attachHost(
            server: server,
            registry: HostRegistry(
                credentials: registryCredentials,
                hostStore: MemoryHostStore(),
                transportFactory: { readTransport }
            ),
            transport: readTransport
        )
        _ = try await readSession.http.establishSession()
        readTransport.reset()
        let readResponse = try await readSession.http.send(
            method: "GET",
            target: "/api/v1/remote-access/mobile/sessions"
        )
        XCTAssertEqual(readResponse.status, 200)
        XCTAssertEqual(readTransport.sendCount(method: "GET", pathSuffix: "/mobile/sessions"), 2)

        let writeTransport = RecordingTransport(inner: FailOnceTransport(
            inner: URLSessionTransport(),
            failures: ["POST \(server.url("/api/v1/echo"))": 1]
        ))
        let writeSession = try attachHost(
            server: server,
            registry: HostRegistry(
                credentials: registryCredentials,
                hostStore: MemoryHostStore(),
                transportFactory: { writeTransport }
            ),
            transport: writeTransport
        )
        _ = try await writeSession.http.establishSession()
        writeTransport.reset()
        do {
            _ = try await writeSession.http.send(
                method: "POST",
                target: "/api/v1/echo",
                body: Data("{\"a\":1}".utf8),
                headers: [HttpHeader(name: "Content-Type", value: "application/json")]
            )
            XCTFail("write timeout must surface without replay")
        } catch let error as SealedClientError {
            guard case .transport(.timedOut) = error else {
                XCTFail("expected timedOut, got \(error)")
                return
            }
        }
        XCTAssertEqual(writeTransport.sendCount(method: "POST", pathSuffix: "/api/v1/echo"), 1)
    }

    func testSessionUnknownRecoversReadOnlyAndNeverReplaysWrite() async throws {
        let server = try await PythonInteropServer.start()
        defer { server.stop() }
        let transport = RecordingTransport()
        let (registry, _) = makeRecordingRegistry(transport: transport)
        let session = try attachHost(server: server, registry: registry, transport: transport)
        let initial = try await session.http.send(
            method: "GET",
            target: "/api/v1/remote-access/mobile/sessions"
        )
        XCTAssertEqual(initial.status, 200)

        transport.reset()
        let forgot = try await server.postRaw("/__test/forget_sessions")
        XCTAssertEqual(forgot, 200)
        let recovered = try await session.http.send(
            method: "GET",
            target: "/api/v1/remote-access/mobile/sessions"
        )
        XCTAssertEqual(recovered.status, 200)
        XCTAssertEqual(transport.sendCount(method: "POST", pathSuffix: "/e2ee/handshake"), 1)
        XCTAssertEqual(transport.sendCount(method: "GET", pathSuffix: "/mobile/sessions"), 2)
        XCTAssertEqual(
            transport.sends.filter { $0.url.contains("/mobile/sessions") }.map(\.status),
            [409, 200]
        )

        transport.reset()
        let forgotAgain = try await server.postRaw("/__test/forget_sessions")
        XCTAssertEqual(forgotAgain, 200)
        do {
            _ = try await session.http.send(
                method: "POST",
                target: "/api/v1/echo",
                body: Data("{\"approval\":\"approve\"}".utf8),
                headers: [HttpHeader(name: "Content-Type", value: "application/json")]
            )
            XCTFail("write must never replay after e2ee_session_unknown")
        } catch let error as SealedClientError {
            guard case .sessionUnknownWriteRequiresVerification(let completed) = error else {
                XCTFail("expected sessionUnknownWriteRequiresVerification, got \(error)")
                return
            }
            XCTAssertTrue(completed)
        }
        XCTAssertEqual(transport.sendCount(method: "POST", pathSuffix: "/e2ee/handshake"), 1)
        XCTAssertEqual(transport.sendCount(method: "POST", pathSuffix: "/api/v1/echo"), 1)

        let explicit = try await session.http.send(
            method: "POST",
            target: "/api/v1/echo",
            body: Data("{\"approval\":\"approve\"}".utf8),
            headers: [HttpHeader(name: "Content-Type", value: "application/json")]
        )
        XCTAssertEqual(explicit.status, 200)
        XCTAssertEqual(transport.sendCount(method: "POST", pathSuffix: "/api/v1/echo"), 2)
    }

    func testConcurrentSessionUnknownReadsShareOneRehandshake() async throws {
        let server = try await PythonInteropServer.start()
        defer { server.stop() }
        let transport = RecordingTransport()
        let (registry, _) = makeRecordingRegistry(transport: transport)
        let session = try attachHost(server: server, registry: registry, transport: transport)
        let initial = try await session.http.send(
            method: "GET",
            target: "/api/v1/remote-access/mobile/sessions"
        )
        XCTAssertEqual(initial.status, 200)
        transport.reset()

        let forgot = try await server.postRaw("/__test/forget_sessions")
        XCTAssertEqual(forgot, 200)
        let statuses = try await withThrowingTaskGroup(of: UInt16.self) { group in
            for _ in 0..<4 {
                group.addTask {
                    let response = try await session.http.send(
                        method: "GET",
                        target: "/api/v1/remote-access/mobile/sessions"
                    )
                    return response.status
                }
            }
            var values: [UInt16] = []
            for try await status in group {
                values.append(status)
            }
            return values
        }
        XCTAssertEqual(statuses.count, 4)
        XCTAssertTrue(statuses.allSatisfy { $0 == 200 })
        XCTAssertEqual(transport.sendCount(method: "POST", pathSuffix: "/e2ee/handshake"), 1)
    }

    func testUpgradeRequiredIsSurfacedAndRecoverable() async throws {
        let server = try await PythonInteropServer.start()
        defer { server.stop() }
        let transport = RecordingTransport()
        let (registry, _) = makeRecordingRegistry(transport: transport)
        let session = try attachHost(server: server, registry: registry, transport: transport)
        let armed = try await server.postRaw("/__test/arm_426")
        XCTAssertEqual(armed, 200)
        do {
            _ = try await session.http.send(
                method: "GET",
                target: "/api/v1/remote-access/mobile/sessions"
            )
            XCTFail("426 must require a protocol upgrade")
        } catch let error as SealedClientError {
            guard case .core(.UpgradeRequired) = error else {
                XCTFail("expected UpgradeRequired, got \(error)")
                return
            }
        }
        let recovered = try await session.http.send(
            method: "GET",
            target: "/api/v1/remote-access/mobile/sessions"
        )
        XCTAssertEqual(recovered.status, 200)
    }
}
