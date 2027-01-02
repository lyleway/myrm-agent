package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.ApiException
import com.myrmagent.mobile.core.SecureApiClient
import com.myrmagent.mobile.core.TokenScope
import com.myrmagent.mobile.data.StoredProject
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import uniffi.myrm_mobile_core.MobileHubSessionsDto
import uniffi.myrm_mobile_core.OpenedResponse
import uniffi.myrm_mobile_core.TurnStateDto
import uniffi.myrm_mobile_core.parseTurnStateResponse

class CronAccessException(message: String) : Exception(message)

data class CronJobUi(
    val id: String,
    val name: String,
    val status: String,
    val jobType: String,
    val schedule: String,
    val nextRunAt: String?,
    val lastStatus: String?,
    val lastError: String?,
)

suspend fun SecureApiClient.getHub(tokenScope: TokenScope = TokenScope.HUB): MobileHubSessionsDto {
    val opened = executeJson("GET", "/api/v1/remote-access/mobile/sessions", tokenScope = tokenScope)
    ensureOk(opened)
    return parseMobileSessions(opened)
}

suspend fun SecureApiClient.getSpawnOptions(tokenScope: TokenScope = TokenScope.HUB): SpawnOptionsUi {
    val opened = executeJson("GET", "/api/v1/remote-access/mobile/spawn-options", tokenScope = tokenScope)
    ensureOk(opened)
    val root = Json.parseToJsonElement(SecureApiClient.bodyText(opened)) as? JsonObject
        ?: error("Spawn options response is not a JSON object")
    val data = root["data"] as? JsonObject ?: error("Spawn options response has no data object")
    val agents =
        (data["agents"] as? JsonArray)?.mapNotNull { item ->
            val obj = item as? JsonObject ?: return@mapNotNull null
            val id = stringOf(obj, "id") ?: return@mapNotNull null
            SpawnAgentUi(id, stringOf(obj, "name") ?: id)
        } ?: emptyList()
    val projects =
        (data["projects"] as? JsonArray)?.mapNotNull { item ->
            val obj = item as? JsonObject ?: return@mapNotNull null
            val id = stringOf(obj, "id") ?: return@mapNotNull null
            StoredProject(id, stringOf(obj, "name") ?: id)
        } ?: emptyList()
    return SpawnOptionsUi(agents, projects, stringOf(data, "defaultAgentId"))
}

suspend fun SecureApiClient.spawnChat(
    agentId: String,
    projectId: String?,
    initialMessage: String,
    tokenScope: TokenScope = TokenScope.HUB,
): SpawnedSessionUi {
    val body =
        buildJsonObject {
            put("agent_id", agentId)
            projectId?.takeIf { it.isNotBlank() }?.let { put("project_id", it) }
            put("initial_message", initialMessage)
        }.toString()
    val opened = executeJson("POST", "/api/v1/remote-access/mobile/spawn", body, tokenScope = tokenScope)
    ensureOk(opened)
    val root = Json.parseToJsonElement(SecureApiClient.bodyText(opened)) as? JsonObject
        ?: error("Spawn response is not a JSON object")
    val data = root["data"] as? JsonObject ?: error("Spawn response has no data object")
    val chatId = stringOf(data, "chatId") ?: error("Spawn response has no chatId")
    val token = stringOf(data, "token") ?: error("Spawn response has no token")
    return SpawnedSessionUi(chatId, token)
}

suspend fun SecureApiClient.getTurnState(
    chatId: String,
    tokenScope: TokenScope = TokenScope.CHAT,
): TurnStateDto {
    val path = "/api/v1/agents/chat/${encodePathSegment(chatId)}/turn-state"
    val opened = executeJson("GET", path, tokenScope = tokenScope, chatId = chatId)
    ensureOk(opened)
    return parseTurnStateResponse(SecureApiClient.bodyText(opened))
}

suspend fun SecureApiClient.steerChat(
    chatId: String,
    message: String,
    tokenScope: TokenScope = TokenScope.CHAT,
): SteerResult {
    val path = "/api/v1/agents/chats/${encodePathSegment(chatId)}/steer"
    val body = buildJsonObject { put("message", message) }.toString()
    val opened = executeJson("POST", path, body, tokenScope = tokenScope, chatId = chatId)
    ensureOk(opened)
    val root = Json.parseToJsonElement(SecureApiClient.bodyText(opened)) as? JsonObject ?: return SteerResult(true, null)
    val accepted = (root["success"] as? JsonPrimitive)?.content?.toBooleanStrictOrNull() ?: true
    return SteerResult(accepted, stringOf(root, "message"))
}

suspend fun SecureApiClient.cancelChat(
    chatId: String,
    tokenScope: TokenScope = TokenScope.CHAT,
): Boolean {
    val path = "/api/v1/agents/chats/${encodePathSegment(chatId)}/cancel"
    val opened = executeJson("POST", path, "{}", tokenScope = tokenScope, chatId = chatId)
    ensureOk(opened)
    val root = Json.parseToJsonElement(SecureApiClient.bodyText(opened)) as? JsonObject ?: return true
    return (root["success"] as? JsonPrimitive)?.content?.toBooleanStrictOrNull() ?: true
}

suspend fun SecureApiClient.getChatApprovals(
    chatId: String,
    tokenScope: TokenScope = TokenScope.CHAT,
): ChatApprovalList {
    val path = "/api/v1/chats/${encodePathSegment(chatId)}/approvals"
    val opened = executeJson("GET", path, tokenScope = tokenScope, chatId = chatId)
    ensureOk(opened)
    val root = Json.parseToJsonElement(SecureApiClient.bodyText(opened)) as? JsonObject
        ?: error("Approval list response is not a JSON object")
    val approvals =
        (root["approvals"] as? JsonArray)?.mapNotNull { item ->
            val obj = item as? JsonObject ?: return@mapNotNull null
            val id = stringOf(obj, "id") ?: return@mapNotNull null
            ExternalApprovalRecord(
                id = id,
                actionType = stringOf(obj, "action_type") ?: "unknown",
                reason = stringOf(obj, "reason"),
                severity = stringOf(obj, "severity") ?: "info",
                summary = summarizeApprovalPayload(obj["payload"]),
                chatId = stringOf(obj, "chat_id"),
                createdAt = stringOf(obj, "created_at") ?: "",
                expiresAt = stringOf(obj, "expires_at"),
            )
        } ?: emptyList()
    val desktopOnly = stringOf(root, "desktop_only")?.toIntOrNull() ?: 0
    return ChatApprovalList(approvals, desktopOnly)
}

suspend fun SecureApiClient.resolveChatApproval(
    chatId: String,
    approvalId: String,
    decision: ExternalApprovalDecision,
    tokenScope: TokenScope = TokenScope.CHAT,
): Boolean {
    val path =
        "/api/v1/chats/${encodePathSegment(chatId)}/approvals/${encodePathSegment(approvalId)}/resolve"
    val body = buildJsonObject { put("decision", decision.wire) }.toString()
    val opened = executeJson("POST", path, body, tokenScope = tokenScope, chatId = chatId)
    if (opened.status.toInt() == 404) return false
    ensureOk(opened)
    return true
}

suspend fun SecureApiClient.getCronJobs(limit: Int = 20): List<CronJobUi> {
    val opened = executeJson("GET", "/api/v1/cron/?limit=$limit")
    cronEnsureOk(opened)
    val text = SecureApiClient.bodyText(opened)
    val root = Json.parseToJsonElement(text) as? JsonObject ?: error("Cron response is not a JSON object")
    val items = root["items"] as? JsonArray ?: return emptyList()
    return items.mapNotNull { item ->
        val obj = item as? JsonObject ?: return@mapNotNull null
        val id = stringOf(obj, "id") ?: return@mapNotNull null
        val name = stringOf(obj, "name") ?: id
        val nextRun = stringOf(obj, "next_run_at") ?: stringOf(obj, "nextRunAt")
        CronJobUi(
            id = id,
            name = name,
            status = stringOf(obj, "status") ?: "unknown",
            jobType = stringOf(obj, "job_type") ?: "cron",
            schedule = summarizeSchedule(obj["schedule"]),
            nextRunAt = nextRun,
            lastStatus = stringOf(obj, "last_status"),
            lastError = stringOf(obj, "last_error"),
        )
    }
}

suspend fun SecureApiClient.triggerCronJob(id: String) {
    val encoded = encodePathSegment(id)
    val opened = executeJson("POST", "/api/v1/cron/$encoded/trigger")
    cronEnsureOk(opened)
}

private fun ensureOk(response: OpenedResponse) {
    val status = response.status.toInt()
    if (status !in 200..299) {
        throw ApiException(status, "HTTP $status: ${SecureApiClient.bodyText(response).take(240)}", response.kind)
    }
}

private fun cronEnsureOk(response: OpenedResponse) {
    val status = response.status.toInt()
    if (status == 401 || status == 403) {
        throw CronAccessException(
            "Scheduled jobs are not available to this paired mobile token (HTTP $status). Use the desktop app or a local connection.",
        )
    }
    ensureOk(response)
}

private fun stringOf(obj: JsonObject, name: String): String? {
    val value = obj[name] as? JsonPrimitive ?: return null
    if (value.isString) return value.content.takeIf { it.isNotEmpty() }
    return value.toString().takeIf { it != "null" }
}

private fun summarizeApprovalPayload(value: JsonElement?): String {
    val payload = value as? JsonObject ?: return value?.toString()?.take(240) ?: "-"
    val parts =
        buildList {
            stringOf(payload, "agent")?.let { add("agent=$it") }
            stringOf(payload, "kind")?.let { add("kind=$it") }
            stringOf(payload, "workspace")?.let { add("workspace=$it") }
            stringOf(payload, "subject")?.let { add("subject=$it") }
            val paths = payload["paths"] as? JsonArray
            if (paths != null && paths.isNotEmpty()) {
                add("paths=" + paths.joinToString(",") { it.toString().trim('"') })
            }
        }
    return parts.joinToString(" · ").ifEmpty { payload.toString().take(240) }
}

private fun summarizeSchedule(value: JsonElement?): String {
    if (value is JsonPrimitive && value.isString) return value.content
    if (value !is JsonObject) return "-"
    val parts =
        listOfNotNull(
            stringOf(value, "kind"),
            stringOf(value, "expr"),
            stringOf(value, "tz")?.let { "tz=$it" },
            stringOf(value, "interval_ms")?.let { "interval_ms=$it" },
            stringOf(value, "run_at")?.let { "run_at=$it" },
        )
    return parts.joinToString(" ").ifEmpty { value.toString().take(80) }
}
