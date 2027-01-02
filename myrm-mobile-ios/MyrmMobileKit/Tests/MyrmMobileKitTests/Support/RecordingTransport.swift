// [INPUT] `HTTPTransport` production implementation and test instrumentation needs.
// [OUTPUT] `RecordingTransport` wrapping a transport, recording requests/responses and handshake concurrency.
// [POS] Test-only transport spy used to assert single-flight handshakes, wire secrecy and no-write-replay bounds.

import Foundation
@testable import MyrmMobileKit

final class RecordingTransport: HTTPTransport, @unchecked Sendable {
    struct SendRecord {
        let method: String
        let url: String
        let status: UInt16?
        let requestBody: Data?
        let responseBody: Data?
        let requestHeaders: [HttpHeader]
        let responseHeaders: [HttpHeader]
    }

    struct StreamRecord {
        let method: String
        let url: String
        let status: UInt16?
        let responseHeaders: [HttpHeader]
    }

    private let inner: HTTPTransport
    private let lock = NSLock()
    private var sendRecords: [SendRecord] = []
    private var streamRecords: [StreamRecord] = []
    private var activeHandshakes = 0
    private var peakHandshakes = 0
    private let handshakeDelay: TimeInterval

    init(inner: HTTPTransport = URLSessionTransport(), handshakeDelay: TimeInterval = 0) {
        self.inner = inner
        self.handshakeDelay = handshakeDelay
    }

    var sends: [SendRecord] {
        lock.lock()
        defer { lock.unlock() }
        return sendRecords
    }

    var streams: [StreamRecord] {
        lock.lock()
        defer { lock.unlock() }
        return streamRecords
    }

    var maxConcurrentHandshakes: Int {
        lock.lock()
        defer { lock.unlock() }
        return peakHandshakes
    }

    func reset() {
        lock.lock()
        sendRecords.removeAll()
        streamRecords.removeAll()
        activeHandshakes = 0
        peakHandshakes = 0
        lock.unlock()
    }

    func sendCount(method: String, pathSuffix: String) -> Int {
        sends.filter { record in
            record.method.caseInsensitiveCompare(method) == .orderedSame
                && record.url.contains(pathSuffix)
        }.count
    }

    func streamCount(method: String, pathSuffix: String) -> Int {
        streams.filter { record in
            record.method.caseInsensitiveCompare(method) == .orderedSame
                && record.url.contains(pathSuffix)
        }.count
    }

    func send(_ spec: HttpRequestSpec) async throws -> HttpResponse {
        let isHandshake = spec.url.contains("/api/v1/remote-access/e2ee/handshake")
        if isHandshake {
            beginHandshake()
        }
        defer {
            if isHandshake {
                endHandshake()
            }
        }
        if isHandshake, handshakeDelay > 0 {
            try? await Task.sleep(nanoseconds: UInt64(handshakeDelay * 1_000_000_000))
        }
        do {
            let response = try await inner.send(spec)
            recordSend(
                spec: spec,
                status: response.status,
                responseBody: response.body,
                responseHeaders: response.headers
            )
            return response
        } catch {
            recordSend(spec: spec, status: nil, responseBody: nil, responseHeaders: [])
            throw error
        }
    }

    func openStream(_ spec: HttpRequestSpec) async throws -> HTTPStreamResponse {
        do {
            let response = try await inner.openStream(spec)
            appendStream(StreamRecord(
                method: spec.method,
                url: spec.url,
                status: response.status,
                responseHeaders: response.headers
            ))
            return response
        } catch {
            appendStream(StreamRecord(
                method: spec.method,
                url: spec.url,
                status: nil,
                responseHeaders: []
            ))
            throw error
        }
    }

    private func appendStream(_ record: StreamRecord) {
        lock.lock()
        streamRecords.append(record)
        lock.unlock()
    }

    private func beginHandshake() {
        lock.lock()
        activeHandshakes += 1
        peakHandshakes = max(peakHandshakes, activeHandshakes)
        lock.unlock()
    }

    private func endHandshake() {
        lock.lock()
        activeHandshakes = max(0, activeHandshakes - 1)
        lock.unlock()
    }

    private func recordSend(
        spec: HttpRequestSpec,
        status: UInt16?,
        responseBody: Data?,
        responseHeaders: [HttpHeader]
    ) {
        lock.lock()
        sendRecords.append(SendRecord(
            method: spec.method,
            url: spec.url,
            status: status,
            requestBody: spec.body,
            responseBody: responseBody,
            requestHeaders: spec.headers,
            responseHeaders: responseHeaders
        ))
        lock.unlock()
    }
}

/// Fails selected calls once before delegating, used to verify read/write retry boundaries.
final class FailOnceTransport: HTTPTransport, @unchecked Sendable {
    private let inner: HTTPTransport
    private let lock = NSLock()
    private var remainingFailures: [String: Int]
    private let failure: TransportError

    init(
        inner: HTTPTransport,
        failures: [String: Int],
        failure: TransportError = .timedOut
    ) {
        self.inner = inner
        self.remainingFailures = failures
        self.failure = failure
    }

    func send(_ spec: HttpRequestSpec) async throws -> HttpResponse {
        let key = "\(spec.method.uppercased()) \(spec.url)"
        if consumeFailure(for: key) || consumeFailure(for: "*") {
            throw failure
        }
        return try await inner.send(spec)
    }

    func openStream(_ spec: HttpRequestSpec) async throws -> HTTPStreamResponse {
        let key = "\(spec.method.uppercased()) \(spec.url)"
        if consumeFailure(for: key) || consumeFailure(for: "*") {
            throw failure
        }
        return try await inner.openStream(spec)
    }

    private func consumeFailure(for key: String) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        guard let count = remainingFailures[key], count > 0 else { return false }
        remainingFailures[key] = count - 1
        return true
    }
}

/// Transport that fails every request; lets offline tests observe pre-network validation.
final class FailingTransport: HTTPTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var _calls = 0

    var calls: Int {
        lock.lock()
        defer { lock.unlock() }
        return _calls
    }

    func send(_ spec: HttpRequestSpec) async throws -> HttpResponse {
        incrementCalls()
        throw TransportError.disconnected("offline test transport")
    }

    func openStream(_ spec: HttpRequestSpec) async throws -> HTTPStreamResponse {
        incrementCalls()
        throw TransportError.disconnected("offline test transport")
    }

    private func incrementCalls() {
        lock.lock()
        _calls += 1
        lock.unlock()
    }
}
