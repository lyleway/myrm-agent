// [INPUT] `SealedHTTPClient`, `HTTPTransport` streams and `EventStreamDecoder`.
// [OUTPUT] GET/POST sealed SSE opening with read-only recovery, write-verification errors and incremental decode.
// [POS] Streaming half of the sealed client; agent-stream POST turns and approval resumes share this path.

import Foundation

extension SealedHTTPClient {
    public func openEventStream(
        target: String,
        extraHeaders: [HttpHeader] = []
    ) async throws -> AsyncThrowingStream<DecodedEvent, Error> {
        return try await openEventStream(
            method: "GET",
            target: target,
            body: nil,
            extraHeaders: extraHeaders
        )
    }

    public func openEventStream(
        method: String,
        target: String,
        body: Data? = nil,
        extraHeaders: [HttpHeader] = []
    ) async throws -> AsyncThrowingStream<DecodedEvent, Error> {
        return try await openStreamLoop(
            method: method.uppercased(),
            target: target,
            body: body,
            initialPrepared: nil,
            extraHeaders: extraHeaders,
            recoveryUsed: false,
            transientUsed: 0
        )
    }

    private func openStreamLoop(
        method: String,
        target: String,
        body: Data?,
        initialPrepared: PreparedRequest?,
        extraHeaders: [HttpHeader],
        recoveryUsed: Bool,
        transientUsed: Int
    ) async throws -> AsyncThrowingStream<DecodedEvent, Error> {
        let state = try await ensureSession()
        let currentGeneration = state.generation
        let prepared: PreparedRequest
        if let initialPrepared {
            prepared = initialPrepared
        } else {
            do {
                prepared = try client.prepareRequest(
                    method: method,
                    target: target,
                    body: body,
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
                let decision = retryDecision(method: method, failure: failure)
                if decision.allowed && transientUsed < Int(decision.maxAttempts) {
                    return try await openStreamLoop(
                        method: method,
                        target: target,
                        body: body,
                        initialPrepared: nil,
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
        let bodyData: Data
        do {
            bodyData = try await Self.collectBody(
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
                response: HttpResponse(status: status, headers: streamResponse.headers, body: bodyData)
            )
        } catch let error as CoreError {
            throw SealedClientError.core(error)
        }
        if opened.kind == .sessionUnknown {
            let decision = retryDecision(method: method, failure: .sessionUnknown)
            let recoveryAttempt = (try? prepared.isSessionRecoveryAttempt()) ?? false
            if decision.allowed && decision.requiresRehandshake && !recoveryUsed && !recoveryAttempt {
                _ = try await forceReestablish(ifStillAt: currentGeneration)
                let retryPrepared: PreparedRequest
                do {
                    retryPrepared = try client.prepareRetry(prepared: prepared)
                } catch let error as CoreError {
                    throw SealedClientError.core(error)
                }
                return try await openStreamLoop(
                    method: method,
                    target: target,
                    body: body,
                    initialPrepared: retryPrepared,
                    extraHeaders: extraHeaders,
                    recoveryUsed: true,
                    transientUsed: transientUsed
                )
            }
            if decision.requiresRehandshake && !recoveryUsed && !recoveryAttempt {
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
        }
        if opened.kind == .upgradeRequired || status == 426 {
            throw SealedClientError.upgradeRequired
        }
        if status >= 500 {
            let decision = retryDecision(method: method, failure: .serverError)
            if decision.allowed && transientUsed < Int(decision.maxAttempts) {
                return try await openStreamLoop(
                    method: method,
                    target: target,
                    body: body,
                    initialPrepared: nil,
                    extraHeaders: extraHeaders,
                    recoveryUsed: recoveryUsed,
                    transientUsed: transientUsed + 1
                )
            }
        }
        throw SealedClientError.requestFailed(status: status, body: Data(opened.body))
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
}
