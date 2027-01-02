package com.myrmagent.mobile.session

enum class ChatRole {
    USER,
    ASSISTANT,
}

data class ChatLine(
    val id: Long,
    val role: ChatRole,
    val text: String,
    val streaming: Boolean = false,
)

data class ChatToolProgress(
    val id: String,
    val label: String,
    val status: String,
    val detail: String? = null,
)

enum class StreamStatus {
    IDLE,
    CONNECTING,
    LIVE,
    RECONNECTING,
    STOPPED,
}

data class ChatUiState(
    val chatId: String? = null,
    val lines: List<ChatLine> = emptyList(),
    val toolProgress: List<ChatToolProgress> = emptyList(),
    val actionMode: String = "agent",
    val agentId: String? = null,
    val status: StreamStatus = StreamStatus.IDLE,
    val statusDetail: String? = null,
    val error: String? = null,
    val historyError: String? = null,
    val loadingHistory: Boolean = false,
    val loadingOlder: Boolean = false,
    val hasMoreHistory: Boolean = false,
    val nextCursor: String? = null,
    val streaming: Boolean = false,
    val turnRunning: Boolean = false,
    val awaitingApproval: Boolean = false,
)

enum class ApprovalResumeOutcome {
    ACCEPTED,
    ALREADY_RESOLVED,
}
