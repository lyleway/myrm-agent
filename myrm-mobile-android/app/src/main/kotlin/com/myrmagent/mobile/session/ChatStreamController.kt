package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.ApiException
import com.myrmagent.mobile.core.SecureApiClient
import com.myrmagent.mobile.core.TokenScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.job
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import uniffi.myrm_mobile_core.ToolApprovalBatchDto
import uniffi.myrm_mobile_core.TurnStateDto
import java.util.TimeZone
import java.util.UUID

/**
 * Incremental SSE consumer for a chat attach stream or an agent-stream turn. Attach reconnects only while the server
 * still reports a running or approval-parked turn; 401/403 stop immediately. Writes/turns are never auto-replayed.
 * Every callback/state update is guarded by the active job and chat id so a cancelled blocking stream can never
 * overwrite a newer chat or revive a stopped state.
 */
class ChatStreamController(
    private val api: SecureApiClient,
    private val scope: CoroutineScope,
    private val onApproval: (ToolApprovalBatchDto, String?) -> Unit,
) {
    private val mutableState = MutableStateFlow(ChatUiState())
    val state: StateFlow<ChatUiState> = mutableState.asStateFlow()
    private var attachJob: Job? = null
    private var actionJob: Job? = null
    private var nextEventId: Long = 1L

    fun attach(chatId: String) {
        attachJob?.cancel()
        actionJob?.cancel()
        mutableState.value = ChatUiState(chatId = chatId, status = StreamStatus.CONNECTING)
        attachJob = scope.launch { attachLoop(chatId) }
    }

    private suspend fun attachLoop(chatId: String) {
        var backoffMillis = INITIAL_BACKOFF_MILLIS
        val job = currentCoroutineContext().job
        while (currentCoroutineContext().isActive) {
            try {
                ensureCurrent(job, chatId)
                if (mutableState.value.events.isEmpty()) {
                    mutableState.update { it.copy(status = StreamStatus.CONNECTING) }
                }
                val path = "/api/v1/agents/chat/${encodePathSegment(chatId)}/attach"
                api.streamEvents("GET", path, tokenScope = TokenScope.CHAT, chatId = chatId) { block ->
                    ensureCurrent(job, chatId)
                    handleBlock(block)
                    ensureCurrent(job, chatId)
                    backoffMillis = INITIAL_BACKOFF_MILLIS
                    mutableState.update { it.copy(status = StreamStatus.LIVE, statusDetail = null, error = null) }
                }
                ensureCurrent(job, chatId)
                val turn = runCatching { api.getTurnState(chatId, TokenScope.CHAT) }.getOrNull()
                ensureCurrent(job, chatId)
                updateTurn(turn)
                if (turn?.running == true || turn?.awaitingApproval == true) {
                    mutableState.update {
                        it.copy(status = StreamStatus.RECONNECTING, statusDetail = "Stream ended; checking turn")
                    }
                } else {
                    mutableState.update {
                        it.copy(status = StreamStatus.IDLE, statusDetail = "Turn ended", error = null)
                    }
                    return
                }
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (error: Throwable) {
                if (!currentCoroutineContext().isActive || mutableState.value.chatId != chatId) {
                    throw CancellationException("Chat stream is no longer active")
                }
                if (stopForFatalError(chatId, error)) return
                mutableState.update {
                    it.copy(
                        status = StreamStatus.RECONNECTING,
                        statusDetail = error.message ?: "Connection lost",
                    )
                }
            }
            ensureCurrent(job, chatId)
            delay(backoffMillis)
            backoffMillis = (backoffMillis * 2).coerceAtMost(MAX_BACKOFF_MILLIS)
        }
    }

    private suspend fun stopForFatalError(chatId: String, error: Throwable): Boolean {
        val job = currentCoroutineContext().job
        ensureCurrent(job, chatId)
        if (error is HostTokenUnavailableException) {
            mutableState.update {
                it.copy(status = StreamStatus.STOPPED, statusDetail = error.message, error = error.message)
            }
            return true
        }
        if (error !is ApiException) return false
        return when (error.status) {
            401, 403 -> {
                val message = "Not authorized for this chat (HTTP ${error.status})"
                mutableState.update { it.copy(status = StreamStatus.STOPPED, statusDetail = message, error = message) }
                true
            }
            404 -> {
                val turn = runCatching { api.getTurnState(chatId, TokenScope.CHAT) }.getOrNull()
                ensureCurrent(job, chatId)
                updateTurn(turn)
                if (turn?.running == true || turn?.awaitingApproval == true) {
                    mutableState.update {
                        it.copy(status = StreamStatus.RECONNECTING, statusDetail = "Turn starting; retrying")
                    }
                    false
                } else {
                    mutableState.update {
                        it.copy(status = StreamStatus.IDLE, statusDetail = "No active turn", error = null)
                    }
                    true
                }
            }
            else -> false
        }
    }

    fun stop() {
        attachJob?.cancel()
        actionJob?.cancel()
        attachJob = null
        actionJob = null
        mutableState.update { it.copy(status = StreamStatus.STOPPED, statusDetail = "Stopped") }
    }

    fun reportStopFailure(message: String) {
        mutableState.update {
            it.copy(status = StreamStatus.STOPPED, statusDetail = message, error = message)
        }
    }

    fun reset() {
        attachJob?.cancel()
        actionJob?.cancel()
        attachJob = null
        actionJob = null
        mutableState.value = ChatUiState()
    }

    fun sendMessage(chatId: String, text: String) {
        if (mutableState.value.chatId != null && mutableState.value.chatId != chatId) {
            attachJob?.cancel()
            attachJob = null
            mutableState.value = ChatUiState(chatId = chatId, status = StreamStatus.CONNECTING)
        } else {
            mutableState.update { it.copy(chatId = chatId, error = null) }
        }
        actionJob?.cancel()
        actionJob =
            scope.launch {
                val job = currentCoroutineContext().job
                try {
                    ensureCurrent(job, chatId)
                    val turn = runCatching { api.getTurnState(chatId, TokenScope.CHAT) }.getOrNull()
                    ensureCurrent(job, chatId)
                    updateTurn(turn)
                    if (turn?.running == true) {
                        val result = api.steerChat(chatId, text, TokenScope.CHAT)
                        ensureCurrent(job, chatId)
                        if (!result.accepted) {
                            val message = result.message ?: "No active turn accepted the message"
                            mutableState.update { it.copy(error = message, statusDetail = message) }
                        } else {
                            mutableState.update { it.copy(error = null) }
                        }
                        return@launch
                    }
                    attachJob?.cancel()
                    attachJob = null
                    ensureCurrent(job, chatId)
                    mutableState.update {
                        it.copy(chatId = chatId, status = StreamStatus.CONNECTING, statusDetail = null, error = null)
                    }
                    val body = turnBody(chatId, text = text, resumeValueJson = null, messageId = null)
                    api.streamEvents(
                        "POST",
                        "/api/v1/agents/agent-stream",
                        body,
                        tokenScope = TokenScope.CHAT,
                        chatId = chatId,
                    ) { block ->
                        ensureCurrent(job, chatId)
                        handleBlock(block)
                        ensureCurrent(job, chatId)
                        mutableState.update { it.copy(status = StreamStatus.LIVE, statusDetail = null, error = null) }
                    }
                    ensureCurrent(job, chatId)
                    mutableState.update { it.copy(status = StreamStatus.IDLE, statusDetail = "Turn stream ended") }
                    refreshTurn(chatId)
                    ensureCurrent(job, chatId)
                } catch (cancel: CancellationException) {
                    throw cancel
                } catch (error: Throwable) {
                    if (!currentCoroutineContext().isActive || mutableState.value.chatId != chatId) {
                        throw CancellationException("Chat turn is no longer active")
                    }
                    mutableState.update {
                        it.copy(
                            status = StreamStatus.STOPPED,
                            statusDetail = error.message ?: "Send failed",
                            error = error.message ?: "Send failed",
                        )
                    }
                }
            }
    }

    fun resolveApproval(
        chatId: String,
        resumeValueJson: String,
        messageId: String?,
        onOpened: () -> Unit,
        onResult: (Result<ApprovalResumeOutcome>) -> Unit,
    ) {
        actionJob?.cancel()
        attachJob?.cancel()
        attachJob = null
        if (mutableState.value.chatId != null && mutableState.value.chatId != chatId) {
            mutableState.value = ChatUiState(chatId = chatId, status = StreamStatus.CONNECTING)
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

    private fun ensureCurrent(job: Job?, chatId: String) {
        if (job?.isActive != true || mutableState.value.chatId != chatId) {
            throw CancellationException("Chat stream is no longer active")
        }
    }

    private suspend fun refreshTurn(chatId: String) {
        val turn = runCatching { api.getTurnState(chatId, TokenScope.CHAT) }.getOrNull()
        if (mutableState.value.chatId == chatId) updateTurn(turn)
    }

    private fun updateTurn(turn: TurnStateDto?) {
        if (turn == null) return
        mutableState.update { it.copy(turnRunning = turn.running, awaitingApproval = turn.awaitingApproval) }
    }

    private fun handleBlock(block: String) {
        when (val parsed = SseEventParser.parse(block)) {
            is ParsedSseEvent.Summary -> append(parsed.type, parsed.text)
            is ParsedSseEvent.Approval -> onApproval(parsed.batch, parsed.messageId)
            ParsedSseEvent.Ignore -> Unit
        }
    }

    private fun append(type: String, text: String) {
        mutableState.update { current ->
            val event = ChatEvent(nextEventId++, type, text)
            current.copy(events = (current.events + event).takeLast(MAX_EVENTS))
        }
    }

    private fun turnBody(chatId: String, text: String?, resumeValueJson: String?, messageId: String?): String =
        buildJsonObject {
            put("message_id", messageId?.takeIf { it.isNotBlank() } ?: "r-${UUID.randomUUID()}")
            put("chat_id", chatId)
            put("query", text ?: "")
            put("action_mode", "agent")
            put("timezone", TimeZone.getDefault().id)
            if (resumeValueJson != null) {
                put("resume_value", Json.parseToJsonElement(resumeValueJson))
            }
        }.toString()

    private companion object {
        const val MAX_EVENTS = 200
        const val INITIAL_BACKOFF_MILLIS = 2_000L
        const val MAX_BACKOFF_MILLIS = 15_000L
    }
}
