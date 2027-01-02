package com.myrmagent.mobile.ui

import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

fun MyrmViewModel.refreshTakeoverSnapshot(chatId: String? = null) {
    val targetChatId = chatId?.takeIf { it.isNotBlank() } ?: this.currentChatId() ?: return
    val vm = this
    val session = vm.manager.activeSession.value ?: return
    vm.mutableTakeover.update { it.copy(loading = true, error = null) }
    vm.viewModelScope.launch {
        try {
            val snapshot = session.loadTakeoverSnapshot(targetChatId)
            if (!vm.isCurrentChat(session, targetChatId)) return@launch
            vm.mutableTakeover.value =
                if (snapshot == null) {
                    TakeoverUiState(unavailable = true)
                } else {
                    TakeoverUiState(snapshot = snapshot)
                }
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: Throwable) {
            if (vm.isCurrentChat(session, targetChatId)) {
                vm.mutableTakeover.update {
                    it.copy(loading = false, error = error.message ?: "Takeover snapshot unavailable")
                }
            }
        }
    }
}
