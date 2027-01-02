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
    val error: String? = null,
    val actionMessage: String? = null,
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
