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
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.collect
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
    internal val mutableSelectedChatId = MutableStateFlow("")
    val selectedChatId: StateFlow<String> = mutableSelectedChatId.asStateFlow()
    internal val mutableChatInput = MutableStateFlow("")
    val chatInput: StateFlow<String> = mutableChatInput.asStateFlow()
    internal val mutableExternalApprovals = MutableStateFlow(ChatApprovalsUiState())
    val externalApprovals: StateFlow<ChatApprovalsUiState> = mutableExternalApprovals.asStateFlow()
    internal val mutableSubmitting = MutableStateFlow<Set<String>>(emptySet())
    val submitting: StateFlow<Set<String>> = mutableSubmitting.asStateFlow()
    internal val mutableApprovalNotice = MutableStateFlow<String?>(null)
    val approvalNotice: StateFlow<String?> = mutableApprovalNotice.asStateFlow()
    internal val mutableTakeover = MutableStateFlow(TakeoverUiState())
    val takeover: StateFlow<TakeoverUiState> = mutableTakeover.asStateFlow()
    private val mutablePairingInfo = MutableStateFlow<PairingLinkInfo?>(null)
    val pairingInfo: StateFlow<PairingLinkInfo?> = mutablePairingInfo.asStateFlow()
    internal val mutablePairingInput = MutableStateFlow("")
    val pairingInput: StateFlow<String> = mutablePairingInput.asStateFlow()
    private val mutableNotice = MutableStateFlow<String?>(null)
    val notice: StateFlow<String?> = mutableNotice.asStateFlow()

    private var sessionObserveJob: Job? = null
    private val sessionCollectorJobs = mutableListOf<Job>()

    init {
        observeActiveSession()
        manager.start()
    }

    fun clearNotice() {
        mutableNotice.value = null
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
        mutableSelectedChatId.value = ""
        mutableChatInput.value = ""
        mutableExternalApprovals.value = ChatApprovalsUiState()
        mutableSubmitting.value = emptySet()
        mutableApprovalNotice.value = null
        mutableSessionState.value = null
        mutableTakeover.value = TakeoverUiState()
    }

    private fun observeSession(session: HostSession) {
        sessionCollectorJobs.add(
            viewModelScope.launch {
                session.chatState.collect { state -> mutableChat.value = state }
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

    fun addHost() {
        manager.addHost("Self-hosted Host")
        mutableNotice.value = "Host slot added; paste its pairing link in Settings"
    }

    fun setPairingInput(text: String) {
        mutablePairingInput.value = text
    }

    fun acceptPairingIntent(link: String) {
        val trimmed = link.trim()
        if (trimmed.isEmpty()) return
        mutablePairingInput.value = trimmed
        inspectPairingLink(trimmed)
        if (mutablePairingInfo.value != null) {
            mutableNotice.value = "Pairing link received from an Android intent; review it and pair the active host."
        }
    }

    fun pairScannedLink(link: String) {
        val trimmed = link.trim()
        if (trimmed.isEmpty()) return
        mutablePairingInput.value = trimmed
        try {
            mutablePairingInfo.value = parsePairingLink(trimmed)
            mutableNotice.value = null
        } catch (error: Throwable) {
            mutablePairingInfo.value = null
            mutableNotice.value = "Scanned QR code is not a valid pairing link: ${error.message ?: "parse failed"}"
            return
        }
        applyPairingLink(trimmed)
    }

    fun reportScanFallback(message: String) {
        mutableNotice.value = message
    }

    fun inspectPairingLink(link: String) {
        try {
            mutablePairingInfo.value = parsePairingLink(link.trim())
            mutableNotice.value = null
        } catch (error: Throwable) {
            mutablePairingInfo.value = null
            mutableNotice.value = "Invalid pairing link: ${error.message ?: "parse failed"}"
        }
    }

    fun applyPairingLink(link: String) {
        val hostId = activeHostId.value
        if (hostId == null) {
            mutableNotice.value = "Select a host first"
            return
        }
        mutablePairingInput.value = link.trim()
        viewModelScope.launch {
            try {
                val info = manager.pairHost(hostId, link.trim())
                mutablePairingInfo.value = info
                mutableNotice.value = "Paired ${info.origin}; token stored in Android Keystore"
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (error: Throwable) {
                mutablePairingInfo.value = null
                mutableNotice.value = "Pairing failed: ${error.message ?: "unknown error"}"
            }
        }
    }

    fun revokeActiveHost() {
        val hostId = activeHostId.value ?: return
        viewModelScope.launch {
            try {
                manager.revokeHost(hostId)
                mutablePairingInfo.value = null
                mutableNotice.value = "Credentials revoked for $hostId"
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (error: Throwable) {
                mutableNotice.value = "Revoke failed: ${error.message ?: "unknown error"}"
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
            if (mutableSelectedChatId.value.isBlank()) {
                mutableSelectedChatId.value = sessions.activeSessions.firstOrNull()?.chatId.orEmpty()
            }
            mutableSessionState.value = session.api.sessionState()
            this.refreshSpawnOptionsInternal(session)
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: Throwable) {
            if (manager.activeSession.value === session) {
                mutableHub.update { it.copy(loading = false, error = error.message ?: "Failed to load hub") }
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
                mutableNotice.value = "Pairing token refreshed"
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (error: Throwable) {
                if (manager.activeSession.value === session) {
                    mutableNotice.value = "Token refresh failed: ${error.message ?: "unknown error"}"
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
        fun factory(context: Context): ViewModelProvider.Factory =
            object : ViewModelProvider.Factory {
                @Suppress("UNCHECKED_CAST")
                override fun <T : ViewModel> create(modelClass: Class<T>): T =
                    MyrmViewModel(context.applicationContext) as T
            }
    }
}
