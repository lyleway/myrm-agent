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
 * Incremental SSE consumer and chat history owner. Attach loads chat metadata and the latest message page before
 * opening the stream, reconnects only while the server still reports a running or approval-parked turn, and never
 * replays writes. Every callback/state update is guarded by the active job and chat id so a cancelled blocking stream
 * can never overwrite a newer chat or revive a stopped state.
 */
class ChatStreamController(
    internal val api: SecureApiClient,
    internal val scope: CoroutineScope,
    private val onApproval: (ToolApprovalBatchDto, String?) -> Unit,
) {
    internal val mutableState = MutableStateFlow(ChatUiState())
    val state: StateFlow<ChatUiState> = mutableState.asStateFlow()
    internal var attachJob: Job? = null
    internal var actionJob: Job? = null
    internal var historyJob: Job? = null
    internal var contextChatId: String? = null
    private var nextLineId: Long = 1L

    fun attach(chatId: String) {
        cancelBackgroundJobs()
        contextChatId = null
        mutableState.value = ChatUiState(chatId = chatId, status = StreamStatus.CONNECTING, loadingHistory = true)
        attachJob =
            scope.launch {
                val job = currentCoroutineContext().job
                this@ChatStreamController.loadChatHistory(chatId, job)
                ensureCurrent(job, chatId)
                attachLoop(chatId)
            }
    }

    fun sendMessage(
        chatId: String,
        text: String,
        onAccepted: () -> Unit = {},
        onFailed: () -> Unit = {},
    ) = this.runSendMessage(chatId, text, onAccepted, onFailed)

    fun resolveApproval(
        chatId: String,
        resumeValueJson: String,
        messageId: String?,
        onOpened: () -> Unit,
        onResult: (Result<ApprovalResumeOutcome>) -> Unit,
    ) = this.runResolveApproval(chatId, resumeValueJson, messageId, onOpened, onResult)

    fun loadOlderHistory(chatId: String) = this.runLoadOlderHistory(chatId)

    internal fun historyLines(messages: List<ChatHistoryMessage>): List<ChatLine> =
        messages.mapNotNull { message ->
            val role =
                when (message.role.lowercase()) {
                    "user" -> ChatRole.USER
                    "assistant" -> ChatRole.ASSISTANT
                    else -> return@mapNotNull null
                }
            if (message.content.isBlank()) return@mapNotNull null
            ChatLine(newLineId(), role, message.content)
        }

    private suspend fun attachLoop(chatId: String) {
        var backoffMillis = INITIAL_BACKOFF_MILLIS
        val job = currentCoroutineContext().job
        while (currentCoroutineContext().isActive) {
            try {
                ensureCurrent(job, chatId)
                val path = "/api/v1/agents/chat/${encodePathSegment(chatId)}/attach"
                api.streamEvents("GET", path, tokenScope = TokenScope.CHAT, chatId = chatId) { block ->
                    ensureCurrent(job, chatId)
                    handleBlock(block)
                    ensureCurrent(job, chatId)
                    backoffMillis = INITIAL_BACKOFF_MILLIS
                    mutableState.update { it.copy(status = StreamStatus.LIVE, statusDetail = null, error = null) }
                }
                ensureCurrent(job, chatId)
                val turn = attempt { api.getTurnState(chatId, TokenScope.CHAT) }.getOrNull()
                ensureCurrent(job, chatId)
                updateTurn(turn)
                if (turn?.running == true || turn?.awaitingApproval == true) {
                    mutableState.update {
                        it.copy(status = StreamStatus.RECONNECTING, statusDetail = "Stream ended; checking turn")
                    }
                } else {
                    finishAssistantStreaming()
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
                val turn = attempt { api.getTurnState(chatId, TokenScope.CHAT) }.getOrNull()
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
        cancelBackgroundJobs()
        finishAssistantStreaming()
        mutableState.update {
            it.copy(
                status = StreamStatus.STOPPED,
                statusDetail = "Stopped",
                loadingHistory = false,
                loadingOlder = false,
            )
        }
    }

    fun reportStopFailure(message: String) {
        mutableState.update {
            it.copy(status = StreamStatus.STOPPED, statusDetail = message, error = message)
        }
    }

    fun reset() {
        cancelBackgroundJobs()
        contextChatId = null
        synchronized(this) { nextLineId = 1L }
        mutableState.value = ChatUiState()
    }

    internal fun cancelBackgroundJobs() {
        attachJob?.cancel()
        actionJob?.cancel()
        historyJob?.cancel()
        attachJob = null
        actionJob = null
        historyJob = null
    }

    internal fun prepareForChat(chatId: String) {
        contextChatId = null
        mutableState.value = ChatUiState(chatId = chatId, status = StreamStatus.CONNECTING)
    }

    internal fun ensureCurrent(job: Job?, chatId: String) {
        if (job?.isActive != true || mutableState.value.chatId != chatId) {
            throw CancellationException("Chat stream is no longer active")
        }
    }

    internal fun handleBlock(block: String) {
        when (val parsed = SseEventParser.parse(block)) {
            is ParsedSseEvent.Summary -> {
                if (parsed.type in TEXT_EVENT_TYPES) appendAssistantText(parsed.text)
            }
            is ParsedSseEvent.Approval -> onApproval(parsed.batch, parsed.messageId)
            is ParsedSseEvent.Snapshot -> applySnapshot(parsed)
            ParsedSseEvent.MessageEnd -> finishAssistantStreaming()
            ParsedSseEvent.Cancelled -> {
                finishAssistantStreaming()
                mutableState.update { it.copy(statusDetail = "Cancelled") }
            }
            is ParsedSseEvent.ToolProgress -> applyToolProgress(parsed)
            is ParsedSseEvent.Error -> {
                finishAssistantStreaming()
                mutableState.update { it.copy(error = parsed.message, statusDetail = parsed.message) }
            }
            ParsedSseEvent.Ignore -> Unit
        }
    }

    internal fun appendAssistantText(text: String) {
        if (text.isEmpty()) return
        mutableState.update { current ->
            val last = current.lines.lastOrNull()
            val lines =
                if (last != null && last.role == ChatRole.ASSISTANT && last.streaming) {
                    current.lines.dropLast(1) + last.copy(text = last.text + text)
                } else {
                    current.lines + ChatLine(newLineId(), ChatRole.ASSISTANT, text, streaming = true)
                }
            current.copy(lines = lines, streaming = true)
        }
    }

    internal fun appendUserLine(text: String): Long {
        val id = newLineId()
        mutableState.update { current -> current.copy(lines = current.lines + ChatLine(id, ChatRole.USER, text)) }
        return id
    }

    internal fun removeLine(id: Long) {
        mutableState.update { current -> current.copy(lines = current.lines.filterNot { it.id == id }) }
    }

    private fun applySnapshot(snapshot: ParsedSseEvent.Snapshot) {
        mutableState.update { current ->
            val last = current.lines.lastOrNull()
            val lines =
                if (snapshot.content.isNotEmpty()) {
                    if (last != null && last.role == ChatRole.ASSISTANT && last.streaming) {
                        current.lines.dropLast(1) + last.copy(text = snapshot.content)
                    } else {
                        current.lines + ChatLine(newLineId(), ChatRole.ASSISTANT, snapshot.content, streaming = true)
                    }
                } else {
                    current.lines
                }
            current.copy(
                lines = lines,
                toolProgress =
                    if (snapshot.progress.isNotEmpty()) {
                        snapshot.progress.takeLast(MAX_PROGRESS)
                    } else {
                        current.toolProgress
                    },
                streaming = true,
            )
        }
    }

    private fun applyToolProgress(progress: ParsedSseEvent.ToolProgress) {
        mutableState.update { current ->
            val index = current.toolProgress.indexOfFirst { it.id == progress.id }
            val updated =
                if (index >= 0) {
                    current.toolProgress.mapIndexed { itemIndex, item ->
                        if (itemIndex == index) {
                            item.copy(
                                label = progress.label.ifBlank { item.label },
                                status = progress.status,
                                detail = progress.detail ?: item.detail,
                            )
                        } else {
                            item
                        }
                    }
                } else {
                    current.toolProgress + ChatToolProgress(progress.id, progress.label, progress.status, progress.detail)
                }
            current.copy(toolProgress = updated.takeLast(MAX_PROGRESS))
        }
    }

    internal fun finishAssistantStreaming() {
        mutableState.update { current ->
            current.copy(
                lines = current.lines.map { if (it.streaming) it.copy(streaming = false) else it },
                streaming = false,
            )
        }
    }

    internal suspend fun refreshTurn(chatId: String) {
        val turn = attempt { api.getTurnState(chatId, TokenScope.CHAT) }.getOrNull()
        if (mutableState.value.chatId == chatId) updateTurn(turn)
    }

    internal suspend fun ensureChatContext(chatId: String) {
        if (contextChatId == chatId) return
        val detail = attempt { api.getChatDetail(chatId, TokenScope.CHAT) }.getOrNull() ?: return
        contextChatId = chatId
        if (mutableState.value.chatId == chatId) {
            mutableState.update { it.copy(actionMode = detail.actionMode, agentId = detail.agentId) }
        }
    }

    internal fun updateTurn(turn: TurnStateDto?) {
        if (turn == null) return
        mutableState.update { it.copy(turnRunning = turn.running, awaitingApproval = turn.awaitingApproval) }
    }

    internal fun turnBody(
        chatId: String,
        text: String?,
        resumeValueJson: String?,
        messageId: String?,
    ): String {
        val state = mutableState.value
        val actionMode = if (state.chatId == chatId) state.actionMode else "agent"
        val agentId = if (state.chatId == chatId) state.agentId else null
        return buildJsonObject {
            put("message_id", messageId?.takeIf { it.isNotBlank() } ?: "r-${UUID.randomUUID()}")
            put("chat_id", chatId)
            put("query", text ?: "")
            put("action_mode", actionMode)
            put("timezone", TimeZone.getDefault().id)
            if (!agentId.isNullOrBlank()) put("agent_id", agentId)
            if (resumeValueJson != null) {
                put("resume_value", Json.parseToJsonElement(resumeValueJson))
            }
        }.toString()
    }

    internal fun newLineId(): Long = synchronized(this) { nextLineId++ }

    internal suspend fun <T> attempt(block: suspend () -> T): Result<T> =
        try {
            Result.success(block())
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: Throwable) {
            Result.failure(error)
        }

    private companion object {
        const val MAX_PROGRESS = 8
        const val INITIAL_BACKOFF_MILLIS = 2_000L
        const val MAX_BACKOFF_MILLIS = 15_000L
        val TEXT_EVENT_TYPES = setOf("text", "delta", "token", "message", "assistant_message")
    }
}
