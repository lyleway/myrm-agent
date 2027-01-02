package com.myrmagent.mobile.ui

import androidx.lifecycle.viewModelScope
import com.myrmagent.mobile.session.HostSession
import com.myrmagent.mobile.session.SpawnOptionsUi
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

fun MyrmViewModel.setSelectedChatId(chatId: String) {
    mutableSelectedChatId.value = chatId
}

fun MyrmViewModel.setChatInput(text: String) {
    mutableChatInput.value = text
}

internal fun MyrmViewModel.currentChatId(): String? =
    mutableSelectedChatId.value.ifBlank { mutableChat.value.chatId ?: "" }.ifBlank { null }

internal fun MyrmViewModel.isCurrentSession(session: HostSession): Boolean =
    manager.activeSession.value === session

internal fun MyrmViewModel.isCurrentChat(session: HostSession, chatId: String): Boolean =
    manager.activeSession.value === session && currentChatId() == chatId

fun MyrmViewModel.openChat(chatId: String) {
    if (chatId.isBlank()) return
    mutableSelectedChatId.value = chatId
    mutableChatInput.value = ""
    mutableExternalApprovals.value = ChatApprovalsUiState()
    mutableApprovalNotice.value = null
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
    session.stopChat(chatId) { error ->
        if (vm.isCurrentSession(session) && chatId != null && vm.currentChatId() == chatId) {
            session.chatController.reportStopFailure(
                "Stopped locally, but remote cancel failed: ${error.message ?: "unknown error"}",
            )
        }
    }
}

fun MyrmViewModel.sendMessage(chatId: String, text: String) {
    if (chatId.isBlank() || text.isBlank()) return
    manager.activeSession.value?.chatController?.sendMessage(chatId, text.trim())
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
    } catch (cancel: CancellationException) {
        throw cancel
    } catch (error: Throwable) {
        if (isCurrentSession(session)) {
            mutableSpawn.update { it.copy(loading = false, error = error.message ?: "Failed to load spawn options") }
        }
    }
}

fun MyrmViewModel.spawnChat(
    agentId: String,
    projectId: String?,
    message: String,
    onSpawned: () -> Unit,
) {
    if (message.isBlank()) {
        mutableSpawn.update { it.copy(error = "Write an initial message first") }
        return
    }
    val vm = this
    val session = vm.manager.activeSession.value ?: return
    vm.viewModelScope.launch {
        vm.mutableSpawn.update { it.copy(loading = true, error = null) }
        try {
            val effectiveAgent = agentId.ifBlank { vm.mutableSpawn.value.options.defaultAgentId ?: "" }
            if (effectiveAgent.isBlank()) {
                vm.mutableSpawn.update { it.copy(loading = false, error = "Choose an agent first") }
                return@launch
            }
            val spawned = vm.manager.spawnSession(effectiveAgent, projectId?.takeIf { it.isNotBlank() }, message.trim())
            if (!vm.isCurrentSession(session)) return@launch
            vm.mutableSpawn.update { it.copy(loading = false, error = null) }
            vm.mutableSelectedChatId.value = spawned.chatId
            vm.mutableChatInput.value = ""
            vm.mutableExternalApprovals.value = ChatApprovalsUiState()
            vm.mutableTakeover.value = TakeoverUiState()
            vm.refreshChatApprovalsInternal(spawned.chatId)
            vm.sendMessage(spawned.chatId, message.trim())
            onSpawned()
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: Throwable) {
            if (vm.isCurrentSession(session)) {
                vm.mutableSpawn.update { it.copy(loading = false, error = error.message ?: "Spawn failed") }
            }
        }
    }
}
