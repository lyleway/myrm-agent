// [INPUT] `MobileClient`, `HandshakeCoordinator`, `HTTPTransport` and UniFFI retry decisions.
// [OUTPUT] `SealedHTTPClient` sealed JSON requests, retry policy and generation-aware session recovery helpers.
// [POS] Host-facing E2EE request orchestrator. Only safe reads recover from `e2ee_session_unknown`; writes never replay.

import Foundation

public final class SealedHTTPClient: @unchecked Sendable {
    let client: MobileClient
    let transport: HTTPTransport
    let handshake: HandshakeCoordinator

    public init(client: MobileClient, transport: HTTPTransport) {
        self.client = client
        self.transport = transport
        self.handshake = HandshakeCoordinator(client: client, transport: transport)
    }

    public func establishSession() async throws -> SessionStateDto {
        return try await ensureSession()
    }

    public func sessionState() throws -> SessionStateDto {
        try client.sessionState()
    }

    public func mobileSessions() async throws -> MobileHubSessionsDto {
        let response = try await send(method: "GET", target: "/api/v1/remote-access/mobile/sessions")
        guard response.isSuccess else {
            throw SealedClientError.requestFailed(status: response.status, body: response.body)
        }
        do {
            return try response.mobileSessions()
        } catch let error as CoreError {
            throw SealedClientError.core(error)
        }
    }

    public func turnState(chatID: String) async throws -> TurnStateDto {
        let target = "/api/v1/agents/chat/\(Self.encodePathComponent(chatID))/turn-state"
        let response = try await send(method: "GET", target: target)
        guard response.isSuccess else {
            throw SealedClientError.requestFailed(status: response.status, body: response.body)
        }
        do {
            return try response.turnState()
        } catch let error as CoreError {
            throw SealedClientError.core(error)
        }
    }

    /// Sends a logical operation. `body` is encrypted by the core; headers are extra plaintext metadata only.
    public func send(
        method: String,
        target: String,
        body: Data? = nil,
        headers: [HttpHeader] = [],
        allowReadRetries: Bool = true
    ) async throws -> SealedResponse {
        let normalized = method.uppercased()
        var prepared: PreparedRequest?
        var transientUsed = 0
        var recoveryUsed = false

        while true {
            let state = try await ensureSession()
            let currentGeneration = state.generation
            let current: PreparedRequest
            if let existing = prepared {
                current = existing
            } else {
                do {
                    current = try client.prepareRequest(
                        method: normalized,
                        target: target,
                        body: body,
                        extraHeaders: headers
                    )
                } catch let error as CoreError {
                    throw SealedClientError.core(error)
                }
                prepared = current
            }
            let spec: HttpRequestSpec
            do {
                spec = try current.request()
            } catch let error as CoreError {
                throw SealedClientError.core(error)
            }
            let raw: HttpResponse
            do {
                raw = try await transport.send(spec)
            } catch let error as TransportError {
                if let failure = error.failureKind {
                    let decision = retryDecision(method: normalized, failure: failure)
                    if allowReadRetries && decision.allowed && transientUsed < Int(decision.maxAttempts) {
                        transientUsed += 1
                        prepared = nil
                        continue
                    }
                }
                throw SealedClientError.transport(error)
            } catch {
                throw SealedClientError.transport(.disconnected(error.localizedDescription))
            }
            let opened: OpenedResponse
            do {
                opened = try client.openResponse(prepared: current, response: raw)
            } catch let error as CoreError {
                throw SealedClientError.core(error)
            }
            switch opened.kind {
            case .upgradeRequired:
                throw SealedClientError.upgradeRequired
            case .sessionUnknown:
                let decision = retryDecision(method: normalized, failure: .sessionUnknown)
                let recoveryAttempt = (try? current.isSessionRecoveryAttempt()) ?? false
                if decision.allowed && decision.requiresRehandshake && !recoveryUsed && !recoveryAttempt {
                    recoveryUsed = true
                    _ = try await forceReestablish(ifStillAt: currentGeneration)
                    do {
                        prepared = try client.prepareRetry(prepared: current)
                    } catch let error as CoreError {
                        throw SealedClientError.core(error)
                    }
                    continue
                }
                if decision.requiresRehandshake && !recoveryUsed && !recoveryAttempt {
                    recoveryUsed = true
                    do {
                        _ = try await forceReestablish(ifStillAt: currentGeneration)
                        throw SealedClientError.sessionUnknownWriteRequiresVerification(rehandshakeCompleted: true)
                    } catch let error as SealedClientError {
                        throw error
                    } catch {
                        throw SealedClientError.sessionUnknownWriteRequiresVerification(rehandshakeCompleted: false)
                    }
                }
                if decision.allowed {
                    throw SealedClientError.sessionUnknownRetryFailed
                }
                throw SealedClientError.retryNotAllowed(reason: decision.reason)
            case .plain:
                if raw.status == 426 {
                    throw SealedClientError.upgradeRequired
                }
                if raw.status >= 500 {
                    let decision = retryDecision(method: normalized, failure: .serverError)
                    if allowReadRetries && decision.allowed && transientUsed < Int(decision.maxAttempts) {
                        transientUsed += 1
                        prepared = nil
                        continue
                    }
                }
                return SealedResponse(opened)
            case .json, .eventStream:
                return SealedResponse(opened)
            }
        }
    }

    public func postJSON(
        target: String,
        jsonObject: [String: JSONValue],
        method: String = "POST"
    ) async throws -> SealedResponse {
        let body: Data
        do {
            body = try JSONEncoder().encode(jsonObject)
        } catch {
            throw SealedClientError.handshake("could not encode JSON body")
        }
        return try await send(
            method: method,
            target: target,
            body: body,
            headers: [HttpHeader(name: "Content-Type", value: "application/json")]
        )
    }

    func ensureSession() async throws -> SessionStateDto {
        do {
            return try await handshake.establishIfNeeded()
        } catch let error as CoreError {
            throw SealedClientError.core(error)
        } catch let error as TransportError {
            throw SealedClientError.transport(error)
        } catch let error as SealedClientError {
            throw error
        } catch {
            throw SealedClientError.handshake(error.localizedDescription)
        }
    }

    func forceReestablish(ifStillAt generation: UInt64) async throws -> SessionStateDto {
        do {
            return try await handshake.reestablish(ifStillAt: generation)
        } catch let error as CoreError {
            throw SealedClientError.core(error)
        } catch let error as TransportError {
            throw SealedClientError.transport(error)
        } catch let error as SealedClientError {
            throw error
        } catch {
            throw SealedClientError.handshake(error.localizedDescription)
        }
    }

    public static func encodePathComponent(_ value: String) -> String {
        var allowed = CharacterSet.urlPathAllowed
        allowed.remove(charactersIn: "/?#%")
        return value.addingPercentEncoding(withAllowedCharacters: allowed) ?? value
    }
}
