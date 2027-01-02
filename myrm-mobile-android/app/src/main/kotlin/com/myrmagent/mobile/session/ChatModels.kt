package com.myrmagent.mobile.session

data class ChatEvent(
    val id: Long,
    val type: String,
    val text: String,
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
    val events: List<ChatEvent> = emptyList(),
    val status: StreamStatus = StreamStatus.IDLE,
    val statusDetail: String? = null,
    val error: String? = null,
    val turnRunning: Boolean = false,
    val awaitingApproval: Boolean = false,
)

enum class ApprovalResumeOutcome {
    ACCEPTED,
    ALREADY_RESOLVED,
}
