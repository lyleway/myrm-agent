package com.myrmagent.mobile.ui

import androidx.lifecycle.viewModelScope
import com.myrmagent.mobile.session.HostSession
import com.myrmagent.mobile.session.SpawnOptionsUi
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

fun MyrmViewModel.setChatInput(text: String) {
    mutableChatInput.value = text
}

fun MyrmViewModel.selectSpawnAgent(agentId: String) {
    mutableSelectedSpawnAgentId.value = agentId
}

fun MyrmViewModel.selectSpawnProject(projectId: String?) {
    mutableSelectedSpawnProjectId.value = projectId
}

internal fun MyrmViewModel.currentChatId(): String? =
    mutableSelectedChatId.value.ifBlank { mutableChat.value.chatId ?: "" }.ifBlank { null }

internal fun MyrmViewModel.isCurrentSession(session: HostSession): Boolean =
    manager.activeSession.value === session

internal fun MyrmViewModel.isCurrentChat(session: HostSession, chatId: String): Boolean =
    manager.activeSession.value === session && currentChatId() == chatId

fun MyrmViewModel.startNewChat() {
    manager.activeSession.value?.chatController?.reset()
    mutableSelectedChatId.value = ""
    mutableChatInput.value = ""
    mutableExternalApprovals.value = ChatApprovalsUiState()
    mutableApprovalNoticeKey.value = null
    mutableTakeover.value = TakeoverUiState()
}

fun MyrmViewModel.openChat(chatId: String) {
    if (chatId.isBlank()) return
    mutableSelectedChatId.value = chatId
    mutableChatInput.value = ""
    mutableExternalApprovals.value = ChatApprovalsUiState()
    mutableApprovalNoticeKey.value = null
    mutableTakeover.value = TakeoverUiState()
    this.attachChat(chatId)
    this.refreshChatApprovalsInternal(chatId)
    this.refreshTakeoverSnapshot(chatId)
}

fun MyrmViewModel.attachChat(chatId: String) {
    if (chatId.isBlank()) return
    manager.activeSession.value?.chatController?.attach(chatId)
}

fun MyrmViewModel.loadOlderHistory(chatId: String) {
    val target = chatId.ifBlank { currentChatId() ?: return }
    manager.activeSession.value?.chatController?.loadOlderHistory(target)
}

fun MyrmViewModel.stopChat() {
    val vm = this
    val session = vm.manager.activeSession.value ?: return
    val chatId = vm.currentChatId()
    session.stopChat(chatId) {
        if (vm.isCurrentSession(session) && chatId != null && vm.currentChatId() == chatId) {
            vm.mutableNotice.value = UiNotice("chat.notice_stop_remote_failed", isError = true)
        }
    }
}

fun MyrmViewModel.sendMessage(
    chatId: String,
    text: String,
    onAccepted: () -> Unit = {},
    onFailed: () -> Unit = {},
) {
    if (chatId.isBlank() || text.isBlank()) return
    manager.activeSession.value?.chatController?.sendMessage(chatId, text.trim(), onAccepted, onFailed)
}

private fun MyrmViewModel.restoreDraftOnSendFailure(session: HostSession, chatId: String, draft: String) {
    viewModelScope.launch {
        if (ComposerSubmissionGuard.canRestoreDraft(isCurrentChat(session, chatId), mutableChatInput.value)) {
            mutableChatInput.value = draft
            mutableNotice.value = UiNotice("chat.notice_send_failed", isError = true)
        }
    }
}

/** Single composer entry point: serializes new-chat spawn and restores draft on explicit pre-open failure. */
fun MyrmViewModel.submitComposer() {
    val draft = mutableChatInput.value.trim()
    if (draft.isEmpty()) return
    val session = manager.activeSession.value ?: return
    val activeChat = currentChatId()
    if (activeChat != null) {
        mutableChatInput.value = ""
        sendMessage(
            chatId = activeChat,
            text = draft,
            onFailed = { restoreDraftOnSendFailure(session, activeChat, draft) },
        )
        return
    }
    if (mutableIsSpawning.value) return
    val effectiveAgent =
        mutableSelectedSpawnAgentId.value.ifBlank { mutableSpawn.value.options.defaultAgentId.orEmpty() }
    if (!ComposerSubmissionGuard.canSubmitNewChat(draft, mutableIsSpawning.value, effectiveAgent.isNotBlank())) {
        mutableNotice.value = UiNotice("chat.notice_no_agent", isError = true)
        return
    }
    val projectId = mutableSelectedSpawnProjectId.value?.takeIf { it.isNotBlank() }
    mutableIsSpawning.value = true
    mutableChatInput.value = ""
    viewModelScope.launch {
        try {
            val spawned = manager.spawnSession(effectiveAgent, projectId, draft)
            if (!isCurrentSession(session)) return@launch
            mutableSelectedChatId.value = spawned.chatId
            mutableExternalApprovals.value = ChatApprovalsUiState()
            mutableTakeover.value = TakeoverUiState()
            refreshChatApprovalsInternal(spawned.chatId)
            sendMessage(
                chatId = spawned.chatId,
                text = draft,
                onFailed = { restoreDraftOnSendFailure(session, spawned.chatId, draft) },
            )
            refreshHubInternal()
        } catch (cancel: CancellationException) {
            mutableChatInput.value = draft
            throw cancel
        } catch (_: Throwable) {
            if (isCurrentSession(session)) {
                mutableChatInput.value = draft
                mutableNotice.value = UiNotice("chat.notice_send_failed", isError = true)
            }
        } finally {
            mutableIsSpawning.value = false
        }
    }
}

fun MyrmViewModel.refreshSpawnOptions() {
    val vm = this
    viewModelScope.launch {
        val session = vm.manager.activeSession.value ?: return@launch
        vm.refreshSpawnOptionsInternal(session)
    }
}

internal suspend fun MyrmViewModel.refreshSpawnOptionsInternal(session: HostSession) {
    mutableSpawn.update { it.copy(loading = true, error = null) }
    try {
        val options = manager.loadSpawnOptions() ?: SpawnOptionsUi()
        if (!isCurrentSession(session)) return
        mutableSpawn.value = SpawnUiState(options = options)
        if (mutableSelectedSpawnAgentId.value.isBlank()) {
            mutableSelectedSpawnAgentId.value =
                options.defaultAgentId ?: options.agents.firstOrNull()?.id.orEmpty()
        }
    } catch (cancel: CancellationException) {
        throw cancel
    } catch (error: Throwable) {
        if (isCurrentSession(session)) {
            mutableSpawn.update { it.copy(loading = false, error = error.message) }
        }
    }
}
