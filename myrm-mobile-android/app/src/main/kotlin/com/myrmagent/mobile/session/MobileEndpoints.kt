package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.ApiException
import com.myrmagent.mobile.core.SecureApiClient
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import uniffi.myrm_mobile_core.MobileHubSessionsDto
import uniffi.myrm_mobile_core.OpenedResponse
import java.net.URLEncoder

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

suspend fun SecureApiClient.getHub(): MobileHubSessionsDto {
    val opened = executeJson("GET", "/api/v1/remote-access/mobile/sessions")
    ensureOk(opened)
    return parseMobileSessions(opened)
}

suspend fun SecureApiClient.getCronJobs(limit: Int = 20): List<CronJobUi> {
    val opened = executeJson("GET", "/api/v1/cron?limit=$limit")
    ensureOk(opened)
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
    val encoded = URLEncoder.encode(id, "UTF-8").replace("+", "%20")
    val opened = executeJson("POST", "/api/v1/cron/$encoded/trigger")
    ensureOk(opened)
}

private fun ensureOk(response: OpenedResponse) {
    val status = response.status.toInt()
    if (status !in 200..299) {
        throw ApiException(status, "HTTP $status: ${SecureApiClient.bodyText(response).take(240)}", response.kind)
    }
}

private fun stringOf(obj: JsonObject, name: String): String? {
    val value = obj[name] as? JsonPrimitive ?: return null
    if (value.isString) return value.content.takeIf { it.isNotEmpty() }
    return value.toString().takeIf { it != "null" }
}

private fun summarizeSchedule(value: JsonElement?): String {
    if (value is JsonPrimitive && value.isString) return value.content
    if (value !is JsonObject) return "-"
    val kind = stringOf(value, "kind") ?: stringOf(value, "type")
    val expr = stringOf(value, "expression") ?: stringOf(value, "cron_expression") ?: stringOf(value, "cron")
    return listOfNotNull(kind, expr).joinToString(" ").ifEmpty { value.toString().take(80) }
}
