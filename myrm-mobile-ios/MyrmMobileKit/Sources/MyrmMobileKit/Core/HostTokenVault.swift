// [INPUT] Per-host `CredentialBackend`, raw pair-token claims and `MobileClient` token storage.
// [OUTPUT] `HostTokenVault` persisting hub-list and per-chat control tokens inside the host namespace.
// [POS] Keeps the hub list usable after opening a chat; all tokens remain in Keychain under the host namespace.

import Foundation

public final class HostTokenVault: @unchecked Sendable {
    public static let hubTokenKey = "myrm-mobile-ui:hub_list_token"
    public static let chatTokensKey = "myrm-mobile-ui:chat_tokens"

    private let store: CredentialBackend
    private let profileID: String
    private let lock = NSRecursiveLock()

    public init(store: CredentialBackend, profileID: String) {
        self.store = store
        self.profileID = profileID
    }

    private var corePairTokenKey: String {
        "myrm-mobile-core:\(profileID):pair_token"
    }

    /// Seeds saved tokens from the core's persisted token without removing it.
    public func seedFromCoreStore() {
        lock.lock()
        defer { lock.unlock() }
        guard let token = store.load(key: corePairTokenKey), !token.isEmpty else { return }
        remember(token: token)
    }

    public func savedHubToken() -> String? {
        lock.lock()
        defer { lock.unlock() }
        guard let token = store.load(key: Self.hubTokenKey), !token.isEmpty else { return nil }
        return token
    }

    public func savedChatToken(chatID: String) -> String? {
        lock.lock()
        defer { lock.unlock() }
        guard let token = chatTokenMap()[chatID], !token.isEmpty else { return nil }
        return token
    }

    public func rememberHubToken(_ token: String) {
        lock.lock()
        remember(token: token)
        lock.unlock()
    }

    public func rememberChatToken(_ token: String, chatID: String) {
        lock.lock()
        var map = chatTokenMap()
        map[chatID] = token
        saveChatTokenMap(map)
        lock.unlock()
    }

    public func rememberRefreshedToken(_ token: String) {
        lock.lock()
        remember(token: token)
        lock.unlock()
    }

    public func removeAll() {
        lock.lock()
        store.delete(key: Self.hubTokenKey)
        store.delete(key: Self.chatTokensKey)
        lock.unlock()
    }

    private func remember(token: String) {
        guard !token.isEmpty, let claims = parsePairTokenClaims(token: token) else { return }
        if claims.purpose == "mobile_hub_list" {
            store.save(key: Self.hubTokenKey, value: token)
        } else if claims.purpose == "mobile_hub", let chatID = claims.chatId, !chatID.isEmpty {
            var map = chatTokenMap()
            map[chatID] = token
            saveChatTokenMap(map)
        }
    }

    private func chatTokenMap() -> [String: String] {
        guard let raw = store.load(key: Self.chatTokensKey),
              let data = raw.data(using: .utf8),
              let map = try? JSONDecoder().decode([String: String].self, from: data)
        else {
            return [:]
        }
        return map
    }

    private func saveChatTokenMap(_ map: [String: String]) {
        guard let data = try? JSONEncoder().encode(map),
              let text = String(data: data, encoding: .utf8)
        else {
            return
        }
        store.save(key: Self.chatTokensKey, value: text)
    }
}
