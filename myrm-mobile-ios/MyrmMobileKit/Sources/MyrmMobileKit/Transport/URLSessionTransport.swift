// [INPUT] `URLSession` ephemeral network stack on iOS/macOS and the `HTTPTransport` contract.
// [OUTPUT] `URLSessionTransport` with redirect blocking, bounded buffering and incremental SSE byte delivery.
// [POS] Production transport. Redirects are always refused, cookies/cache are disabled and no credentials are shared.

import Foundation

private final class RedirectBlocker: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        // Returning nil hands the original 3xx response to the caller so the core can reject it.
        completionHandler(nil)
    }
}

public final class URLSessionTransport: HTTPTransport, @unchecked Sendable {
    private let session: URLSession
    private let redirectBlocker: RedirectBlocker
    private let timeout: TimeInterval
    private let maxResponseBytes: Int
    private let maxErrorBodyBytes: Int

    public init(
        timeout: TimeInterval = 20,
        maxResponseBytes: Int = TransportLimits.maxResponseBytes,
        maxErrorBodyBytes: Int = TransportLimits.maxErrorBodyBytes
    ) {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        configuration.urlCache = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        configuration.timeoutIntervalForRequest = timeout
        configuration.timeoutIntervalForResource = max(timeout * 4, 60)
        configuration.httpMaximumConnectionsPerHost = 4
        let blocker = RedirectBlocker()
        self.redirectBlocker = blocker
        self.session = URLSession(
            configuration: configuration,
            delegate: blocker,
            delegateQueue: nil
        )
        self.timeout = timeout
        self.maxResponseBytes = maxResponseBytes
        self.maxErrorBodyBytes = maxErrorBodyBytes
    }

    public func invalidate() {
        session.invalidateAndCancel()
    }

    private func buildRequest(_ spec: HttpRequestSpec) throws -> URLRequest {
        guard let url = URL(string: spec.url),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              url.host != nil
        else {
            throw TransportError.invalidRequest("URL must be absolute http(s)")
        }
        var request = URLRequest(url: url)
        request.httpMethod = spec.method
        request.timeoutInterval = timeout
        request.cachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        request.httpShouldHandleCookies = false
        for header in spec.headers {
            guard !header.name.isEmpty else { continue }
            request.setValue(header.value, forHTTPHeaderField: header.name)
        }
        if let body = spec.body {
            request.httpBody = body
        }
        return request
    }

    private static func convertHeaders(_ headers: [AnyHashable: Any]) -> [HttpHeader] {
        headers.map { key, value in
            HttpHeader(name: String(describing: key), value: String(describing: value))
        }.sorted { $0.name < $1.name }
    }

    private static func mapURLError(_ error: Error) -> TransportError {
        if error is CancellationError {
            return .cancelled
        }
        if let urlError = error as? URLError {
            switch urlError.code {
            case .timedOut:
                return .timedOut
            case .cancelled:
                return .cancelled
            default:
                return .disconnected(urlError.localizedDescription)
            }
        }
        return .disconnected(error.localizedDescription)
    }

    public func send(_ spec: HttpRequestSpec) async throws -> HttpResponse {
        let request = try buildRequest(spec)
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw Self.mapURLError(error)
        }
        guard let http = response as? HTTPURLResponse else {
            throw TransportError.disconnected("Response was not HTTP")
        }
        guard data.count <= maxResponseBytes else {
            throw TransportError.responseTooLarge(limit: maxResponseBytes)
        }
        return HttpResponse(
            status: UInt16(clamping: http.statusCode),
            headers: Self.convertHeaders(http.allHeaderFields),
            body: data
        )
    }

    public func openStream(_ spec: HttpRequestSpec) async throws -> HTTPStreamResponse {
        let request = try buildRequest(spec)
        let bytes: URLSession.AsyncBytes
        let response: URLResponse
        do {
            (bytes, response) = try await session.bytes(for: request)
        } catch {
            throw Self.mapURLError(error)
        }
        guard let http = response as? HTTPURLResponse else {
            throw TransportError.disconnected("Response was not HTTP")
        }
        let status = UInt16(clamping: http.statusCode)
        let headers = Self.convertHeaders(http.allHeaderFields)
        let limit = maxResponseBytes
        let flushBytes = TransportLimits.streamChunkFlushBytes
        let chunks = AsyncThrowingStream<Data, Error> { continuation in
            let task = Task {
                var buffer = Data()
                buffer.reserveCapacity(flushBytes)
                var total = 0
                do {
                    for try await byte in bytes {
                        try Task.checkCancellation()
                        total += 1
                        guard total <= limit else {
                            throw TransportError.responseTooLarge(limit: limit)
                        }
                        buffer.append(byte)
                        if Self.shouldFlush(buffer: buffer, threshold: flushBytes) {
                            continuation.yield(buffer)
                            buffer.removeAll(keepingCapacity: true)
                        }
                    }
                    if !buffer.isEmpty {
                        continuation.yield(buffer)
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: Self.mapURLError(error))
                }
            }
            continuation.onTermination = { _ in
                task.cancel()
            }
        }
        return HTTPStreamResponse(status: status, headers: headers, chunks: chunks)
    }

    private static func shouldFlush(buffer: Data, threshold: Int) -> Bool {
        let count = buffer.count
        if count >= threshold {
            return true
        }
        let end = buffer.endIndex
        if count >= 2, buffer[end - 1] == 0x0A, buffer[end - 2] == 0x0A {
            return true
        }
        if count >= 4,
           buffer[end - 1] == 0x0A,
           buffer[end - 2] == 0x0D,
           buffer[end - 3] == 0x0A,
           buffer[end - 4] == 0x0D {
            return true
        }
        return false
    }
}
