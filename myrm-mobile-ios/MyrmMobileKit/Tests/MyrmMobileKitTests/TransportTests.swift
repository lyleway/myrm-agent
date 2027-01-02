// [INPUT] `URLSessionTransport` error mapping and streaming timeout configuration.
// [OUTPUT] XCTest coverage that TransportError passes through and long-lived SSE keeps a long resource budget.
// [POS] Pure unit tests for transport classification and timeout regressions.

import Foundation
import XCTest
@testable import MyrmMobileKit

final class TransportTests: XCTestCase {
    func testMapErrorPreservesTransportError() {
        XCTAssertEqual(
            URLSessionTransport.mapError(TransportError.responseTooLarge(limit: 12)),
            .responseTooLarge(limit: 12)
        )
        XCTAssertEqual(
            URLSessionTransport.mapError(TransportError.invalidRequest("bad")),
            .invalidRequest("bad")
        )
        XCTAssertEqual(
            URLSessionTransport.mapError(TransportError.cancelled),
            .cancelled
        )
    }

    func testMapErrorClassifiesURLErrorAndCancellation() {
        XCTAssertEqual(
            URLSessionTransport.mapError(URLError(.timedOut)),
            .timedOut
        )
        XCTAssertEqual(
            URLSessionTransport.mapError(CancellationError()),
            .cancelled
        )
        XCTAssertEqual(
            URLSessionTransport.mapError(URLError(.cancelled)),
            .cancelled
        )
        guard case .disconnected = URLSessionTransport.mapError(URLError(.networkConnectionLost)) else {
            XCTFail("network errors map to disconnected")
            return
        }
    }

    func testStreamingTimeoutsAccommodateLongLivedStreams() {
        XCTAssertGreaterThanOrEqual(URLSessionTransport.streamResourceTimeout, 7 * 24 * 60 * 60)
        XCTAssertGreaterThanOrEqual(URLSessionTransport.streamIdleTimeout, 31)
    }
}
