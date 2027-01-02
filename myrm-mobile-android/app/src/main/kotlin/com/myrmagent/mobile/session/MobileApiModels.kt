package com.myrmagent.mobile.session

import com.myrmagent.mobile.data.StoredProject
import java.net.URLEncoder

data class SpawnAgentUi(val id: String, val name: String)

data class SpawnOptionsUi(
    val agents: List<SpawnAgentUi> = emptyList(),
    val projects: List<StoredProject> = emptyList(),
    val defaultAgentId: String? = null,
)

data class SpawnedSessionUi(val chatId: String, val token: String)

data class ExternalApprovalRecord(
    val id: String,
    val actionType: String,
    val reason: String?,
    val severity: String,
    val summary: String,
    val chatId: String?,
    val createdAt: String,
    val expiresAt: String?,
)

data class ChatApprovalList(
    val approvals: List<ExternalApprovalRecord>,
    val desktopOnly: Int,
)

data class SteerResult(val accepted: Boolean, val message: String?)

enum class ExternalApprovalDecision(val wire: String) {
    APPROVE("approve"),
    DENY("deny"),
}

fun encodePathSegment(value: String): String = URLEncoder.encode(value, "UTF-8").replace("+", "%20")
