// [INPUT] `HostRegistry`, secure credential store, UserDefaults host records and `HostSession`.
// [OUTPUT] `AppModel` observable state for brand theme, language, chat-first shell, spawn guard and host actions.
// [POS] Main-actor view model root; removes cold-start Cron/Tasks fetches and guards async updates by host identity.

import Combine
import Foundation
import MyrmMobileKit

enum ApprovalReceiptStatus: Equatable {
    case confirmed
    case handledOnDesktop
    case pendingCheck
}

struct ApprovalReceipt: Identifiable, Equatable {
    let id: String
    let label: String
    let status: ApprovalReceiptStatus
}

@MainActor
final class AppModel: ObservableObject {
    private static let themeDefaultsKey = "ui.theme_mode"
    private static let languageDefaultsKey = "ui.language"

    @Published var themeMode: AppearanceMode
    @Published var language: AppLanguage
    @Published var hosts: [HostRecord] = []
    @Published var activeHostID: String?
    @Published var pairingLinkInput = ""
    @Published var pendingPairingPreview: PairingLinkPreview?
    @Published var isBusy = false
    @Published var isSpawning = false
    @Published var errorMessage: String?
    @Published var infoMessage: String?

    // Hub & spawn
    @Published var hubSessions: MobileHubSessionsDto?
    @Published var hubLoading = false
    @Published var spawnOptions: SpawnOptions?
    @Published var spawnAgentID = ""
    @Published var spawnProjectID = ""

    // Chat and approvals
    @Published var activeChatID: String?
    @Published var activeChatActionMode = "agent"
    @Published var activeChatAgentID: String?
    @Published var chatLines: [ChatLine] = []
    @Published var pendingApprovals: [ApprovalBatchView] = []
    @Published var pendingToolDecisions: [String: ToolApprovalDecisionInput] = [:]
    @Published var externalApprovals: [ChatApprovalRecord] = []
    @Published var desktopOnlyApprovals = 0
    @Published var approvalReceipts: [ApprovalReceipt] = []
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

    // Schedules (loaded on demand only)
    @Published var tasks: [TaskRecord] = []
    @Published var cronJobs: [CronJobRecord] = []
    @Published var tasksLoading = false
    @Published var tasksRestricted = false
    @Published var tasksError: String?

    let registry: HostRegistry
    var streamTask: Task<Void, Never>?
    var loadTask: Task<Void, Never>?
    var pendingPairingLink: String?
    private var didBootstrap = false

    init(registry: HostRegistry? = nil) {
        let defaults = UserDefaults.standard
        self.themeMode = AppearanceMode(rawValue: defaults.string(forKey: Self.themeDefaultsKey) ?? "") ?? .system
        self.language = AppLanguage(rawValue: defaults.string(forKey: Self.languageDefaultsKey) ?? "") ?? .system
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

    func setThemeMode(_ mode: AppearanceMode) {
        themeMode = mode
        UserDefaults.standard.set(mode.rawValue, forKey: Self.themeDefaultsKey)
    }

    func setLanguage(_ newLanguage: AppLanguage) {
        language = newLanguage
        UserDefaults.standard.set(newLanguage.rawValue, forKey: Self.languageDefaultsKey)
    }

    func localized(_ key: String) -> String {
        L10n.text(key, language: language)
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
            errorMessage = localized("chat.error_banner")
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
            infoMessage = session.record.displayName
        } catch {
            errorMessage = localized("chat.error_banner")
        }
    }

    func revokeHost(_ id: String) {
        closeChatStream()
        registry.removeHost(id: id)
        refreshHosts()
        if activeHostID == nil || currentSession == nil {
            resetActiveView(keepHost: false)
        }
        infoMessage = localized("settings.revoke_success")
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
            infoMessage = localized("common.done")
        } catch {
            guard isCurrentSession(session) else { return }
            errorMessage = localized("chat.error_banner")
        }
    }

    func recordReceipt(id: String, label: String, status: ApprovalReceiptStatus) {
        let entry = ApprovalReceipt(id: id, label: label, status: status)
        approvalReceipts = ([entry] + approvalReceipts.filter { $0.id != id }).prefix(3).map { $0 }
    }

    func apply(session: HostSession, reload: Bool) {
        closeChatStream()
        activeHostID = session.record.profileID
        refreshHosts()
        resetActiveView(keepHost: true)
        guard reload else { return }
        // Only fetch sessions and spawn options at startup; schedules load on demand to avoid 401 noise.
        loadTask = Task { [weak self] in
            guard let self else { return }
            guard self.isCurrentSession(session), !Task.isCancelled else { return }
            await self.loadHub()
            guard self.isCurrentSession(session), !Task.isCancelled else { return }
            await self.loadSpawnOptions()
        }
    }

    func resetActiveView(keepHost: Bool) {
        loadTask?.cancel()
        loadTask = nil
        hubLoading = false
        tasksLoading = false
        tasksRestricted = false
        isSpawning = false
        hubSessions = nil
        spawnOptions = nil
        spawnAgentID = ""
        spawnProjectID = ""
        activeChatID = nil
        activeChatActionMode = "agent"
        activeChatAgentID = nil
        chatLines = []
        pendingApprovals = []
        pendingToolDecisions = [:]
        externalApprovals = []
        desktopOnlyApprovals = 0
        approvalReceipts = []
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
