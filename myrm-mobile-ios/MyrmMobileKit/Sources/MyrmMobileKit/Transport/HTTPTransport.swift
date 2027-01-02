// [INPUT] UniFFI `HttpRequestSpec` / `HttpResponse` records and host network capabilities.
// [OUTPUT] `TransportError`, `HTTPStreamResponse`, `HTTPTransport`, `TransportLimits`.
// [POS] Platform transport contract shared by the sealed client, handshake coordinator and test mocks.

import Foundation

public enum TransportError: Error, LocalizedError, Equatable, Sendable {
    case invalidRequest(String)
    case timedOut
    case disconnected(String)
    case responseTooLarge(limit: Int)
    case cancelled

    public var failureKind: RetryFailureKind? {
        switch self {
        case .timedOut:
            return .timeout
        case .disconnected:
            return .disconnected
        case .cancelled:
            return nil
        case .invalidRequest, .responseTooLarge:
            return nil
        }
    }

    public var errorDescription: String? {
        switch self {
        case .invalidRequest(let detail):
            return "Invalid request: \(detail)"
        case .timedOut:
            return "The request timed out."
        case .disconnected(let detail):
            return "Connection failed: \(detail)"
        case .responseTooLarge(let limit):
            return "Response exceeded the \(limit)-byte memory ceiling."
        case .cancelled:
            return "The request was cancelled."
        }
    }
}

public enum TransportLimits {
    /// Hard ceiling for buffered HTTP responses; streaming responses also enforce it while reading.
    public static let maxResponseBytes = 32 * 1024 * 1024
    public static let maxErrorBodyBytes = 1024 * 1024
    public static let streamChunkFlushBytes = 8 * 1024
}

public struct HTTPStreamResponse: Sendable {
    public let status: UInt16
    public let headers: [HttpHeader]
    public let chunks: AsyncThrowingStream<Data, Error>

    public init(
        status: UInt16,
        headers: [HttpHeader],
        chunks: AsyncThrowingStream<Data, Error>
    ) {
        self.status = status
        self.headers = headers
        self.chunks = chunks
    }
}

public protocol HTTPTransport: Sendable {
    func send(_ spec: HttpRequestSpec) async throws -> HttpResponse
    func openStream(_ spec: HttpRequestSpec) async throws -> HTTPStreamResponse
}

extension HttpHeader {
    public func isNamed(_ name: String) -> Bool {
        self.name.caseInsensitiveCompare(name) == .orderedSame
    }
}

extension Array where Element == HttpHeader {
    public func value(for name: String) -> String? {
        first { $0.isNamed(name) }?.value
    }
}

public extension HttpResponse {
    func header(_ name: String) -> String? {
        headers.value(for: name)
    }
}

public extension HttpRequestSpec {
    func header(_ name: String) -> String? {
        headers.value(for: name)
    }
}
