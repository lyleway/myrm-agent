// [INPUT] Pairing links, `HostStore`, base `CredentialBackend` and transport factory.
// [OUTPUT] `HostRegistry` managing persisted hosts, per-host credential namespaces and the active `HostSession`.
// [POS] Multi-host lifecycle. Switching hosts closes the previous session, streams and approvals before activating a new one.

import Foundation

public enum HostRegistryError: Error, LocalizedError, Equatable {
    case unknownHost(String)
    case missingDesktopKey
    case missingPairToken
    case invalidLink(String)
    case invalidProfile(String)
    case core(String)

    public var errorDescription: String? {
        switch self {
        case .unknownHost(let id):
            return "No paired host with id \(id)."
        case .missingDesktopKey:
            return "The pairing link has no desktop E2EE public key."
        case .missingPairToken:
            return "The pairing link has no pairing token."
        case .invalidLink(let detail):
            return "Pairing link rejected: \(detail)"
        case .invalidProfile(let detail):
            return "Host profile rejected: \(detail)"
        case .core(let detail):
            return detail
        }
    }
}

public final class HostRegistry: @unchecked Sendable {
    private let credentials: CredentialBackend
    private let hostStore: HostStore
    private let transportFactory: @Sendable () -> HTTPTransport
    private let lock = NSRecursiveLock()
    private var records: [HostRecord]
    private var activeSession: HostSession?

    public init(
        credentials: CredentialBackend,
        hostStore: HostStore = UserDefaultsHostStore(),
        transportFactory: @escaping @Sendable () -> HTTPTransport = { URLSessionTransport() }
    ) {
        self.credentials = credentials
        self.hostStore = hostStore
        self.transportFactory = transportFactory
        self.records = hostStore.loadHosts()
    }

    public func hosts() -> [HostRecord] {
        lock.lock()
        defer { lock.unlock() }
        return records
    }

    public func host(id: String) -> HostRecord? {
        lock.lock()
        defer { lock.unlock() }
        return records.first { $0.profileID == id }
    }

    public func activeHostID() -> String? {
        lock.lock()
        defer { lock.unlock() }
        return hostStore.loadActiveHostID()
    }

    public func activeHostRecord() -> HostRecord? {
        guard let id = activeHostID() else { return nil }
        return host(id: id)
    }

    public func currentSession() -> HostSession? {
        lock.lock()
        defer { lock.unlock() }
        return activeSession
    }

    private func parseLink(_ pairingLink: String) throws -> PairingLinkInfo {
        do {
            return try parsePairingLink(link: pairingLink)
        } catch let error as CoreError {
            throw HostRegistryError.invalidLink(error.errorDescription ?? "invalid pairing link")
        }
    }

    /// Validates a self-hosted relay's `/d/<device>` landing (302 + routing cookie) before persisting the host.
    @discardableResult
    public func addHostValidatingRelay(pairingLink: String, displayName: String? = nil) async throws -> HostRecord {
        let info = try parseLink(pairingLink)
        if info.channel == .selfHostedRelay {
            guard let landingURL = info.landingRequestUrl, !landingURL.isEmpty else {
                throw HostRegistryError.invalidLink("relay link has no landing URL")
            }
            let profile = HostIdentity.profile(from: info)
            let temporaryCredentials = NamespacedCredentialStore(
                base: credentials,
                namespace: profile.profileId
            )
            let client: MobileClient
            do {
                client = try MobileClient(profile: profile, credentials: temporaryCredentials)
            } catch let error as CoreError {
                throw HostRegistryError.invalidProfile(error.errorDescription ?? "invalid host profile")
            }
            let spec = HttpRequestSpec(
                method: "GET",
                url: landingURL,
                headers: [],
                body: nil,
                followRedirects: false
            )
            let transport = transportFactory()
            defer {
                (transport as? URLSessionTransport)?.invalidate()
            }
            let response = try await transport.send(spec)
            _ = try client.validateRelayLanding(response: response)
        }
        return try addHost(pairingLink: pairingLink, displayName: displayName)
    }

    @discardableResult
    public func addHost(pairingLink: String, displayName: String? = nil) throws -> HostRecord {
        let info = try parseLink(pairingLink)
        guard let desktopKey = info.desktopPublicKeyB64, !desktopKey.isEmpty else {
            throw HostRegistryError.missingDesktopKey
        }
        guard let pairToken = info.pairToken, !pairToken.isEmpty else {
            throw HostRegistryError.missingPairToken
        }
        let profileID = HostIdentity.profileID(for: info)
        let profile = HostIdentity.profile(from: info, profileID: profileID)
        let scoped = NamespacedCredentialStore(base: credentials, namespace: profileID)
        let client: MobileClient
        do {
            client = try MobileClient(profile: profile, credentials: scoped)
        } catch let error as CoreError {
            throw HostRegistryError.invalidProfile(error.errorDescription ?? "invalid host profile")
        }
        do {
            _ = try client.adoptPairingLink(link: pairingLink)
        } catch let error as CoreError {
            throw HostRegistryError.invalidLink(error.errorDescription ?? "pairing link rejected")
        }
        // Re-pairing invalidates any saved chat control tokens; Hub tokens are reseeded from the new pair token.
        HostTokenVault(store: scoped, profileID: profileID).removeAll()
        lock.lock()
        let existing = records.first { $0.profileID == profileID }
        let wasActive = activeSession?.record.profileID == profileID
        let previous = wasActive ? activeSession : nil
        let trimmedName = displayName?.trimmingCharacters(in: .whitespacesAndNewlines)
        let resolvedName: String
        if let trimmedName, !trimmedName.isEmpty {
            resolvedName = String(trimmedName.prefix(80))
        } else if let existing {
            resolvedName = existing.displayName
        } else {
            resolvedName = HostIdentity.displayName(for: info)
        }
        let record = HostRecord(
            profileID: profileID,
            displayName: resolvedName,
            baseURL: info.origin,
            channelCode: HostIdentity.channelCode(info.channel),
            relayDeviceID: info.relayDeviceId,
            projects: existing?.projects ?? [],
            publicKeyFingerprint: HostIdentity.publicKeyFingerprint(publicKeyB64: desktopKey),
            pairTokenExpiresAt: info.pairTokenClaims?.exp
        )
        records.removeAll { $0.profileID == profileID }
        records.append(record)
        hostStore.saveHosts(records)
        if wasActive {
            activeSession = nil
            hostStore.saveActiveHostID(nil)
        }
        lock.unlock()
        previous?.close()
        return record
    }

    @discardableResult
    public func selectHost(id: String) throws -> HostSession {
        lock.lock()
        defer { lock.unlock() }
        guard let record = records.first(where: { $0.profileID == id }) else {
            throw HostRegistryError.unknownHost(id)
        }
        if let current = activeSession, current.record.profileID == id, current.isActive {
            hostStore.saveActiveHostID(id)
            return current
        }
        let scoped = NamespacedCredentialStore(base: credentials, namespace: id)
        let client: MobileClient
        do {
            client = try MobileClient(profile: record.profile, credentials: scoped)
        } catch let error as CoreError {
            throw HostRegistryError.invalidProfile(error.errorDescription ?? "invalid host profile")
        }
        let previous = activeSession
        let next = HostSession(
            record: record,
            client: client,
            transport: transportFactory(),
            credentials: scoped
        )
        activeSession = next
        hostStore.saveActiveHostID(id)
        previous?.close()
        return next
    }

    @discardableResult
    public func restoreActiveHost() throws -> HostSession? {
        lock.lock()
        let id = hostStore.loadActiveHostID()
        let exists = id.map { stored in records.contains { $0.profileID == stored } } ?? false
        lock.unlock()
        guard let id, exists else {
            lock.lock()
            hostStore.saveActiveHostID(nil)
            lock.unlock()
            return nil
        }
        return try selectHost(id: id)
    }

    public func removeHost(id: String) {
        lock.lock()
        let wasActive = hostStore.loadActiveHostID() == id || activeSession?.record.profileID == id
        let previous = wasActive ? activeSession : nil
        activeSession = wasActive ? nil : activeSession
        if wasActive {
            hostStore.saveActiveHostID(nil)
        }
        records.removeAll { $0.profileID == id }
        hostStore.saveHosts(records)
        let scoped = NamespacedCredentialStore(base: credentials, namespace: id)
        scoped.delete(keys: [
            "myrm-mobile-core:\(id):desktop_public_key",
            "myrm-mobile-core:\(id):pair_token",
            HostTokenVault.hubTokenKey,
            HostTokenVault.chatTokensKey,
        ])
        lock.unlock()
        previous?.close()
    }

    @discardableResult
    public func updatePairTokenExpiry(hostID: String, expiresAt: Int64?) throws -> HostRecord {
        lock.lock()
        defer { lock.unlock() }
        guard let index = records.firstIndex(where: { $0.profileID == hostID }) else {
            throw HostRegistryError.unknownHost(hostID)
        }
        let old = records[index]
        let updated = HostRecord(
            profileID: old.profileID,
            displayName: old.displayName,
            baseURL: old.baseURL,
            channelCode: old.channelCode,
            relayDeviceID: old.relayDeviceID,
            projects: old.projects,
            publicKeyFingerprint: old.publicKeyFingerprint,
            pairTokenExpiresAt: expiresAt
        )
        records[index] = updated
        hostStore.saveHosts(records)
        return updated
    }

    @discardableResult
    public func updateProjects(hostID: String, projects: [RegisteredProject]) throws -> HostRecord {
        lock.lock()
        defer { lock.unlock() }
        guard let index = records.firstIndex(where: { $0.profileID == hostID }) else {
            throw HostRegistryError.unknownHost(hostID)
        }
        let updatedProfile = HostProfile(
            profileId: hostID,
            baseUrl: records[index].baseURL,
            channel: HostIdentity.channel(fromCode: records[index].channelCode),
            relayDeviceId: records[index].relayDeviceID,
            registeredProjects: projects
        )
        let scoped = NamespacedCredentialStore(base: credentials, namespace: hostID)
        do {
            _ = try MobileClient(profile: updatedProfile, credentials: scoped)
        } catch let error as CoreError {
            throw HostRegistryError.invalidProfile(error.errorDescription ?? "invalid host profile")
        }
        let old = records[index]
        let updated = HostRecord(
            profileID: old.profileID,
            displayName: old.displayName,
            baseURL: old.baseURL,
            channelCode: old.channelCode,
            relayDeviceID: old.relayDeviceID,
            projects: HostIdentity.projectSummaries(projects),
            publicKeyFingerprint: old.publicKeyFingerprint,
            pairTokenExpiresAt: old.pairTokenExpiresAt
        )
        records[index] = updated
        hostStore.saveHosts(records)
        return updated
    }

    public func closeActiveSession() {
        lock.lock()
        let previous = activeSession
        activeSession = nil
        lock.unlock()
        previous?.close()
    }
}
