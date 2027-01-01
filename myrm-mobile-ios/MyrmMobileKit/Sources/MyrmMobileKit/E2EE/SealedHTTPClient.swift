// [INPUT] `MobileClient`, `HandshakeCoordinator`, `HTTPTransport` and UniFFI retry decisions.
// [OUTPUT] `SealedHTTPClient` for sealed JSON requests, retry policy and incremental SSE streams.
// [POS] Host-facing E2EE request orchestrator. Only safe reads recover from `e2ee_session_unknown`; writes never replay.

import Foundation

public final class SealedHTTPClient: @unchecked Sendable {
    private let client: MobileClient
    private let transport: HTTPTransport
    private let handshake: HandshakeCoordinator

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
            _ = try await ensureSession()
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
                    try await forceReestablish()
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
                        try await forceReestablish()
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

    /// Opens an incremental sealed SSE stream after a successful handshake.
    public func openEventStream(
        target: String,
        extraHeaders: [HttpHeader] = []
    ) async throws -> AsyncThrowingStream<DecodedEvent, Error> {
        return try await openStreamLoop(
            initialPrepared: nil,
            target: target,
            extraHeaders: extraHeaders,
            recoveryUsed: false,
            transientUsed: 0
        )
    }

    private func openStreamLoop(
        initialPrepared: PreparedRequest?,
        target: String,
        extraHeaders: [HttpHeader],
        recoveryUsed: Bool,
        transientUsed: Int
    ) async throws -> AsyncThrowingStream<DecodedEvent, Error> {
        _ = try await ensureSession()
        let prepared: PreparedRequest
        if let initialPrepared {
            prepared = initialPrepared
        } else {
            do {
                prepared = try client.prepareRequest(
                    method: "GET",
                    target: target,
                    body: nil,
                    extraHeaders: extraHeaders
                )
            } catch let error as CoreError {
                throw SealedClientError.core(error)
            }
        }
        let spec: HttpRequestSpec
        do {
            spec = try prepared.request()
        } catch let error as CoreError {
            throw SealedClientError.core(error)
        }
        let streamResponse: HTTPStreamResponse
        do {
            streamResponse = try await transport.openStream(spec)
        } catch let error as TransportError {
            if let failure = error.failureKind {
                let decision = retryDecision(method: "GET", failure: failure)
                if decision.allowed && transientUsed < Int(decision.maxAttempts) {
                    return try await openStreamLoop(
                        initialPrepared: nil,
                        target: target,
                        extraHeaders: extraHeaders,
                        recoveryUsed: recoveryUsed,
                        transientUsed: transientUsed + 1
                    )
                }
            }
            throw SealedClientError.transport(error)
        } catch {
            throw SealedClientError.transport(.disconnected(error.localizedDescription))
        }
        let status = streamResponse.status
        let mediaType = (streamResponse.headers.value(for: "content-type") ?? "").lowercased()
        if (200..<300).contains(status) && mediaType.hasPrefix("text/event-stream") {
            let decoder: EventStreamDecoder
            do {
                decoder = try client.openEventStream(
                    prepared: prepared,
                    status: status,
                    headers: streamResponse.headers
                )
            } catch let error as CoreError {
                throw SealedClientError.core(error)
            }
            return decodeStream(chunks: streamResponse.chunks, decoder: decoder)
        }
        let body: Data
        do {
            body = try await Self.collectBody(
                streamResponse.chunks,
                limit: TransportLimits.maxErrorBodyBytes
            )
        } catch let error as TransportError {
            throw SealedClientError.transport(error)
        } catch {
            throw SealedClientError.transport(.disconnected(error.localizedDescription))
        }
        let opened: OpenedResponse
        do {
            opened = try client.openResponse(
                prepared: prepared,
                response: HttpResponse(status: status, headers: streamResponse.headers, body: body)
            )
        } catch let error as CoreError {
            throw SealedClientError.core(error)
        }
        if opened.kind == .sessionUnknown {
            let decision = retryDecision(method: "GET", failure: .sessionUnknown)
            let recoveryAttempt = (try? prepared.isSessionRecoveryAttempt()) ?? false
            if decision.allowed && decision.requiresRehandshake && !recoveryUsed && !recoveryAttempt {
                try await forceReestablish()
                let retryPrepared: PreparedRequest
                do {
                    retryPrepared = try client.prepareRetry(prepared: prepared)
                } catch let error as CoreError {
                    throw SealedClientError.core(error)
                }
                return try await openStreamLoop(
                    initialPrepared: retryPrepared,
                    target: target,
                    extraHeaders: extraHeaders,
                    recoveryUsed: true,
                    transientUsed: transientUsed
                )
            }
            if decision.allowed {
                throw SealedClientError.sessionUnknownRetryFailed
            }
            throw SealedClientError.retryNotAllowed(reason: decision.reason)
        }
        if opened.kind == .upgradeRequired || status == 426 {
            throw SealedClientError.upgradeRequired
        }
        if status >= 500 {
            let decision = retryDecision(method: "GET", failure: .serverError)
            if decision.allowed && transientUsed < Int(decision.maxAttempts) {
                return try await openStreamLoop(
                    initialPrepared: nil,
                    target: target,
                    extraHeaders: extraHeaders,
                    recoveryUsed: recoveryUsed,
                    transientUsed: transientUsed + 1
                )
            }
        }
        throw SealedClientError.requestFailed(status: status, body: body)
    }

    private func decodeStream(
        chunks: AsyncThrowingStream<Data, Error>,
        decoder: EventStreamDecoder
    ) -> AsyncThrowingStream<DecodedEvent, Error> {
        AsyncThrowingStream<DecodedEvent, Error> { continuation in
            let task = Task {
                do {
                    for try await chunk in chunks {
                        for event in try decoder.pushChunk(chunk: chunk) {
                            continuation.yield(event)
                        }
                    }
                    for event in try decoder.finish() {
                        continuation.yield(event)
                    }
                    continuation.finish()
                } catch let error as CoreError {
                    continuation.finish(throwing: SealedClientError.core(error))
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in
                task.cancel()
            }
        }
    }

    private static func collectBody(
        _ chunks: AsyncThrowingStream<Data, Error>,
        limit: Int
    ) async throws -> Data {
        var body = Data()
        for try await chunk in chunks {
            guard body.count + chunk.count <= limit else {
                throw TransportError.responseTooLarge(limit: limit)
            }
            body.append(chunk)
        }
        return body
    }

    private func ensureSession() async throws -> SessionStateDto {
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

    private func forceReestablish() async throws {
        do {
            _ = try await handshake.reestablish()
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
