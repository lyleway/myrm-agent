// [INPUT] UniFFI `CredentialStore` callback interface and host-injected secure storage backends.
// [OUTPUT] `CredentialBackend`, `MemoryCredentialStore`, `NamespacedCredentialStore`.
// [POS] Credential abstraction used by the Rust core, tests and the per-host namespace layer.

import Foundation

/// Storage primitives a host implements once; Rust keys already carry `myrm-mobile-core:<profile>:<field>`.
public protocol CredentialBackend: AnyObject, Sendable {
    func load(key: String) -> String?
    func save(key: String, value: String)
    func delete(key: String)
}

/// Thread-safe in-memory store used by tests and previews; never persisted to disk.
public final class MemoryCredentialStore: CredentialStore, CredentialBackend, @unchecked Sendable {
    private let lock = NSLock()
    private var values: [String: String] = [:]

    public init() {}

    public func load(key: String) -> String? {
        lock.lock()
        defer { lock.unlock() }
        return values[key]
    }

    public func save(key: String, value: String) {
        lock.lock()
        values[key] = value
        lock.unlock()
    }

    public func delete(key: String) {
        lock.lock()
        values.removeValue(forKey: key)
        lock.unlock()
    }

    public func snapshot() -> [String: String] {
        lock.lock()
        defer { lock.unlock() }
        return values
    }

    public func removeAll() {
        lock.lock()
        values.removeAll()
        lock.unlock()
    }
}

/// Prefixes every key so two hosts never observe each other's tokens even when profile ids collide.
public final class NamespacedCredentialStore: CredentialStore, CredentialBackend, @unchecked Sendable {
    private let base: CredentialBackend
    private let namespace: String

    public init(base: CredentialBackend, namespace: String) {
        self.base = base
        self.namespace = namespace
    }

    private func scopedKey(_ key: String) -> String {
        "\(namespace):\(key)"
    }

    public func load(key: String) -> String? {
        base.load(key: scopedKey(key))
    }

    public func save(key: String, value: String) {
        base.save(key: scopedKey(key), value: value)
    }

    public func delete(key: String) {
        base.delete(key: scopedKey(key))
    }

    public func delete(keys: [String]) {
        for key in keys {
            base.delete(key: scopedKey(key))
        }
    }
}
