// [INPUT] `HostRegistry`, Keychain credentials, UserDefaults host records and `HostSession`.
// [OUTPUT] `AppModel` observable state plus host pairing, switching, revocation and token refresh actions.
// [POS] Main-actor view model root; keeps all host state changes deterministic and resets per-host UI state.

import Combine
import Foundation
import MyrmMobileKit

@MainActor
final class AppModel: ObservableObject {
    enum Tab: Hashable {
        case hub
        case chat
        case approvals
        case tasks
        case settings
    }

    @Published var selectedTab: Tab = .hub
    @Published var hosts: [HostRecord] = []
    @Published var activeHostID: String?
    @Published var pairingLinkInput = ""
    @Published var pendingPairingPreview: PairingLinkPreview?
    @Published var isBusy = false
    @Published var errorMessage: String?
    @Published var infoMessage: String?

    // Hub
    @Published var hubSessions: MobileHubSessionsDto?
    @Published var hubLoading = false
    @Published var spawnOptions: SpawnOptions?
    @Published var spawnAgentID = ""
    @Published var spawnProjectID = ""
    @Published var spawnMessage = ""

    // Chat and approvals
    @Published var activeChatID: String?
    @Published var activeChatActionMode = "agent"
    @Published var activeChatAgentID: String?
    @Published var chatLines: [ChatLine] = []
    @Published var pendingApprovals: [ApprovalBatchView] = []
    @Published var pendingToolDecisions: [String: ToolApprovalDecisionInput] = [:]
    @Published var externalApprovals: [ChatApprovalRecord] = []
    @Published var desktopOnlyApprovals = 0
    @Published var turnState: TurnStateDto?
    @Published var isStreaming = false
    @Published var composerText = ""
    @Published var historyHasMore = false
    @Published var historyNextCursor: String?
    @Published var isLoadingOlderMessages = false
    @Published var turnProgress = TurnProgressState()
    @Published var takeoverSnapshot: TakeoverSnapshot?
    @Published var takeoverSnapshotUnavailable = false
    @Published var takeoverSnapshotLoading = false
    @Published var takeoverSnapshotError: String?

    // Tasks and Cron
    @Published var tasks: [TaskRecord] = []
    @Published var cronJobs: [CronJobRecord] = []
    @Published var tasksLoading = false
    @Published var tasksError: String?

    let registry: HostRegistry
    var streamTask: Task<Void, Never>?
    var loadTask: Task<Void, Never>?
    var pendingPairingLink: String?
    private var didBootstrap = false

    init(registry: HostRegistry? = nil) {
        if let registry {
            self.registry = registry
        } else {
            self.registry = HostRegistry(
                credentials: KeychainCredentialStore(),
                hostStore: UserDefaultsHostStore()
            )
        }
    }

    var activeHost: HostRecord? {
        hosts.first { $0.profileID == activeHostID }
    }

    var activeHostProjects: [ProjectSummary] {
        activeHost?.projects ?? []
    }

    var currentSession: HostSession? {
        registry.currentSession()
    }

    func bootstrap() {
        guard !didBootstrap else { return }
        didBootstrap = true
        hosts = registry.hosts()
        activeHostID = registry.activeHostID()
        do {
            if let session = try registry.restoreActiveHost() {
                apply(session: session, reload: true)
            } else {
                activeHostID = registry.activeHostID()
            }
        } catch {
            errorMessage = Self.describe(error)
        }
    }

    func clearMessages() {
        errorMessage = nil
        infoMessage = nil
    }

    func switchHost(_ id: String) {
        clearMessages()
        do {
            let session = try registry.selectHost(id: id)
            apply(session: session, reload: true)
            infoMessage = "Switched to \(session.record.displayName)."
        } catch {
            errorMessage = Self.describe(error)
        }
    }

    func revokeHost(_ id: String) {
        closeChatStream()
        registry.removeHost(id: id)
        refreshHosts()
        if activeHostID == nil || currentSession == nil {
            resetActiveView(keepHost: false)
        }
        infoMessage = "Host revoked and credentials removed."
    }

    func refreshPairToken() async {
        guard let session = currentSession else { return }
        isBusy = true
        defer { isBusy = false }
        do {
            let claims = try await session.refreshPairToken()
            guard isCurrentSession(session) else { return }
            _ = try? registry.updatePairTokenExpiry(
                hostID: session.record.profileID,
                expiresAt: claims?.exp
            )
            refreshHosts()
            infoMessage = "Pairing token refreshed."
        } catch {
            guard isCurrentSession(session) else { return }
            errorMessage = Self.describe(error)
        }
    }

    func apply(session: HostSession, reload: Bool) {
        closeChatStream()
        activeHostID = session.record.profileID
        refreshHosts()
        resetActiveView(keepHost: true)
        guard reload else { return }
        loadTask = Task { [weak self] in
            guard let self else { return }
            guard self.isCurrentSession(session), !Task.isCancelled else { return }
            await self.loadHub()
            guard self.isCurrentSession(session), !Task.isCancelled else { return }
            await self.loadSpawnOptions()
            guard self.isCurrentSession(session), !Task.isCancelled else { return }
            await self.loadTasksAndCron()
        }
    }

    func resetActiveView(keepHost: Bool) {
        loadTask?.cancel()
        loadTask = nil
        hubLoading = false
        tasksLoading = false
        hubSessions = nil
        spawnOptions = nil
        spawnAgentID = ""
        spawnProjectID = ""
        spawnMessage = ""
        activeChatID = nil
        activeChatActionMode = "agent"
        activeChatAgentID = nil
        chatLines = []
        pendingApprovals = []
        pendingToolDecisions = [:]
        externalApprovals = []
        desktopOnlyApprovals = 0
        turnState = nil
        isStreaming = false
        composerText = ""
        historyHasMore = false
        historyNextCursor = nil
        isLoadingOlderMessages = false
        turnProgress.reset()
        takeoverSnapshot = nil
        takeoverSnapshotUnavailable = false
        takeoverSnapshotLoading = false
        takeoverSnapshotError = nil
        tasks = []
        cronJobs = []
        tasksError = nil
        if !keepHost {
            refreshHosts()
        }
    }

    func refreshHosts() {
        hosts = registry.hosts()
        activeHostID = registry.activeHostID()
    }

    func closeChatStream() {
        streamTask?.cancel()
        streamTask = nil
        isStreaming = false
    }

    func isCurrentSession(_ session: HostSession) -> Bool {
        guard let current = currentSession else { return false }
        return current === session && session.isActive
    }

    static func describe(_ error: Error) -> String {
        if let localized = error as? LocalizedError, let description = localized.errorDescription {
            return description
        }
        return error.localizedDescription
    }
}
