// [INPUT] UniFFI `PairingLinkInfo`, `HostProfile`, `RegisteredProject`, `MobileChannel`.
// [OUTPUT] Deterministic host ids, profile construction, public-key fingerprints and project summaries.
// [POS] Pure host-identity helpers; never persists pairing links, pair tokens or desktop keys.

import CryptoKit
import Foundation

public struct ProjectSummary: Codable, Equatable, Hashable, Identifiable, Sendable {
    public let id: String
    public let name: String

    public init(id: String, name: String) {
        self.id = id
        self.name = name
    }
}

public enum HostIdentity {
    public static func channelCode(_ channel: MobileChannel) -> String {
        switch channel {
        case .lan:
            return "lan"
        case .tailscale:
            return "tailscale"
        case .publicTunnel:
            return "publicTunnel"
        case .selfHostedRelay:
            return "selfHostedRelay"
        }
    }

    public static func channel(fromCode code: String) -> MobileChannel {
        switch code {
        case "lan":
            return .lan
        case "tailscale":
            return .tailscale
        case "selfHostedRelay":
            return .selfHostedRelay
        default:
            return .publicTunnel
        }
    }

    /// Stable id scoped by origin, channel and relay device id so a moved host becomes a new record.
    public static func profileID(for info: PairingLinkInfo) -> String {
        let seed = "\(info.origin)|\(channelCode(info.channel))|\(info.relayDeviceId ?? "")"
        let digest = SHA256.hash(data: Data(seed.utf8))
        let hex = digest.prefix(8).map { String(format: "%02x", $0) }.joined()
        return "host-\(hex)"
    }

    public static func profile(
        from info: PairingLinkInfo,
        profileID: String? = nil,
        projects: [RegisteredProject] = []
    ) -> HostProfile {
        HostProfile(
            profileId: profileID ?? self.profileID(for: info),
            baseUrl: info.origin,
            channel: info.channel,
            relayDeviceId: info.relayDeviceId,
            registeredProjects: projects
        )
    }

    /// Desktop-compatible fingerprint: SHA-512 of the pinned key, first 8 bytes as 4-char lowercase hex groups.
    public static func publicKeyFingerprint(publicKeyB64: String) -> String? {
        guard let keyData = decodeBase64URL(publicKeyB64), keyData.count == 32 else { return nil }
        let digest = SHA512.hash(data: keyData)
        let hex = digest.prefix(8).map { String(format: "%02x", $0) }.joined()
        var groups: [String] = []
        var index = hex.startIndex
        while index < hex.endIndex {
            let end = hex.index(index, offsetBy: 4, limitedBy: hex.endIndex) ?? hex.endIndex
            groups.append(String(hex[index..<end]))
            index = end
        }
        return groups.joined(separator: " ")
    }

    public static func displayName(for info: PairingLinkInfo) -> String {
        if let host = URLComponents(string: info.origin)?.host, !host.isEmpty {
            return host
        }
        return info.origin
    }

    public static func projectSummaries(_ projects: [RegisteredProject]) -> [ProjectSummary] {
        projects.map { ProjectSummary(id: $0.id, name: $0.name) }
    }

    private static func decodeBase64URL(_ value: String) -> Data? {
        var base64 = value
            .replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/")
        let remainder = base64.count % 4
        if remainder != 0 {
            base64.append(String(repeating: "=", count: 4 - remainder))
        }
        return Data(base64Encoded: base64)
    }
}

public struct HostRecord: Codable, Equatable, Identifiable, Sendable {
    public let profileID: String
    public let displayName: String
    public let baseURL: String
    public let channelCode: String
    public let relayDeviceID: String?
    public let projects: [ProjectSummary]
    public let publicKeyFingerprint: String?
    public let pairTokenExpiresAt: Int64?

    public var id: String { profileID }

    public init(
        profileID: String,
        displayName: String,
        baseURL: String,
        channelCode: String,
        relayDeviceID: String?,
        projects: [ProjectSummary],
        publicKeyFingerprint: String?,
        pairTokenExpiresAt: Int64?
    ) {
        self.profileID = profileID
        self.displayName = displayName
        self.baseURL = baseURL
        self.channelCode = channelCode
        self.relayDeviceID = relayDeviceID
        self.projects = projects
        self.publicKeyFingerprint = publicKeyFingerprint
        self.pairTokenExpiresAt = pairTokenExpiresAt
    }

    public var profile: HostProfile {
        HostProfile(
            profileId: profileID,
            baseUrl: baseURL,
            channel: HostIdentity.channel(fromCode: channelCode),
            relayDeviceId: relayDeviceID,
            registeredProjects: projects.map { RegisteredProject(id: $0.id, name: $0.name) }
        )
    }
}

public protocol HostStore: Sendable {
    func loadHosts() -> [HostRecord]
    func saveHosts(_ hosts: [HostRecord])
    func loadActiveHostID() -> String?
    func saveActiveHostID(_ id: String?)
}

public final class MemoryHostStore: HostStore, @unchecked Sendable {
    private let lock = NSLock()
    private var hosts: [HostRecord]
    private var activeID: String?

    public init(hosts: [HostRecord] = [], activeID: String? = nil) {
        self.hosts = hosts
        self.activeID = activeID
    }

    public func loadHosts() -> [HostRecord] {
        lock.lock()
        defer { lock.unlock() }
        return hosts
    }

    public func saveHosts(_ hosts: [HostRecord]) {
        lock.lock()
        self.hosts = hosts
        lock.unlock()
    }

    public func loadActiveHostID() -> String? {
        lock.lock()
        defer { lock.unlock() }
        return activeID
    }

    public func saveActiveHostID(_ id: String?) {
        lock.lock()
        activeID = id
        lock.unlock()
    }
}

public final class UserDefaultsHostStore: HostStore, @unchecked Sendable {
    private let defaults: UserDefaults
    private let hostsKey: String
    private let activeKey: String

    public init(
        defaults: UserDefaults = .standard,
        hostsKey: String = "com.myrmagent.mobile.hosts.v1",
        activeKey: String = "com.myrmagent.mobile.active-host.v1"
    ) {
        self.defaults = defaults
        self.hostsKey = hostsKey
        self.activeKey = activeKey
    }

    public func loadHosts() -> [HostRecord] {
        guard let data = defaults.data(forKey: hostsKey) else { return [] }
        return (try? JSONDecoder().decode([HostRecord].self, from: data)) ?? []
    }

    public func saveHosts(_ hosts: [HostRecord]) {
        guard let data = try? JSONEncoder().encode(hosts) else { return }
        defaults.set(data, forKey: hostsKey)
    }

    public func loadActiveHostID() -> String? {
        defaults.string(forKey: activeKey)
    }

    public func saveActiveHostID(_ id: String?) {
        if let id {
            defaults.set(id, forKey: activeKey)
        } else {
            defaults.removeObject(forKey: activeKey)
        }
    }
}
