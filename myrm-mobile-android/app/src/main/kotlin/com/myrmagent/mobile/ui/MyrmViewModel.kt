package com.myrmagent.mobile.ui

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.myrmagent.mobile.approval.ApprovalBatchDraft
import com.myrmagent.mobile.approval.ApprovalPlanner
import com.myrmagent.mobile.core.OkHttpTransport
import com.myrmagent.mobile.data.AndroidKeystoreCipher
import com.myrmagent.mobile.data.EncryptedCredentialStore
import com.myrmagent.mobile.data.HostRecord
import com.myrmagent.mobile.data.HostRoster
import com.myrmagent.mobile.data.SharedPreferencesKeyValueStore
import com.myrmagent.mobile.session.ChatUiState
import com.myrmagent.mobile.session.HostSession
import com.myrmagent.mobile.session.HostSessionManager
import com.myrmagent.mobile.ui.i18n.AppLanguage
import com.myrmagent.mobile.ui.theme.AppearanceMode
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import uniffi.myrm_mobile_core.MobileClient
import uniffi.myrm_mobile_core.PairingLinkInfo
import uniffi.myrm_mobile_core.SessionStateDto
import uniffi.myrm_mobile_core.parsePairingLink

class MyrmViewModel(context: Context) : ViewModel() {
    private val keyValueStore = SharedPreferencesKeyValueStore(context.applicationContext)
    private val credentialStore = EncryptedCredentialStore(keyValueStore, AndroidKeystoreCipher())
    private val roster = HostRoster(keyValueStore)
    internal val manager =
        HostSessionManager(
            roster = roster,
            credentialStore = credentialStore,
            transportFactory = { OkHttpTransport() },
            clientFactory = { record, store -> MobileClient(record.toProfile(), store) },
        )

    val hosts: StateFlow<List<HostRecord>> = manager.hosts
    val activeHostId: StateFlow<String?> = manager.activeHostId
    val activeSession: StateFlow<HostSession?> = manager.activeSession

    private val mutableThemeMode =
        MutableStateFlow(AppearanceMode.fromStorage(keyValueStore.get(PREF_THEME_MODE)))
    val themeMode: StateFlow<AppearanceMode> = mutableThemeMode.asStateFlow()

    private val mutableLanguage =
        MutableStateFlow(AppLanguage.fromStorage(keyValueStore.get(PREF_LANGUAGE)))
    val language: StateFlow<AppLanguage> = mutableLanguage.asStateFlow()

    internal val mutableSessionState = MutableStateFlow<SessionStateDto?>(null)
    val sessionState: StateFlow<SessionStateDto?> = mutableSessionState.asStateFlow()
    internal val mutableHub = MutableStateFlow(HubUiState())
    val hub: StateFlow<HubUiState> = mutableHub.asStateFlow()
    internal val mutableChat = MutableStateFlow(ChatUiState())
    val chat: StateFlow<ChatUiState> = mutableChat.asStateFlow()
    internal val mutableApprovals = MutableStateFlow<List<ApprovalBatchDraft>>(emptyList())
    val approvals: StateFlow<List<ApprovalBatchDraft>> = mutableApprovals.asStateFlow()
    internal val mutableTasks = MutableStateFlow(TasksUiState())
    val tasks: StateFlow<TasksUiState> = mutableTasks.asStateFlow()
    internal val mutableSpawn = MutableStateFlow(SpawnUiState())
    val spawn: StateFlow<SpawnUiState> = mutableSpawn.asStateFlow()
    internal val mutableIsSpawning = MutableStateFlow(false)
    val isSpawning: StateFlow<Boolean> = mutableIsSpawning.asStateFlow()
    internal val mutableSelectedSpawnAgentId = MutableStateFlow("")
    val selectedSpawnAgentId: StateFlow<String> = mutableSelectedSpawnAgentId.asStateFlow()
    internal val mutableSelectedSpawnProjectId = MutableStateFlow<String?>(null)
    val selectedSpawnProjectId: StateFlow<String?> = mutableSelectedSpawnProjectId.asStateFlow()
    internal val mutableSelectedChatId = MutableStateFlow("")
    val selectedChatId: StateFlow<String> = mutableSelectedChatId.asStateFlow()
    internal val mutableChatInput = MutableStateFlow("")
    val chatInput: StateFlow<String> = mutableChatInput.asStateFlow()
    internal val mutableExternalApprovals = MutableStateFlow(ChatApprovalsUiState())
    val externalApprovals: StateFlow<ChatApprovalsUiState> = mutableExternalApprovals.asStateFlow()
    internal val mutableSubmitting = MutableStateFlow<Set<String>>(emptySet())
    val submitting: StateFlow<Set<String>> = mutableSubmitting.asStateFlow()
    internal val mutableApprovalNoticeKey = MutableStateFlow<String?>(null)
    val approvalNoticeKey: StateFlow<String?> = mutableApprovalNoticeKey.asStateFlow()
    internal val mutableApprovalReceipts = MutableStateFlow<List<ApprovalReceipt>>(emptyList())
    val approvalReceipts: StateFlow<List<ApprovalReceipt>> = mutableApprovalReceipts.asStateFlow()
    internal val mutableTakeover = MutableStateFlow(TakeoverUiState())
    val takeover: StateFlow<TakeoverUiState> = mutableTakeover.asStateFlow()
    private val mutablePairingInfo = MutableStateFlow<PairingLinkInfo?>(null)
    val pairingInfo: StateFlow<PairingLinkInfo?> = mutablePairingInfo.asStateFlow()
    private val mutablePendingIntentPreview = MutableStateFlow<PairingLinkInfo?>(null)
    val pendingIntentPreview: StateFlow<PairingLinkInfo?> = mutablePendingIntentPreview.asStateFlow()
    internal var pendingIntentLink: String? = null
    internal var pendingChatDraft: String? = null
    internal var pendingBaselineUserLines: Int = 0
    internal val mutablePairingInput = MutableStateFlow("")
    val pairingInput: StateFlow<String> = mutablePairingInput.asStateFlow()
    internal val mutableNotice = MutableStateFlow<UiNotice?>(null)
    val notice: StateFlow<UiNotice?> = mutableNotice.asStateFlow()

    private var sessionObserveJob: Job? = null
    private val sessionCollectorJobs = mutableListOf<Job>()

    init {
        observeActiveSession()
        manager.start()
    }

    fun setThemeMode(mode: AppearanceMode) {
        mutableThemeMode.value = mode
        keyValueStore.put(PREF_THEME_MODE, mode.storageValue)
    }

    fun setLanguage(language: AppLanguage) {
        mutableLanguage.value = language
        keyValueStore.put(PREF_LANGUAGE, language.storageValue)
    }

    fun clearNotice() {
        mutableNotice.value = null
    }

    fun dismissApprovalReceipt() {
        mutableApprovalNoticeKey.value = null
        mutableApprovalReceipts.value = emptyList()
    }

    private fun observeActiveSession() {
        sessionObserveJob?.cancel()
        sessionObserveJob =
            viewModelScope.launch {
                manager.activeSession.collect { session ->
                    sessionCollectorJobs.forEach { it.cancel() }
                    sessionCollectorJobs.clear()
                    resetSessionUi()
                    if (session != null) {
                        observeSession(session)
                        mutableSessionState.value = runCatching { session.api.sessionState() }.getOrNull()
                        if (session.record.paired) refreshHubInternal()
                    }
                }
            }
    }

    private fun resetSessionUi() {
        mutableHub.value = HubUiState()
        mutableTasks.value = TasksUiState()
        mutableChat.value = ChatUiState()
        mutableApprovals.value = emptyList()
        mutableSpawn.value = SpawnUiState()
        mutableIsSpawning.value = false
        mutableSelectedSpawnAgentId.value = ""
        mutableSelectedSpawnProjectId.value = null
        mutableSelectedChatId.value = ""
        mutableChatInput.value = ""
        mutableExternalApprovals.value = ChatApprovalsUiState()
        mutableSubmitting.value = emptySet()
        mutableApprovalNoticeKey.value = null
        mutableApprovalReceipts.value = emptyList()
        pendingChatDraft = null
        pendingBaselineUserLines = 0
        mutableSessionState.value = null
        mutableTakeover.value = TakeoverUiState()
    }

    private fun observeSession(session: HostSession) {
        sessionCollectorJobs.add(
            viewModelScope.launch {
                session.chatState.collect { state ->
                    mutableChat.value = state
                    val draft = pendingChatDraft
                    if (draft != null) {
                        val userCount = state.lines.count { it.role == com.myrmagent.mobile.session.ChatRole.USER }
                        if (state.status == com.myrmagent.mobile.session.StreamStatus.LIVE || userCount > pendingBaselineUserLines) {
                            pendingChatDraft = null
                        } else if (
                            ComposerSubmissionGuard.shouldRestoreDraftOnError(
                                pendingDraft = draft,
                                currentInput = mutableChatInput.value,
                                streamStoppedWithError =
                                    state.status == com.myrmagent.mobile.session.StreamStatus.STOPPED && state.error != null,
                            )
                        ) {
                            mutableChatInput.value = draft
                            mutableNotice.value = UiNotice("chat.notice_send_failed", isError = true)
                            pendingChatDraft = null
                        }
                    }
                }
            },
        )
        sessionCollectorJobs.add(
            viewModelScope.launch {
                session.approvals.collect { batches ->
                    val existing = mutableApprovals.value.associateBy { it.batch.requestId }
                    mutableApprovals.value =
                        batches.map { batch -> existing[batch.requestId] ?: ApprovalPlanner.newBatchDraft(batch) }
                }
            },
        )
    }

    fun switchHost(hostId: String) {
        manager.switchHost(hostId)
        mutablePairingInfo.value = null
    }

    fun setPairingInput(text: String) {
        mutablePairingInput.value = text
    }

    fun acceptPairingIntent(link: String) {
        val trimmed = link.trim()
        if (trimmed.isEmpty()) return
        try {
            val info = parsePairingLink(trimmed)
            require(!info.desktopPublicKeyB64.isNullOrBlank() && !info.pairToken.isNullOrBlank())
            pendingIntentLink = trimmed
            mutablePendingIntentPreview.value = info
            mutableNotice.value = null
        } catch (_: Throwable) {
            pendingIntentLink = null
            mutablePendingIntentPreview.value = null
            mutableNotice.value = UiNotice("settings.pair_invalid", isError = true)
        }
    }

    fun confirmPendingIntentPairing() {
        val link = pendingIntentLink ?: return
        pendingIntentLink = null
        mutablePendingIntentPreview.value = null
        pairScannedLink(link)
    }

    fun cancelPendingIntentPairing() {
        pendingIntentLink = null
        mutablePendingIntentPreview.value = null
    }

    fun pairScannedLink(link: String) {
        val trimmed = link.trim()
        if (trimmed.isEmpty()) return
        val info =
            try {
                parsePairingLink(trimmed).also {
                    require(!it.desktopPublicKeyB64.isNullOrBlank() && !it.pairToken.isNullOrBlank())
                }
            } catch (_: Throwable) {
                mutablePairingInfo.value = null
                mutableNotice.value = UiNotice("settings.pair_invalid", isError = true)
                return
            }
        mutablePairingInfo.value = info
        mutableNotice.value = null
        val activePaired = hosts.value.firstOrNull { it.id == activeHostId.value }?.paired == true
        if (!activePaired) {
            applyPairingLink(trimmed)
            return
        }
        viewModelScope.launch {
            try {
                val added = manager.addAndPairHost(trimmed)
                mutablePairingInfo.value = added
                mutablePairingInput.value = ""
                mutableNotice.value = UiNotice("settings.pair_success")
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (_: Throwable) {
                mutableNotice.value = UiNotice("settings.pair_failed", isError = true)
            }
        }
    }

    fun reportScanFallback(messageKey: String) {
        mutableNotice.value = UiNotice(messageKey, isError = true)
    }

    fun inspectPairingLink(link: String) {
        try {
            mutablePairingInfo.value = parsePairingLink(link.trim())
            mutableNotice.value = null
        } catch (_: Throwable) {
            mutablePairingInfo.value = null
            mutableNotice.value = UiNotice("settings.pair_invalid", isError = true)
        }
    }

    fun applyPairingLink(link: String) {
        val hostId = activeHostId.value ?: return
        val trimmed = link.trim()
        mutablePairingInput.value = trimmed
        viewModelScope.launch {
            try {
                val info = manager.pairHost(hostId, trimmed)
                mutablePairingInfo.value = info
                mutablePairingInput.value = ""
                mutableNotice.value = UiNotice("settings.pair_success")
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (_: Throwable) {
                mutablePairingInfo.value = null
                mutableNotice.value = UiNotice("settings.pair_failed", isError = true)
            }
        }
    }

    fun revokeActiveHost() {
        val hostId = activeHostId.value ?: return
        viewModelScope.launch {
            try {
                manager.revokeHost(hostId)
                mutablePairingInfo.value = null
                mutableNotice.value = UiNotice("settings.revoke_success")
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (_: Throwable) {
                mutableNotice.value = UiNotice("chat.error_banner", isError = true)
            }
        }
    }

    fun refreshHub() {
        viewModelScope.launch { refreshHubInternal() }
    }

    internal suspend fun refreshHubInternal() {
        val session = manager.activeSession.value ?: return
        mutableHub.update { it.copy(loading = true, error = null) }
        try {
            val sessions = session.loadHub()
            if (manager.activeSession.value !== session) return
            mutableHub.value = HubUiState(sessions = sessions)
            mutableSessionState.value = session.api.sessionState()
            this.refreshSpawnOptionsInternal(session)
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: Throwable) {
            if (manager.activeSession.value === session) {
                mutableHub.update { it.copy(loading = false, error = error.message) }
            }
        }
    }

    fun refreshToken() {
        val session = manager.activeSession.value ?: return
        viewModelScope.launch {
            try {
                session.refreshActiveToken()
                if (manager.activeSession.value !== session) return@launch
                mutableSessionState.value = session.api.sessionState()
                mutableNotice.value = UiNotice("common.done")
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (_: Throwable) {
                if (manager.activeSession.value === session) {
                    mutableNotice.value = UiNotice("chat.error_banner", isError = true)
                }
            }
        }
    }

    override fun onCleared() {
        sessionObserveJob?.cancel()
        manager.close()
        super.onCleared()
    }

    companion object {
        private const val PREF_THEME_MODE = "ui.theme_mode"
        private const val PREF_LANGUAGE = "ui.language"

        fun factory(context: Context): ViewModelProvider.Factory =
            object : ViewModelProvider.Factory {
                @Suppress("UNCHECKED_CAST")
                override fun <T : ViewModel> create(modelClass: Class<T>): T =
                    MyrmViewModel(context.applicationContext) as T
            }
    }
}
