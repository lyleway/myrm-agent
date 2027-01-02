// [INPUT] Apple Security keychain APIs and the `CredentialBackend` contract.
// [OUTPUT] `KeychainAccessibility`, `KeychainClient`, `SecItemKeychainClient`, `KeychainCredentialStore`.
// [POS] Production Keychain adapter for `CredentialStore`; injectable backend keeps contract tests off the live keychain.

import Foundation
import Security

public enum KeychainAccessibility: Sendable, Equatable {
    /// Available after first unlock so the notification extension can read host state while the screen is locked.
    case afterFirstUnlockThisDeviceOnly
    /// Available only while the device is unlocked.
    case whenUnlockedThisDeviceOnly

    var secAttribute: CFString {
        switch self {
        case .afterFirstUnlockThisDeviceOnly:
            return kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        case .whenUnlockedThisDeviceOnly:
            return kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        }
    }
}

/// Minimal keychain surface; tests substitute a deterministic fake.
public protocol KeychainClient: Sendable {
    func read(service: String, account: String) -> String?
    func write(
        service: String,
        account: String,
        value: String,
        accessibility: KeychainAccessibility
    ) -> Bool
    func remove(service: String, account: String) -> Bool
}

public struct SecItemKeychainClient: KeychainClient {
    private let useDataProtectionKeychain: Bool

    public init(useDataProtectionKeychain: Bool = true) {
        self.useDataProtectionKeychain = useDataProtectionKeychain
    }

    private func baseQuery(service: String, account: String) -> [String: Any] {
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        if useDataProtectionKeychain {
            query[kSecUseDataProtectionKeychain as String] = true
        }
        return query
    }

    public func read(service: String, account: String) -> String? {
        guard !service.isEmpty, !account.isEmpty else { return nil }
        var query = baseQuery(service: service, account: account)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        guard status == errSecSuccess, let data = item as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    public func write(
        service: String,
        account: String,
        value: String,
        accessibility: KeychainAccessibility
    ) -> Bool {
        guard !service.isEmpty, !account.isEmpty, let data = value.data(using: .utf8) else {
            return false
        }
        let query = baseQuery(service: service, account: account)
        // Accessibility is fixed when the item is first added; updates only replace the value.
        let updateAttributes: [String: Any] = [
            kSecValueData as String: data,
        ]
        let updateStatus = SecItemUpdate(query as CFDictionary, updateAttributes as CFDictionary)
        if updateStatus == errSecSuccess {
            return true
        }
        guard updateStatus == errSecItemNotFound else { return false }
        var addQuery = query
        addQuery[kSecValueData as String] = data
        addQuery[kSecAttrAccessible as String] = accessibility.secAttribute
        return SecItemAdd(addQuery as CFDictionary, nil) == errSecSuccess
    }

    public func remove(service: String, account: String) -> Bool {
        guard !service.isEmpty, !account.isEmpty else { return false }
        let query = baseQuery(service: service, account: account)
        let status = SecItemDelete(query as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }
}

/// Keychain-backed `CredentialStore` with a per-host namespace prefix.
public final class KeychainCredentialStore: CredentialStore, CredentialBackend, @unchecked Sendable {
    public static let defaultService = "com.myrmagent.mobile.credentials"

    private let service: String
    private let namespace: String
    private let accessibility: KeychainAccessibility
    private let client: KeychainClient

    public init(
        service: String = KeychainCredentialStore.defaultService,
        namespace: String = "",
        accessibility: KeychainAccessibility = .afterFirstUnlockThisDeviceOnly,
        client: KeychainClient = SecItemKeychainClient()
    ) {
        self.service = service
        self.namespace = namespace
        self.accessibility = accessibility
        self.client = client
    }

    private func account(for key: String) -> String {
        namespace.isEmpty ? key : "\(namespace):\(key)"
    }

    public func load(key: String) -> String? {
        client.read(service: service, account: account(for: key))
    }

    public func save(key: String, value: String) {
        _ = client.write(
            service: service,
            account: account(for: key),
            value: value,
            accessibility: accessibility
        )
    }

    public func delete(key: String) {
        _ = client.remove(service: service, account: account(for: key))
    }
}
