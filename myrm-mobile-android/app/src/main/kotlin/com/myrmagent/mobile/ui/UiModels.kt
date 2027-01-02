package com.myrmagent.mobile.ui

import com.myrmagent.mobile.session.CronJobUi
import com.myrmagent.mobile.session.ExternalApprovalRecord
import com.myrmagent.mobile.session.SpawnOptionsUi
import com.myrmagent.mobile.session.TakeoverSnapshotUi
import uniffi.myrm_mobile_core.MobileHubSessionsDto

data class HubUiState(
    val loading: Boolean = false,
    val sessions: MobileHubSessionsDto? = null,
    val error: String? = null,
)

data class TasksUiState(
    val loading: Boolean = false,
    val jobs: List<CronJobUi> = emptyList(),
    val restricted: Boolean = false,
    val errorKey: String? = null,
    val actionMessageKey: String? = null,
)

data class SpawnUiState(
    val loading: Boolean = false,
    val options: SpawnOptionsUi = SpawnOptionsUi(),
    val error: String? = null,
)

data class ChatApprovalsUiState(
    val loading: Boolean = false,
    val approvals: List<ExternalApprovalRecord> = emptyList(),
    val desktopOnly: Int = 0,
    val error: String? = null,
)

data class TakeoverUiState(
    val loading: Boolean = false,
    val snapshot: TakeoverSnapshotUi? = null,
    val unavailable: Boolean = false,
    val error: String? = null,
)

// Reserved receipt states aligned with WORKBENCH R12.
enum class ApprovalReceiptStatus {
    CONFIRMED,
    HANDLED_ON_DESKTOP,
    PENDING_CHECK,
}

data class ApprovalReceipt(
    val id: String,
    val label: String,
    val status: ApprovalReceiptStatus,
)

data class UiNotice(
    val key: String,
    val detail: String? = null,
    val isError: Boolean = false,
)

/** Pure helper determining whether composer submission may start a new spawned chat. */
object ComposerSubmissionGuard {
    fun canSubmitNewChat(text: String, isSpawning: Boolean, hasAgent: Boolean): Boolean =
        text.isNotBlank() && !isSpawning && hasAgent

    fun isPairedActiveHost(paired: Boolean?): Boolean = paired == true

    fun scrollTriggerKey(lastLineId: String?, lastLength: Int): String =
        if (lastLineId.isNullOrBlank()) "" else "$lastLineId:$lastLength"

    fun shouldRestoreDraftOnError(
        pendingDraft: String?,
        currentInput: String,
        streamStoppedWithError: Boolean,
    ): Boolean = !pendingDraft.isNullOrBlank() && currentInput.isBlank() && streamStoppedWithError
}
