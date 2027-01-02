// [INPUT] `MobileClient` single-flight handshake tickets and the host `HTTPTransport`.
// [OUTPUT] `HandshakeCoordinator` actor exposing `establishIfNeeded()` / `reestablish()`.
// [POS] Serializes the first sealed request so exactly one leader sends `e2ee_hello`; followers await the same result.

import Foundation

public enum HandshakeError: Error, LocalizedError, Equatable {
    case followerWithoutLeader(attemptID: UInt64)
    case notEstablished

    public var errorDescription: String? {
        switch self {
        case .followerWithoutLeader(let attemptID):
            return "Handshake ticket \(attemptID) was a follower but no leader task is running."
        case .notEstablished:
            return "E2EE session is not established."
        }
    }
}

public actor HandshakeCoordinator {
    private struct InFlight {
        let attemptID: UInt64
        let task: Task<SessionStateDto, Error>
    }

    private let client: MobileClient
    private let transport: HTTPTransport
    private var inFlight: InFlight?

    public init(client: MobileClient, transport: HTTPTransport) {
        self.client = client
        self.transport = transport
    }

    /// Returns the established session, or runs one shared handshake.
    public func establishIfNeeded() async throws -> SessionStateDto {
        if let state = try? client.sessionState(), state.established {
            return state
        }
        return try await runHandshake()
    }

    /// Re-handshakes only when the session is still at `generation`; a newer session already built by another caller is reused.
    public func reestablish(ifStillAt generation: UInt64) async throws -> SessionStateDto {
        if let state = try? client.sessionState(), state.established, state.generation > generation {
            return state
        }
        return try await runHandshake()
    }

    public func currentAttemptID() -> UInt64? {
        inFlight?.attemptID
    }

    private func runHandshake() async throws -> SessionStateDto {
        if let existing = inFlight {
            return try await existing.task.value
        }
        let ticket = try client.beginHandshake()
        if !ticket.isLeader() {
            throw HandshakeError.followerWithoutLeader(attemptID: ticket.attemptId())
        }
        let attempt = ticket.attempt()
        let attemptID = ticket.attemptId()
        let transport = self.transport
        let task = Task<SessionStateDto, Error> {
            let spec = try attempt.request()
            let response = try await transport.send(spec)
            return try attempt.complete(response: response)
        }
        inFlight = InFlight(attemptID: attemptID, task: task)
        do {
            let state = try await task.value
            if inFlight?.attemptID == attemptID {
                inFlight = nil
            }
            return state
        } catch {
            if inFlight?.attemptID == attemptID {
                inFlight = nil
            }
            throw error
        }
    }
}
