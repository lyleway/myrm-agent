// [INPUT] `HostTokenVault`, `HostSession` token activation and test fixtures.
// [OUTPUT] XCTest coverage for hub/chat token persistence, restoration, refresh updates and namespace isolation.
// [POS] Pure unit tests with an offline transport; verifies hub listing stays reachable after chat control tokens.

import Foundation
import XCTest
@testable import MyrmMobileKit

final class HostTokenVaultTests: XCTestCase {
    private let profileID = "host-vault"

    private func makeSession(
        credentials: MemoryCredentialStore,
        coreToken: String
    ) throws -> (HostSession, MobileClient, NamespacedCredentialStore) {
        let record = HostRecord(
            profileID: profileID,
            displayName: "Vault Host",
            baseURL: "https://phone.example",
            channelCode: "publicTunnel",
            relayDeviceID: nil,
            projects: [],
            publicKeyFingerprint: nil,
            pairTokenExpiresAt: nil
        )
        let scoped = NamespacedCredentialStore(base: credentials, namespace: profileID)
        let client = try MobileClient(profile: record.profile, credentials: scoped)
        client.storePairToken(token: coreToken)
        let session = HostSession(
            record: record,
            client: client,
            transport: FailingTransport(),
            credentials: scoped
        )
        return (session, client, scoped)
    }

    func testHubTokenIsRestoredAfterChatControlToken() throws {
        let credentials = MemoryCredentialStore()
        let hubToken = TestFixtures.pairToken(purpose: "mobile_hub_list", jti: "hub-jti")
        let chatToken = TestFixtures.pairToken(chatID: "chat-1", purpose: "mobile_hub", jti: "chat-jti")
        let (session, client, _) = try makeSession(credentials: credentials, coreToken: hubToken)

        XCTAssertEqual(client.pairTokenClaims()?.jti, "hub-jti")
        client.storePairToken(token: chatToken)
        XCTAssertEqual(client.pairTokenClaims()?.jti, "chat-jti")

        XCTAssertTrue(session.activateHubToken())
        XCTAssertEqual(client.pairTokenClaims()?.jti, "hub-jti")
        XCTAssertEqual(client.pairTokenClaims()?.purpose, "mobile_hub_list")
    }

    func testSavedChatTokenIsReusedWithoutMinting() async throws {
        let credentials = MemoryCredentialStore()
        let hubToken = TestFixtures.pairToken(purpose: "mobile_hub_list", jti: "hub-jti")
        let chatTwoToken = TestFixtures.pairToken(chatID: "chat-2", purpose: "mobile_hub", jti: "chat-two-jti")
        let scoped = NamespacedCredentialStore(base: credentials, namespace: profileID)
        let vault = HostTokenVault(store: scoped, profileID: profileID)
        vault.rememberHubToken(hubToken)
        vault.rememberChatToken(chatTwoToken, chatID: "chat-2")

        let (session, client, _) = try makeSession(credentials: credentials, coreToken: hubToken)
        try await session.activateChatToken(for: "chat-2")
        XCTAssertEqual(client.pairTokenClaims()?.jti, "chat-two-jti")
        XCTAssertEqual(client.pairTokenClaims()?.chatId, "chat-2")

        XCTAssertTrue(session.activateHubToken())
        XCTAssertEqual(client.pairTokenClaims()?.jti, "hub-jti")
    }

    func testHubChatAHubChatBHubSequence() async throws {
        let credentials = MemoryCredentialStore()
        let hubToken = TestFixtures.pairToken(purpose: "mobile_hub_list", jti: "hub-seq")
        let chatAToken = TestFixtures.pairToken(chatID: "chat-a", purpose: "mobile_hub", jti: "chat-a")
        let chatBToken = TestFixtures.pairToken(chatID: "chat-b", purpose: "mobile_hub", jti: "chat-b")
        let scoped = NamespacedCredentialStore(base: credentials, namespace: profileID)
        let vault = HostTokenVault(store: scoped, profileID: profileID)
        vault.rememberHubToken(hubToken)
        vault.rememberChatToken(chatAToken, chatID: "chat-a")
        vault.rememberChatToken(chatBToken, chatID: "chat-b")
        let (session, client, _) = try makeSession(credentials: credentials, coreToken: hubToken)

        try await session.activateChatToken(for: "chat-a")
        XCTAssertEqual(client.pairTokenClaims()?.jti, "chat-a")
        XCTAssertTrue(session.activateHubToken())
        XCTAssertEqual(client.pairTokenClaims()?.jti, "hub-seq")
        try await session.activateChatToken(for: "chat-b")
        XCTAssertEqual(client.pairTokenClaims()?.jti, "chat-b")
        XCTAssertTrue(session.activateHubToken())
        XCTAssertEqual(client.pairTokenClaims()?.jti, "hub-seq")
        XCTAssertEqual(vault.savedHubToken(), hubToken)
    }

    func testRefreshedTokensReplaceVaultEntries() {
        let credentials = MemoryCredentialStore()
        let scoped = NamespacedCredentialStore(base: credentials, namespace: profileID)
        let vault = HostTokenVault(store: scoped, profileID: profileID)
        let hubOne = TestFixtures.pairToken(purpose: "mobile_hub_list", jti: "hub-one")
        let hubTwo = TestFixtures.pairToken(purpose: "mobile_hub_list", jti: "hub-two")
        vault.rememberHubToken(hubOne)
        XCTAssertEqual(vault.savedHubToken(), hubOne)
        vault.rememberRefreshedToken(hubTwo)
        XCTAssertEqual(vault.savedHubToken(), hubTwo)

        let chatOne = TestFixtures.pairToken(chatID: "chat-1", purpose: "mobile_hub", jti: "chat-one")
        let chatTwo = TestFixtures.pairToken(chatID: "chat-1", purpose: "mobile_hub", jti: "chat-two")
        vault.rememberChatToken(chatOne, chatID: "chat-1")
        vault.rememberRefreshedToken(chatTwo)
        XCTAssertEqual(vault.savedChatToken(chatID: "chat-1"), chatTwo)
    }

    func testVaultNamespacesAreIsolatedAndRemovable() {
        let credentials = MemoryCredentialStore()
        let storeA = NamespacedCredentialStore(base: credentials, namespace: "host-a")
        let storeB = NamespacedCredentialStore(base: credentials, namespace: "host-b")
        let vaultA = HostTokenVault(store: storeA, profileID: "host-a")
        let vaultB = HostTokenVault(store: storeB, profileID: "host-b")
        let tokenA = TestFixtures.pairToken(purpose: "mobile_hub_list", jti: "a-hub")
        let tokenB = TestFixtures.pairToken(purpose: "mobile_hub_list", jti: "b-hub")
        vaultA.rememberHubToken(tokenA)
        vaultB.rememberHubToken(tokenB)

        XCTAssertEqual(vaultA.savedHubToken(), tokenA)
        XCTAssertEqual(vaultB.savedHubToken(), tokenB)

        vaultA.removeAll()
        XCTAssertNil(vaultA.savedHubToken())
        XCTAssertEqual(vaultB.savedHubToken(), tokenB)
    }
}
