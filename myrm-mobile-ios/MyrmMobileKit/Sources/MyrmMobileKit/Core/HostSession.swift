// [INPUT] One `MobileClient`, its `HostRecord` and a host `HTTPTransport`.
// [OUTPUT] `HostSession` owning the sealed HTTP client, approval coordinator and cancellable streams.
// [POS] Per-host runtime; `close()` cancels active SSE streams, clears pending approvals and invalidates transport.

import Foundation

public enum HostSessionError: Error, LocalizedError, Equatable {
    case closed
    case invalidPairingToken

    public var errorDescription: String? {
        switch self {
        case .closed:
            return "The host session has been closed."
        case .invalidPairingToken:
            return "The host did not return a refreshed pairing token."
        }
    }
}

public struct SpawnedSession: Decodable, Equatable, Sendable {
    public let chatID: String
    public let token: String?
    public let mobilePath: String?
    public let mobileURL: String?

    enum CodingKeys: String, CodingKey {
        case chatID = "chatId"
        case token
        case mobilePath
        case mobileURL = "mobileUrl"
    }
}

public final class HostSession: @unchecked Sendable {
    public let record: HostRecord
    public let client: MobileClient
    public let http: SealedHTTPClient
    public let approvals: ApprovalCoordinator
    private let transport: HTTPTransport
    private let lock = NSLock()
    private var active = true
    private var cancellations: [UUID: @Sendable () -> Void] = [:]

    public init(record: HostRecord, client: MobileClient, transport: HTTPTransport) {
        self.record = record
        self.client = client
        let sealed = SealedHTTPClient(client: client, transport: transport)
        self.http = sealed
        self.approvals = ApprovalCoordinator(http: sealed)
        self.transport = transport
    }

    public var profile: HostProfile {
        client.profile()
    }

    public var isActive: Bool {
        lock.lock()
        defer { lock.unlock() }
        return active
    }

    public func close() {
        lock.lock()
        if !active {
            lock.unlock()
            return
        }
        active = false
        let cancels = Array(cancellations.values)
        cancellations.removeAll()
        lock.unlock()
        for cancel in cancels {
            cancel()
        }
        approvals.clear()
        if let urlTransport = transport as? URLSessionTransport {
            urlTransport.invalidate()
        }
    }

    /// Opens an SSE stream bound to this session; closing the session cancels the stream.
    public func openEventStream(
        target: String,
        extraHeaders: [HttpHeader] = []
    ) async throws -> AsyncThrowingStream<DecodedEvent, Error> {
        guard isActive else { throw HostSessionError.closed }
        let source = try await http.openEventStream(target: target, extraHeaders: extraHeaders)
        let streamID = UUID()
        return AsyncThrowingStream<DecodedEvent, Error> { [weak self] continuation in
            let task = Task {
                do {
                    for try await event in source {
                        if Task.isCancelled { break }
                        continuation.yield(event)
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
                self?.untrack(streamID)
            }
            guard let self else {
                task.cancel()
                continuation.finish(throwing: HostSessionError.closed)
                return
            }
            let registered = self.register(streamID: streamID) {
                task.cancel()
                continuation.finish(throwing: HostSessionError.closed)
            }
            if !registered {
                task.cancel()
                continuation.finish(throwing: HostSessionError.closed)
                return
            }
            continuation.onTermination = { _ in
                task.cancel()
                self.untrack(streamID)
            }
        }
    }

    public func refreshPairToken() async throws -> PairTokenClaimsDto? {
        guard isActive else { throw HostSessionError.closed }
        let response = try await http.send(
            method: "POST",
            target: "/api/v1/remote-access/pairing-token/refresh",
            body: Data("{}".utf8),
            headers: [HttpHeader(name: "Content-Type", value: "application/json")]
        )
        guard response.isSuccess else {
            throw SealedClientError.requestFailed(status: response.status, body: response.body)
        }
        let envelope: PairingTokenEnvelope
        do {
            envelope = try response.decodeJSON(PairingTokenEnvelope.self)
        } catch {
            throw HostSessionError.invalidPairingToken
        }
        client.storePairToken(token: envelope.data.token)
        return client.pairTokenClaims()
    }

    /// Mints a chat-scoped control token from a hub-list pair token and stores it for subsequent chat calls.
    public func adoptControlToken(for chatID: String) async throws {
        guard isActive else { throw HostSessionError.closed }
        let claims = client.pairTokenClaims()
        if claims?.purpose == "mobile_hub", claims?.chatId == chatID {
            return
        }
        let response = try await http.postJSON(
            target: "/api/v1/remote-access/pairing-token",
            jsonObject: [
                "purpose": .string("mobile_hub"),
                "chat_id": .string(chatID),
            ]
        )
        guard response.isSuccess else {
            throw SealedClientError.requestFailed(status: response.status, body: response.body)
        }
        let envelope: Envelope<TokenPayload>
        do {
            envelope = try response.decodeJSON(Envelope<TokenPayload>.self)
        } catch {
            throw HostSessionError.invalidPairingToken
        }
        guard !envelope.data.token.isEmpty else {
            throw HostSessionError.invalidPairingToken
        }
        client.storePairToken(token: envelope.data.token)
    }

    public func spawnSession(
        agentID: String,
        projectID: String?,
        initialMessage: String
    ) async throws -> SpawnedSession {
        guard isActive else { throw HostSessionError.closed }
        var payload: [String: JSONValue] = [
            "agent_id": .string(agentID),
            "initial_message": .string(initialMessage),
        ]
        if let projectID, !projectID.isEmpty {
            payload["project_id"] = .string(projectID)
        }
        let response = try await http.postJSON(
            target: "/api/v1/remote-access/mobile/spawn",
            jsonObject: payload
        )
        guard response.isSuccess else {
            throw SealedClientError.requestFailed(status: response.status, body: response.body)
        }
        let envelope: Envelope<SpawnedSession>
        do {
            envelope = try response.decodeJSON(Envelope<SpawnedSession>.self)
        } catch {
            throw SealedClientError.handshake("invalid spawn response")
        }
        if let token = envelope.data.token, !token.isEmpty {
            client.storePairToken(token: token)
        }
        return envelope.data
    }

    private func register(streamID: UUID, cancel: @escaping @Sendable () -> Void) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        guard active else { return false }
        cancellations[streamID] = cancel
        return true
    }

    private func untrack(_ streamID: UUID) {
        lock.lock()
        cancellations.removeValue(forKey: streamID)
        lock.unlock()
    }
}

private struct PairingTokenEnvelope: Decodable {
    struct Data: Decodable {
        let token: String
    }

    let data: Data
}

private struct TokenPayload: Decodable {
    let token: String
}

struct Envelope<T: Decodable & Sendable>: Decodable, Sendable {
    let data: T
}
