package com.myrmagent.mobile.session

import com.myrmagent.mobile.data.StoredProject
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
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

internal fun jsonStringField(obj: JsonObject, name: String): String? {
    val value = obj[name] as? JsonPrimitive ?: return null
    if (value.isString) return value.content.takeIf { it.isNotEmpty() }
    return value.content.takeIf { it.isNotEmpty() && it != "null" }
}

internal fun jsonBooleanField(obj: JsonObject, name: String): Boolean? =
    (obj[name] as? JsonPrimitive)?.content?.toBooleanStrictOrNull()

internal fun jsonIntField(obj: JsonObject, name: String): Int? =
    (obj[name] as? JsonPrimitive)?.content?.toIntOrNull()
