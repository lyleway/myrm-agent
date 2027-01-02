// [INPUT] `PairingLinkPreview` and test pairing links.
// [OUTPUT] XCTest coverage for in-memory URL pairing preview metadata.
// [POS] Pure unit tests; preview never persists credentials or exposes the raw link/token.

import Foundation
import XCTest
@testable import MyrmMobileKit

final class PairingPreviewTests: XCTestCase {
    func testPreviewShowsOriginChannelAndDesktopFingerprint() throws {
        let token = TestFixtures.pairToken(jti: "preview")
        let link = TestFixtures.pairingLink(origin: "https://phone.example", token: token)
        let preview = try PairingLinkPreview.parse(link: link)
        XCTAssertEqual(preview.origin, "https://phone.example")
        XCTAssertEqual(preview.channelCode, "publicTunnel")
        XCTAssertEqual(preview.channelLabel, "Public tunnel")
        XCTAssertEqual(preview.displayName, "phone.example")
        XCTAssertEqual(preview.publicKeyFingerprint, "dde6 8b6d 6735 0a45")
        XCTAssertFalse(preview.publicKeyFingerprint.contains(token))
        XCTAssertFalse(preview.origin.contains(token))
    }

    func testSelfHostedRelayPreviewExposesRelayChannel() throws {
        let link = "https://relay.example/d/abcdefghijklmnopqrstuv/mobile#e2ee=\(TestFixtures.fakeDesktopKey())&pair=\(TestFixtures.pairToken())"
        let preview = try PairingLinkPreview.parse(link: link)
        XCTAssertEqual(preview.origin, "https://relay.example")
        XCTAssertEqual(preview.channelCode, "selfHostedRelay")
        XCTAssertEqual(preview.channelLabel, "Self-hosted relay")
        XCTAssertEqual(preview.displayName, "relay.example")
    }

    func testInvalidOrKeylessLinksAreRejected() {
        XCTAssertThrowsError(try PairingLinkPreview.parse(link: "not-a-url")) { error in
            guard case PairingLinkPreviewError.invalidLink = error else {
                XCTFail("expected invalidLink, got \(error)")
                return
            }
        }
        let keyless = "https://phone.example/mobile#pair=\(TestFixtures.pairToken())"
        XCTAssertThrowsError(try PairingLinkPreview.parse(link: keyless)) { error in
            XCTAssertEqual(error as? PairingLinkPreviewError, .missingDesktopKey)
        }
    }
}
