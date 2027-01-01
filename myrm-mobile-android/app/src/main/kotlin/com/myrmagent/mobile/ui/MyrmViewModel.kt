package com.myrmagent.mobile.ui

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.myrmagent.mobile.approval.ApprovalBatchDraft
import com.myrmagent.mobile.approval.ApprovalDecisionType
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
import com.myrmagent.mobile.session.getCronJobs
import com.myrmagent.mobile.session.getHub
import com.myrmagent.mobile.session.triggerCronJob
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
    private val manager =
        HostSessionManager(
            roster = roster,
            credentialStore = credentialStore,
            transportFactory = { OkHttpTransport() },
            clientFactory = { record, store -> MobileClient(record.toProfile(), store) },
        )

    val hosts: StateFlow<List<HostRecord>> = manager.hosts
    val activeHostId: StateFlow<String?> = manager.activeHostId
    val activeSession: StateFlow<HostSession?> = manager.activeSession

    private val mutableSessionState = MutableStateFlow<SessionStateDto?>(null)
    val sessionState: StateFlow<SessionStateDto?> = mutableSessionState.asStateFlow()
    private val mutableHub = MutableStateFlow(HubUiState())
    val hub: StateFlow<HubUiState> = mutableHub.asStateFlow()
    private val mutableChat = MutableStateFlow(ChatUiState())
    val chat: StateFlow<ChatUiState> = mutableChat.asStateFlow()
    private val mutableApprovals = MutableStateFlow<List<ApprovalBatchDraft>>(emptyList())
    val approvals: StateFlow<List<ApprovalBatchDraft>> = mutableApprovals.asStateFlow()
    private val mutableTasks = MutableStateFlow(TasksUiState())
    val tasks: StateFlow<TasksUiState> = mutableTasks.asStateFlow()
    private val mutablePairingInfo = MutableStateFlow<PairingLinkInfo?>(null)
    val pairingInfo: StateFlow<PairingLinkInfo?> = mutablePairingInfo.asStateFlow()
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
                    mutableHub.value = HubUiState()
                    mutableTasks.value = TasksUiState()
                    mutableChat.value = ChatUiState()
                    mutableApprovals.value = emptyList()
                    mutableSessionState.value = null
                    if (session != null) {
                        observeSession(session)
                        mutableSessionState.value = runCatching { session.api.sessionState() }.getOrNull()
                        if (session.record.paired) refreshHubInternal()
                    }
                }
            }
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

    private suspend fun refreshHubInternal() {
        val session = manager.activeSession.value ?: return
        mutableHub.update { it.copy(loading = true, error = null) }
        try {
            val sessions = session.api.getHub()
            mutableHub.value = HubUiState(sessions = sessions)
            mutableSessionState.value = session.api.sessionState()
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: Throwable) {
            mutableHub.update { it.copy(loading = false, error = error.message ?: "Failed to load hub") }
        }
    }

    fun attachChat(chatId: String) {
        manager.activeSession.value?.chatController?.attach(chatId)
    }

    fun stopChat() {
        manager.activeSession.value?.chatController?.stop()
    }

    fun sendMessage(chatId: String, text: String) {
        if (text.isBlank()) return
        manager.activeSession.value?.chatController?.sendMessage(chatId, text.trim())
    }

    fun updateApprovalArg(batchId: String, itemIndex: Int, field: String, text: String) {
        mutableApprovals.update { list ->
            list.map { draft ->
                if (draft.batch.requestId == batchId) {
                    ApprovalPlanner.updateArgText(draft, itemIndex, field, text)
                } else {
                    draft
                }
            }
        }
    }

    fun setApprovalDecision(batchId: String, itemIndex: Int, decision: ApprovalDecisionType) {
        mutableApprovals.update { list ->
            list.map { draft ->
                if (draft.batch.requestId == batchId) {
                    ApprovalPlanner.setDecision(draft, itemIndex, decision)
                } else {
                    draft
                }
            }
        }
    }

    fun submitApproval(batchId: String) {
        val draft = mutableApprovals.value.firstOrNull { it.batch.requestId == batchId } ?: return
        val validation = ApprovalPlanner.validateBatch(draft)
        if (validation != null) {
            updateBatchError(batchId, validation)
            return
        }
        val resumeJson =
            try {
                ApprovalPlanner.buildResumeValueJson(draft)
            } catch (error: Throwable) {
                updateBatchError(batchId, error.message ?: "Invalid approval payload")
                return
            }
        val session = manager.activeSession.value
        if (session == null) {
            updateBatchError(batchId, "No active host session")
            return
        }
        val chatId = draft.batch.chatId ?: mutableChat.value.chatId
        if (chatId == null) {
            updateBatchError(batchId, "No active chat for this approval")
            return
        }
        session.chatController.resolveApproval(chatId, resumeJson) { result ->
            result.onSuccess {
                session.dismissApproval(batchId)
                mutableApprovals.update { list -> list.filterNot { it.batch.requestId == batchId } }
            }.onFailure { error -> updateBatchError(batchId, error.message ?: "Approval request failed") }
        }
    }

    private fun updateBatchError(batchId: String, error: String) {
        mutableApprovals.update { list ->
            list.map { draft -> if (draft.batch.requestId == batchId) draft.copy(error = error) else draft }
        }
    }

    fun refreshCron() {
        viewModelScope.launch {
            val session = manager.activeSession.value ?: return@launch
            mutableTasks.update { it.copy(loading = true, error = null, actionMessage = null) }
            try {
                val jobs = session.api.getCronJobs()
                mutableTasks.value = TasksUiState(jobs = jobs)
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (error: Throwable) {
                mutableTasks.update { it.copy(loading = false, error = error.message ?: "Failed to load cron jobs") }
            }
        }
    }

    fun triggerCron(jobId: String) {
        viewModelScope.launch {
            val session = manager.activeSession.value ?: return@launch
            mutableTasks.update { it.copy(actionMessage = "Triggering $jobId…") }
            try {
                session.api.triggerCronJob(jobId)
                mutableTasks.update { it.copy(actionMessage = "Triggered $jobId") }
                val jobs = session.api.getCronJobs()
                mutableTasks.value = TasksUiState(jobs = jobs, actionMessage = "Triggered $jobId")
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (error: Throwable) {
                mutableTasks.update { it.copy(actionMessage = "Trigger failed: ${error.message ?: "unknown error"}") }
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
