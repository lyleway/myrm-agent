// [INPUT] `HostRegistry`, pairing links, memory hosts/credentials and synthetic approval events.
// [OUTPUT] XCTest coverage for host persistence, namespaced credentials, host switching and removal.
// [POS] Pure unit tests using offline transports; no external hosts or credentials are touched.

import Foundation
import XCTest
@testable import MyrmMobileKit

private final class LandingTransport: HTTPTransport, @unchecked Sendable {
    private let response: HttpResponse
    private let lock = NSLock()
    private var recorded: [HttpRequestSpec] = []

    init(response: HttpResponse) {
        self.response = response
    }

    var requests: [HttpRequestSpec] {
        lock.lock()
        defer { lock.unlock() }
        return recorded
    }

    func send(_ spec: HttpRequestSpec) async throws -> HttpResponse {
        append(spec)
        return response
    }

    private func append(_ spec: HttpRequestSpec) {
        lock.lock()
        recorded.append(spec)
        lock.unlock()
    }

    func openStream(_ spec: HttpRequestSpec) async throws -> HTTPStreamResponse {
        throw TransportError.disconnected("stream not used in landing tests")
    }
}

final class HostRegistryTests: XCTestCase {
    private func makeRegistry(
        credentials: MemoryCredentialStore = MemoryCredentialStore(),
        hostStore: MemoryHostStore = MemoryHostStore()
    ) -> HostRegistry {
        HostRegistry(
            credentials: credentials,
            hostStore: hostStore,
            transportFactory: { FailingTransport() }
        )
    }

    func testAddHostPersistsRecordAndCredentialsWithoutPairingLink() throws {
        let credentials = MemoryCredentialStore()
        let hostStore = MemoryHostStore()
        let registry = makeRegistry(credentials: credentials, hostStore: hostStore)
        let token = TestFixtures.pairToken(jti: "host-a-jti")
        let link = TestFixtures.pairingLink(origin: "https://phone.example", token: token)
        let record = try registry.addHost(pairingLink: link, displayName: "Phone Host")

        XCTAssertEqual(record.displayName, "Phone Host")
        XCTAssertEqual(record.baseURL, "https://phone.example")
        XCTAssertEqual(record.channelCode, "publicTunnel")
        XCTAssertEqual(record.projects, [])
        let fingerprint = try XCTUnwrap(record.publicKeyFingerprint)
        XCTAssertEqual(fingerprint.split(separator: " ").count, 4)
        XCTAssertTrue(fingerprint.range(of: "^[0-9a-f]{4}( [0-9a-f]{4}){3}$", options: .regularExpression) != nil)
        XCTAssertEqual(record.pairTokenExpiresAt, 1_900_000_000)
        XCTAssertEqual(registry.hosts().map(\.profileID), [record.profileID])

        let encodedRecord = String(decoding: try JSONEncoder().encode(record), as: UTF8.self)
        XCTAssertFalse(encodedRecord.contains(token))
        XCTAssertFalse(encodedRecord.contains("pair="))
        XCTAssertFalse(encodedRecord.contains("e2ee="))

        let keys = credentials.snapshot().keys
        let prefix = "\(record.profileID):myrm-mobile-core:\(record.profileID):"
        XCTAssertTrue(keys.contains("\(prefix)pair_token"))
        XCTAssertTrue(keys.contains("\(prefix)desktop_public_key"))
        XCTAssertEqual(hostStore.loadHosts(), [record])
    }

    func testFingerprintMatchesDesktopSha512Vector() {
        let zeroKey = TestFixtures.fakeDesktopKey(seed: 0)
        XCTAssertEqual(
            HostIdentity.publicKeyFingerprint(publicKeyB64: zeroKey),
            "5046 adc1 dba8 3886"
        )
        XCTAssertNil(HostIdentity.publicKeyFingerprint(publicKeyB64: "not-base64"))
    }

    func testSelfHostedRelayLandingIsValidatedBeforePersistingHost() async throws {
        let cookie = "myrm_device=abcdefghijklmnopqrstuv; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax; Secure"
        let transport = LandingTransport(response: HttpResponse(
            status: 302,
            headers: [
                HttpHeader(name: "location", value: "/mobile"),
                HttpHeader(name: "set-cookie", value: cookie),
            ],
            body: Data()
        ))
        let registry = HostRegistry(
            credentials: MemoryCredentialStore(),
            hostStore: MemoryHostStore(),
            transportFactory: { transport }
        )
        let link = "https://relay.example/d/abcdefghijklmnopqrstuv/mobile#e2ee=\(TestFixtures.fakeDesktopKey())&pair=\(TestFixtures.pairToken())"
        let record = try await registry.addHostValidatingRelay(pairingLink: link)
        XCTAssertEqual(record.channelCode, "selfHostedRelay")
        XCTAssertEqual(record.relayDeviceID, "abcdefghijklmnopqrstuv")
        XCTAssertEqual(record.baseURL, "https://relay.example")
        XCTAssertEqual(transport.requests.count, 1)
        XCTAssertEqual(transport.requests[0].method, "GET")
        XCTAssertEqual(transport.requests[0].url, "https://relay.example/d/abcdefghijklmnopqrstuv/mobile")
        XCTAssertEqual(transport.requests[0].followRedirects, false)
    }

    func testInvalidRelayLandingRejectsPairingWithoutPersistingHost() async throws {
        let transport = LandingTransport(response: HttpResponse(status: 200, headers: [], body: Data()))
        let registry = HostRegistry(
            credentials: MemoryCredentialStore(),
            hostStore: MemoryHostStore(),
            transportFactory: { transport }
        )
        let link = "https://relay.example/d/abcdefghijklmnopqrstuv/mobile#e2ee=\(TestFixtures.fakeDesktopKey())&pair=\(TestFixtures.pairToken())"
        do {
            _ = try await registry.addHostValidatingRelay(pairingLink: link)
            XCTFail("200 landing must be rejected")
        } catch let error as CoreError {
            guard case .InvalidLanding = error else {
                XCTFail("expected InvalidLanding, got \(error)")
                return
            }
        }
        XCTAssertTrue(registry.hosts().isEmpty)
    }

    func testNonRelayLinkSkipsLandingValidation() async throws {
        let transport = LandingTransport(response: HttpResponse(status: 500, headers: [], body: Data()))
        let registry = HostRegistry(
            credentials: MemoryCredentialStore(),
            hostStore: MemoryHostStore(),
            transportFactory: { transport }
        )
        let record = try await registry.addHostValidatingRelay(pairingLink: TestFixtures.pairingLink())
        XCTAssertEqual(record.channelCode, "publicTunnel")
        XCTAssertTrue(transport.requests.isEmpty)
    }

    func testAddHostRejectsLinksWithoutKeyOrToken() throws {
        let registry = makeRegistry()
        let keyOnly = "https://phone.example/mobile#e2ee=\(TestFixtures.fakeDesktopKey())"
        XCTAssertThrowsError(try registry.addHost(pairingLink: keyOnly)) { error in
            XCTAssertEqual(error as? HostRegistryError, .missingPairToken)
        }
        let tokenOnly = "https://phone.example/mobile#pair=\(TestFixtures.pairToken())"
        XCTAssertThrowsError(try registry.addHost(pairingLink: tokenOnly)) { error in
            XCTAssertEqual(error as? HostRegistryError, .missingDesktopKey)
        }
        XCTAssertThrowsError(try registry.addHost(pairingLink: "not-a-url")) { error in
            guard case .invalidLink = error as? HostRegistryError else {
                XCTFail("expected invalidLink, got \(error)")
                return
            }
        }
        XCTAssertTrue(registry.hosts().isEmpty)
    }

    func testSelectingSameHostReusesSession() throws {
        let registry = makeRegistry()
        let record = try registry.addHost(pairingLink: TestFixtures.pairingLink())
        let first = try registry.selectHost(id: record.profileID)
        let second = try registry.selectHost(id: record.profileID)
        XCTAssertTrue(first === second)
        XCTAssertTrue(first.isActive)
        XCTAssertEqual(registry.activeHostID(), record.profileID)
        XCTAssertTrue(try registry.restoreActiveHost() === first)
    }

    func testSwitchingHostClosesPreviousSessionAndClearsApprovals() throws {
        let credentials = MemoryCredentialStore()
        let registry = makeRegistry(credentials: credentials)
        let hostA = try registry.addHost(
            pairingLink: TestFixtures.pairingLink(origin: "https://a.example", token: TestFixtures.pairToken(jti: "a"))
        )
        let hostB = try registry.addHost(
            pairingLink: TestFixtures.pairingLink(origin: "https://b.example", token: TestFixtures.pairToken(jti: "b"))
        )
        XCTAssertNotEqual(hostA.profileID, hostB.profileID)

        let sessionA = try registry.selectHost(id: hostA.profileID)
        _ = try sessionA.approvals.ingest(eventBlock: TestFixtures.approvalEventBlock())
        XCTAssertEqual(sessionA.approvals.pendingBatches().count, 1)

        let sessionB = try registry.selectHost(id: hostB.profileID)
        XCTAssertFalse(sessionA.isActive)
        XCTAssertTrue(sessionA.approvals.pendingBatches().isEmpty)
        XCTAssertTrue(sessionB.isActive)
        XCTAssertEqual(sessionB.record.profileID, hostB.profileID)
        XCTAssertEqual(registry.activeHostID(), hostB.profileID)
        XCTAssertEqual(registry.currentSession()?.record.profileID, hostB.profileID)

        let keys = credentials.snapshot().keys
        XCTAssertTrue(keys.contains { $0.hasPrefix("\(hostA.profileID):myrm-mobile-core:") })
        XCTAssertTrue(keys.contains { $0.hasPrefix("\(hostB.profileID):myrm-mobile-core:") })
    }

    func testRepairingActiveHostClosesOldSessionAndUsesNewToken() throws {
        let registry = makeRegistry()
        let oldToken = TestFixtures.pairToken(jti: "old-jti")
        let oldRecord = try registry.addHost(
            pairingLink: TestFixtures.pairingLink(origin: "https://phone.example", token: oldToken)
        )
        let oldSession = try registry.selectHost(id: oldRecord.profileID)
        XCTAssertEqual(oldSession.client.pairTokenClaims()?.jti, "old-jti")

        let newToken = TestFixtures.pairToken(jti: "new-jti")
        let newRecord = try registry.addHost(
            pairingLink: TestFixtures.pairingLink(origin: "https://phone.example", token: newToken)
        )
        XCTAssertEqual(newRecord.profileID, oldRecord.profileID)
        XCTAssertFalse(oldSession.isActive)
        XCTAssertNil(registry.activeHostID())

        let newSession = try registry.selectHost(id: newRecord.profileID)
        XCTAssertFalse(newSession === oldSession)
        XCTAssertEqual(newSession.client.pairTokenClaims()?.jti, "new-jti")
    }

    func testUpdatePairTokenExpiryPersists() throws {
        let registry = makeRegistry()
        let record = try registry.addHost(pairingLink: TestFixtures.pairingLink())
        let updated = try registry.updatePairTokenExpiry(
            hostID: record.profileID,
            expiresAt: 1_950_000_000
        )
        XCTAssertEqual(updated.pairTokenExpiresAt, 1_950_000_000)
        XCTAssertEqual(registry.host(id: record.profileID)?.pairTokenExpiresAt, 1_950_000_000)
        XCTAssertThrowsError(try registry.updatePairTokenExpiry(hostID: "missing", expiresAt: nil)) { error in
            XCTAssertEqual(error as? HostRegistryError, .unknownHost("missing"))
        }
    }

    func testRemovingActiveHostClearsRecordAndCredentials() throws {
        let credentials = MemoryCredentialStore()
        let registry = makeRegistry(credentials: credentials)
        let hostA = try registry.addHost(pairingLink: TestFixtures.pairingLink(origin: "https://a.example"))
        let hostB = try registry.addHost(pairingLink: TestFixtures.pairingLink(origin: "https://b.example"))
        let sessionB = try registry.selectHost(id: hostB.profileID)
        XCTAssertTrue(sessionB.isActive)
        let scopedB = NamespacedCredentialStore(base: credentials, namespace: hostB.profileID)
        scopedB.save(
            key: HostTokenVault.hubTokenKey,
            value: TestFixtures.pairToken(purpose: "mobile_hub_list", jti: "hub-b")
        )
        scopedB.save(key: HostTokenVault.chatTokensKey, value: "{}")

        registry.removeHost(id: hostB.profileID)
        XCTAssertFalse(sessionB.isActive)
        XCTAssertNil(registry.activeHostID())
        XCTAssertNil(registry.currentSession())
        XCTAssertEqual(registry.hosts().map(\.profileID), [hostA.profileID])
        let keys = credentials.snapshot().keys
        XCTAssertFalse(keys.contains { $0.hasPrefix("\(hostB.profileID):") })
        XCTAssertTrue(keys.contains { $0.hasPrefix("\(hostA.profileID):myrm-mobile-core:") })
        XCTAssertNil(try registry.restoreActiveHost())
    }

    func testUnknownHostAndProjectValidation() throws {
        let registry = makeRegistry()
        XCTAssertThrowsError(try registry.selectHost(id: "missing")) { error in
            XCTAssertEqual(error as? HostRegistryError, .unknownHost("missing"))
        }
        let record = try registry.addHost(pairingLink: TestFixtures.pairingLink())
        let updated = try registry.updateProjects(
            hostID: record.profileID,
            projects: [RegisteredProject(id: "project-1", name: "Notes")]
        )
        XCTAssertEqual(updated.projects, [ProjectSummary(id: "project-1", name: "Notes")])
        XCTAssertEqual(updated.profile.registeredProjects.map(\.id), ["project-1"])
        XCTAssertThrowsError(try registry.updateProjects(
            hostID: record.profileID,
            projects: [RegisteredProject(id: "bad/id", name: "Bad")]
        )) { error in
            guard case .invalidProfile = error as? HostRegistryError else {
                XCTFail("expected invalidProfile, got \(error)")
                return
            }
        }
    }
}
