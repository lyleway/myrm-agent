// [INPUT] `MemoryCredentialStore`, `NamespacedCredentialStore`, `KeychainCredentialStore` and a fake keychain client.
// [OUTPUT] XCTest coverage for credential storage and Keychain adapter contracts.
// [POS] Pure unit tests; no live keychain or network access.

import Foundation
import XCTest
@testable import MyrmMobileKit

private final class FakeKeychainClient: KeychainClient, @unchecked Sendable {
    struct WriteCall: Equatable {
        let service: String
        let account: String
        let value: String
        let accessibility: KeychainAccessibility
    }

    private let lock = NSLock()
    private var storage: [String: String] = [:]
    private var writes: [WriteCall] = []
    private var removedAccounts: [String] = []

    var recordedWrites: [WriteCall] {
        lock.lock()
        defer { lock.unlock() }
        return writes
    }

    var removed: [String] {
        lock.lock()
        defer { lock.unlock() }
        return removedAccounts
    }

    func read(service: String, account: String) -> String? {
        lock.lock()
        defer { lock.unlock() }
        return storage["\(service)|\(account)"]
    }

    func write(
        service: String,
        account: String,
        value: String,
        accessibility: KeychainAccessibility
    ) -> Bool {
        lock.lock()
        storage["\(service)|\(account)"] = value
        writes.append(WriteCall(
            service: service,
            account: account,
            value: value,
            accessibility: accessibility
        ))
        lock.unlock()
        return true
    }

    func remove(service: String, account: String) -> Bool {
        lock.lock()
        storage.removeValue(forKey: "\(service)|\(account)")
        removedAccounts.append(account)
        lock.unlock()
        return true
    }
}

final class CredentialStoreTests: XCTestCase {
    func testMemoryStoreRoundTripAndOverwrite() {
        let store = MemoryCredentialStore()
        XCTAssertNil(store.load(key: "missing"))
        store.save(key: "k", value: "v1")
        store.save(key: "k", value: "v2")
        XCTAssertEqual(store.load(key: "k"), "v2")
        store.delete(key: "k")
        XCTAssertNil(store.load(key: "k"))
        store.save(key: "a", value: "1")
        store.removeAll()
        XCTAssertTrue(store.snapshot().isEmpty)
    }

    func testNamespacedStoresAreIsolated() {
        let base = MemoryCredentialStore()
        let hostA = NamespacedCredentialStore(base: base, namespace: "host-a")
        let hostB = NamespacedCredentialStore(base: base, namespace: "host-b")
        hostA.save(key: "myrm-mobile-core:host-a:pair_token", value: "token-a")
        hostB.save(key: "myrm-mobile-core:host-b:pair_token", value: "token-b")
        XCTAssertEqual(hostA.load(key: "myrm-mobile-core:host-a:pair_token"), "token-a")
        XCTAssertNil(hostB.load(key: "myrm-mobile-core:host-a:pair_token"))
        XCTAssertEqual(hostB.load(key: "myrm-mobile-core:host-b:pair_token"), "token-b")
        hostA.delete(keys: ["myrm-mobile-core:host-a:pair_token"])
        XCTAssertNil(hostA.load(key: "myrm-mobile-core:host-a:pair_token"))
        XCTAssertEqual(hostB.load(key: "myrm-mobile-core:host-b:pair_token"), "token-b")
    }

    func testKeychainAdapterMapsServiceAccountAndAccessibility() {
        let fake = FakeKeychainClient()
        let store = KeychainCredentialStore(
            service: "com.myrmagent.mobile.tests",
            namespace: "host-1",
            accessibility: .whenUnlockedThisDeviceOnly,
            client: fake
        )
        let key = "myrm-mobile-core:host-1:desktop_public_key"
        store.save(key: key, value: "key-material")
        XCTAssertEqual(store.load(key: key), "key-material")
        XCTAssertEqual(fake.recordedWrites.count, 1)
        let write = fake.recordedWrites[0]
        XCTAssertEqual(write.service, "com.myrmagent.mobile.tests")
        XCTAssertEqual(write.account, "host-1:\(key)")
        XCTAssertEqual(write.value, "key-material")
        XCTAssertEqual(write.accessibility, .whenUnlockedThisDeviceOnly)

        store.delete(key: key)
        XCTAssertNil(store.load(key: key))
        XCTAssertEqual(fake.removed, ["host-1:\(key)"])
    }

    func testKeychainAdapterDefaultsToBackgroundAccessibleService() {
        let fake = FakeKeychainClient()
        let store = KeychainCredentialStore(client: fake)
        store.save(key: "global-key", value: "value")
        XCTAssertEqual(fake.recordedWrites[0].service, KeychainCredentialStore.defaultService)
        XCTAssertEqual(fake.recordedWrites[0].account, "global-key")
        XCTAssertEqual(fake.recordedWrites[0].accessibility, .afterFirstUnlockThisDeviceOnly)
        XCTAssertEqual(store.load(key: "global-key"), "value")
    }
}
