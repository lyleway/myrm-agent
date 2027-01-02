package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.ApiException
import com.myrmagent.mobile.core.TokenScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.job
import kotlinx.coroutines.launch

internal fun ChatStreamController.runSendMessage(
    chatId: String,
    text: String,
    onAccepted: () -> Unit = {},
    onFailed: () -> Unit = {},
) {
    if (mutableState.value.chatId != null && mutableState.value.chatId != chatId) {
        attachJob?.cancel()
        historyJob?.cancel()
        attachJob = null
        historyJob = null
        prepareForChat(chatId)
    } else {
        mutableState.update { it.copy(chatId = chatId, error = null) }
    }
    actionJob?.cancel()
    actionJob =
        scope.launch {
            val job = currentCoroutineContext().job
            var userLineId: Long? = null
            var opened = false
            try {
                ensureCurrent(job, chatId)
                val turn = attempt { api.getTurnState(chatId, TokenScope.CHAT) }.getOrNull()
                ensureCurrent(job, chatId)
                updateTurn(turn)
                if (turn?.running == true) {
                    val result = api.steerChat(chatId, text, TokenScope.CHAT)
                    ensureCurrent(job, chatId)
                    if (!result.accepted) {
                        val message = result.message ?: "No active turn accepted the message"
                        mutableState.update { it.copy(error = message, statusDetail = message) }
                        onFailed()
                    } else {
                        appendUserLine(text)
                        mutableState.update { it.copy(error = null) }
                        onAccepted()
                    }
                    return@launch
                }
                attachJob?.cancel()
                attachJob = null
                historyJob?.cancel()
                historyJob = null
                ensureCurrent(job, chatId)
                ensureChatContext(chatId)
                ensureCurrent(job, chatId)
                userLineId = appendUserLine(text)
                mutableState.update {
                    it.copy(
                        chatId = chatId,
                        status = StreamStatus.CONNECTING,
                        statusDetail = null,
                        error = null,
                        streaming = true,
                    )
                }
                val body = turnBody(chatId, text = text, resumeValueJson = null, messageId = null)
                api.streamEvents(
                    "POST",
                    "/api/v1/agents/agent-stream",
                    body,
                    tokenScope = TokenScope.CHAT,
                    chatId = chatId,
                    onOpened = {
                        ensureCurrent(job, chatId)
                        opened = true
                        mutableState.update { it.copy(status = StreamStatus.LIVE, statusDetail = null) }
                        onAccepted()
                    },
                ) { block ->
                    ensureCurrent(job, chatId)
                    handleBlock(block)
                    ensureCurrent(job, chatId)
                    mutableState.update { it.copy(status = StreamStatus.LIVE, statusDetail = null, error = null) }
                }
                ensureCurrent(job, chatId)
                finishAssistantStreaming()
                mutableState.update { it.copy(status = StreamStatus.IDLE, statusDetail = "Turn stream ended") }
                refreshTurn(chatId)
                ensureCurrent(job, chatId)
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (error: Throwable) {
                if (!currentCoroutineContext().isActive || mutableState.value.chatId != chatId) {
                    throw CancellationException("Chat turn is no longer active")
                }
                val addedLineId = userLineId
                if (!opened && addedLineId != null) removeLine(addedLineId)
                finishAssistantStreaming()
                mutableState.update {
                    it.copy(
                        status = StreamStatus.STOPPED,
                        statusDetail = error.message ?: "Send failed",
                        error = error.message ?: "Send failed",
                    )
                }
                // Never report failure after the stream opened so drafts cannot cause duplicate sends.
                if (!opened) onFailed()
            }
        }
}

internal fun ChatStreamController.runResolveApproval(
    chatId: String,
    resumeValueJson: String,
    messageId: String?,
    onOpened: () -> Unit,
    onResult: (Result<ApprovalResumeOutcome>) -> Unit,
) {
    actionJob?.cancel()
    attachJob?.cancel()
    historyJob?.cancel()
    attachJob = null
    historyJob = null
    if (mutableState.value.chatId != null && mutableState.value.chatId != chatId) {
        prepareForChat(chatId)
    } else {
        mutableState.update {
            it.copy(chatId = chatId, status = StreamStatus.CONNECTING, statusDetail = null, error = null)
        }
    }
    actionJob =
        scope.launch {
            val job = currentCoroutineContext().job
            var opened = false
            try {
                ensureCurrent(job, chatId)
                ensureChatContext(chatId)
                ensureCurrent(job, chatId)
                val body = turnBody(chatId, text = null, resumeValueJson = resumeValueJson, messageId = messageId)
                api.streamEvents(
                    "POST",
                    "/api/v1/agents/agent-stream",
                    body,
                    tokenScope = TokenScope.CHAT,
                    chatId = chatId,
                    onOpened = {
                        ensureCurrent(job, chatId)
                        opened = true
                        onOpened()
                    },
                ) { block ->
                    ensureCurrent(job, chatId)
                    handleBlock(block)
                    ensureCurrent(job, chatId)
                    mutableState.update { it.copy(status = StreamStatus.LIVE, statusDetail = null, error = null) }
                }
                ensureCurrent(job, chatId)
                finishAssistantStreaming()
                mutableState.update { it.copy(status = StreamStatus.IDLE, statusDetail = "Approval stream ended") }
                refreshTurn(chatId)
                ensureCurrent(job, chatId)
                onResult(Result.success(ApprovalResumeOutcome.ACCEPTED))
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (error: Throwable) {
                if (!currentCoroutineContext().isActive || mutableState.value.chatId != chatId) {
                    throw CancellationException("Approval stream is no longer active")
                }
                if (!opened && error is ApiException && error.status == 409) {
                    mutableState.update {
                        it.copy(status = StreamStatus.IDLE, statusDetail = "Approval already resolved", error = null)
                    }
                    onResult(Result.success(ApprovalResumeOutcome.ALREADY_RESOLVED))
                    return@launch
                }
                if (opened) {
                    mutableState.update {
                        it.copy(
                            status = StreamStatus.STOPPED,
                            statusDetail = "Approval accepted; stream interrupted",
                            error = error.message ?: "Approval stream interrupted",
                        )
                    }
                    return@launch
                }
                finishAssistantStreaming()
                mutableState.update {
                    it.copy(
                        status = StreamStatus.STOPPED,
                        statusDetail = error.message ?: "Approval failed",
                        error = error.message ?: "Approval failed",
                    )
                }
                onResult(Result.failure(error))
            }
        }
}
