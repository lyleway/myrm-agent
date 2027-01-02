// [INPUT] UniFFI `OpenedResponse`, `CoreError`, `RetryFailureKind` and mobile DTO parsers.
// [OUTPUT] `SealedResponse` value wrapper and `SealedClientError`.
// [POS] Public result/error surface of the sealed client so UI and tests never touch raw FFI buffers.

import Foundation

public enum SealedClientError: Error, LocalizedError {
    case upgradeRequired
    case sessionUnknownWriteRequiresVerification(rehandshakeCompleted: Bool)
    case sessionUnknownRetryFailed
    case retryNotAllowed(reason: String)
    case requestFailed(status: UInt16, body: Data)
    case core(CoreError)
    case transport(TransportError)
    case handshake(String)
    case inactive

    public var errorDescription: String? {
        switch self {
        case .upgradeRequired:
            return "This host requires a newer E2EE protocol version."
        case .sessionUnknownWriteRequiresVerification(let completed):
            let suffix = completed ? "A new session was established." : "The re-handshake could not be completed."
            return "The write was not replayed because the session was unknown. Verify host state before retrying. \(suffix)"
        case .sessionUnknownRetryFailed:
            return "The read still reported an unknown session after one recovery attempt."
        case .retryNotAllowed(let reason):
            return reason
        case .requestFailed(let status, _):
            return "The host returned HTTP \(status)."
        case .core(let error):
            return error.errorDescription ?? "Protocol core error."
        case .transport(let error):
            return error.errorDescription ?? "Transport error."
        case .handshake(let detail):
            return "Handshake failed: \(detail)"
        case .inactive:
            return "This host session has been closed."
        }
    }
}

public struct SealedResponse: Sendable {
    public let status: UInt16
    public let kind: ResponseKind
    public let headers: [HttpHeader]
    public let body: Data
    public let events: [DecodedEvent]

    public init(_ opened: OpenedResponse) {
        self.status = opened.status
        self.kind = opened.kind
        self.headers = opened.headers
        self.body = Data(opened.body)
        self.events = opened.events
    }

    public init(status: UInt16, kind: ResponseKind, headers: [HttpHeader], body: Data, events: [DecodedEvent] = []) {
        self.status = status
        self.kind = kind
        self.headers = headers
        self.body = body
        self.events = events
    }

    public var isSuccess: Bool {
        (200..<300).contains(status)
    }

    public var text: String {
        String(decoding: body, as: UTF8.self)
    }

    public func header(_ name: String) -> String? {
        headers.value(for: name)
    }

    public func decodeJSON<T: Decodable>(_ type: T.Type) throws -> T {
        try JSONDecoder().decode(type, from: body)
    }

    public func mobileSessions() throws -> MobileHubSessionsDto {
        try parseMobileSessionsResponse(json: text)
    }

    public func turnState() throws -> TurnStateDto {
        try parseTurnStateResponse(json: text)
    }
}
