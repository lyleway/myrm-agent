package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.TokenScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.job
import kotlinx.coroutines.launch

/** Loads chat metadata, the latest history page on attach, and earlier pages through `before=next_cursor`. */
internal suspend fun ChatStreamController.loadChatHistory(chatId: String, job: Job) {
    val detailResult = attempt { api.getChatDetail(chatId, TokenScope.CHAT) }
    ensureCurrent(job, chatId)
    val pageResult = attempt { api.getChatMessages(chatId, limit = HISTORY_PAGE_SIZE, tokenScope = TokenScope.CHAT) }
    ensureCurrent(job, chatId)
    val detail = detailResult.getOrNull()
    val page = pageResult.getOrNull()
    if (detail != null) contextChatId = chatId
    mutableState.update { current ->
        if (current.chatId != chatId) {
            current
        } else {
            current.copy(
                lines = page?.let { historyLines(it.messages) } ?: current.lines,
                actionMode = detail?.actionMode ?: current.actionMode,
                agentId = detail?.agentId ?: current.agentId,
                hasMoreHistory = page?.hasMore ?: false,
                nextCursor = page?.nextCursor,
                loadingHistory = false,
                historyError =
                    pageResult.exceptionOrNull()?.let {
                        "History unavailable: ${it.message ?: "request failed"}"
                    },
            )
        }
    }
}

internal fun ChatStreamController.runLoadOlderHistory(chatId: String) {
    val current = mutableState.value
    if (chatId.isBlank() || current.chatId != chatId || current.loadingOlder) return
    val cursor = current.nextCursor ?: return
    historyJob?.cancel()
    mutableState.update { it.copy(loadingOlder = true, historyError = null) }
    historyJob =
        scope.launch {
            val job = currentCoroutineContext().job
            try {
                val page = api.getChatMessages(chatId, before = cursor, tokenScope = TokenScope.CHAT)
                ensureCurrent(job, chatId)
                val older = historyLines(page.messages)
                mutableState.update { state ->
                    if (state.chatId != chatId) {
                        state
                    } else {
                        state.copy(
                            lines = older + state.lines,
                            hasMoreHistory = page.hasMore,
                            nextCursor = page.nextCursor,
                            loadingOlder = false,
                        )
                    }
                }
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (error: Throwable) {
                if (mutableState.value.chatId == chatId) {
                    mutableState.update {
                        it.copy(
                            loadingOlder = false,
                            historyError = "Older history unavailable: ${error.message ?: "request failed"}",
                        )
                    }
                }
            }
        }
}

private const val HISTORY_PAGE_SIZE = 50
