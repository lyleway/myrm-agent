package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.SecureApiClient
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
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import uniffi.myrm_mobile_core.ToolApprovalBatchDto
import java.util.TimeZone
import java.util.UUID

/**
 * Incremental SSE consumer for a chat attach stream or an agent-stream turn. Disconnected states stay visible; only
 * safe-read attach is retried, and write/turn requests are never auto-replayed.
 */
class ChatStreamController(
    private val api: SecureApiClient,
    private val scope: CoroutineScope,
    private val onApproval: (ToolApprovalBatchDto) -> Unit,
) {
    private val mutableState = MutableStateFlow(ChatUiState())
    val state: StateFlow<ChatUiState> = mutableState.asStateFlow()
    private var activeJob: Job? = null
    private var nextEventId: Long = 1L

    fun attach(chatId: String) {
        activeJob?.cancel()
        mutableState.value = ChatUiState(chatId = chatId, status = StreamStatus.CONNECTING)
        activeJob = scope.launch { attachLoop(chatId) }
    }

    private suspend fun attachLoop(chatId: String) {
        var backoffMillis = INITIAL_BACKOFF_MILLIS
        while (currentCoroutineContext().isActive) {
            try {
                if (mutableState.value.events.isEmpty()) {
                    mutableState.update { it.copy(status = StreamStatus.CONNECTING) }
                }
                api.streamEvents("GET", "/api/v1/agents/chat/$chatId/attach") { block ->
                    handleBlock(block)
                    mutableState.update { it.copy(status = StreamStatus.LIVE, statusDetail = null, error = null) }
                }
                mutableState.update {
                    it.copy(status = StreamStatus.RECONNECTING, statusDetail = "Stream ended; reconnecting")
                }
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (error: Throwable) {
                mutableState.update {
                    it.copy(status = StreamStatus.RECONNECTING, statusDetail = error.message ?: "Connection lost")
                }
            }
            delay(backoffMillis)
            backoffMillis = (backoffMillis * 2).coerceAtMost(MAX_BACKOFF_MILLIS)
        }
    }

    fun stop() {
        activeJob?.cancel()
        activeJob = null
        mutableState.update { it.copy(status = StreamStatus.STOPPED, statusDetail = "Stopped") }
    }

    fun reset() {
        activeJob?.cancel()
        activeJob = null
        mutableState.value = ChatUiState()
    }

    fun sendMessage(chatId: String, text: String) {
        activeJob?.cancel()
        activeJob =
            scope.launch {
                mutableState.update {
                    it.copy(chatId = chatId, status = StreamStatus.CONNECTING, statusDetail = null, error = null)
                }
                try {
                    val body = turnBody(chatId, text = text, resumeValueJson = null)
                    api.streamEvents("POST", "/api/v1/agents/agent-stream", body) { block ->
                        handleBlock(block)
                        mutableState.update { it.copy(status = StreamStatus.LIVE, statusDetail = null, error = null) }
                    }
                    mutableState.update { it.copy(status = StreamStatus.IDLE, statusDetail = "Turn stream ended") }
                } catch (cancel: CancellationException) {
                    throw cancel
                } catch (error: Throwable) {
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

    fun resolveApproval(chatId: String, resumeValueJson: String, onResult: (Result<Unit>) -> Unit) {
        activeJob?.cancel()
        activeJob =
            scope.launch {
                mutableState.update {
                    it.copy(chatId = chatId, status = StreamStatus.CONNECTING, statusDetail = null, error = null)
                }
                try {
                    val body = turnBody(chatId, text = null, resumeValueJson = resumeValueJson)
                    api.streamEvents("POST", "/api/v1/agents/agent-stream", body) { block ->
                        handleBlock(block)
                        mutableState.update { it.copy(status = StreamStatus.LIVE, statusDetail = null, error = null) }
                    }
                    mutableState.update { it.copy(status = StreamStatus.IDLE, statusDetail = "Approval stream ended") }
                    onResult(Result.success(Unit))
                } catch (cancel: CancellationException) {
                    throw cancel
                } catch (error: Throwable) {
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

    private fun handleBlock(block: String) {
        when (val parsed = SseEventParser.parse(block)) {
            is ParsedSseEvent.Summary -> append(parsed.type, parsed.text)
            is ParsedSseEvent.Approval -> onApproval(parsed.batch)
            ParsedSseEvent.Ignore -> Unit
        }
    }

    private fun append(type: String, text: String) {
        mutableState.update { current ->
            val event = ChatEvent(nextEventId++, type, text)
            current.copy(events = (current.events + event).takeLast(MAX_EVENTS))
        }
    }

    private fun turnBody(chatId: String, text: String?, resumeValueJson: String?): String =
        buildJsonObject {
            put("message_id", "r-${UUID.randomUUID()}")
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
