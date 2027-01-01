package com.myrmagent.mobile.ui

import com.myrmagent.mobile.session.CronJobUi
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
