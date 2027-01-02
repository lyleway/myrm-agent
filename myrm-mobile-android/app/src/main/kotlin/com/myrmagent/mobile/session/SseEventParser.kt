package com.myrmagent.mobile.session

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import uniffi.myrm_mobile_core.ToolApprovalBatchDto
import uniffi.myrm_mobile_core.parseToolApprovalEvent

sealed interface ParsedSseEvent {
    data class Summary(val type: String, val text: String) : ParsedSseEvent

    data class Approval(val batch: ToolApprovalBatchDto, val messageId: String?) : ParsedSseEvent

    data class Snapshot(
        val content: String,
        val progress: List<ChatToolProgress>,
    ) : ParsedSseEvent

    data class ToolProgress(
        val id: String,
        val label: String,
        val status: String,
        val detail: String?,
    ) : ParsedSseEvent

    data class Error(val message: String) : ParsedSseEvent

    data object MessageEnd : ParsedSseEvent

    data object Cancelled : ParsedSseEvent

    data object Ignore : ParsedSseEvent
}

/** Parses one decrypted SSE event block from the core into typed chat updates or a complete approval batch. */
object SseEventParser {
    private val textTypes = setOf("text", "delta", "token", "message", "assistant_message")
    private val toolTypes = setOf("tool_start", "tool_end", "tool_failure", "tool_cancelled", "tasks_steps")

    fun parse(block: String): ParsedSseEvent {
        val payload = dataPayload(block) ?: return ParsedSseEvent.Ignore
        val element = runCatching { Json.parseToJsonElement(payload) }.getOrNull()
        val root = element as? JsonObject
        val type = (root?.let { stringField(it, "type") } ?: "message").lowercase()
        if (type == "tool_approval_request") {
            val batch = runCatching { parseToolApprovalEvent(block) }.getOrNull()
            if (batch != null) {
                val messageId =
                    root?.let { stringField(it, "messageId") ?: stringField(it, "message_id") }
                        ?.takeIf { it.isNotBlank() }
                return ParsedSseEvent.Approval(batch, messageId)
            }
        }
        if (root == null) return ParsedSseEvent.Summary(type, payload.take(MAX_EVENT_PREVIEW))
        return when {
            type in textTypes -> parseText(root, payload)
            type == "catchup_snapshot" -> parseSnapshot(root)
            type == "message_end" -> ParsedSseEvent.MessageEnd
            type == "cancelled" || type == "agent_cancelled" -> ParsedSseEvent.Cancelled
            type in toolTypes -> parseToolProgress(type, root) ?: ParsedSseEvent.Ignore
            type == "error" || type == "turn_error" -> ParsedSseEvent.Error(errorMessage(root, payload))
            else -> ParsedSseEvent.Summary(type, summarize(root, payload).take(MAX_EVENT_PREVIEW))
        }
    }

    private fun parseText(root: JsonObject, payload: String): ParsedSseEvent {
        val text = extractText(root)
        if (text.isNullOrEmpty()) return ParsedSseEvent.Summary("text", summarize(root, payload).take(MAX_EVENT_PREVIEW))
        return ParsedSseEvent.Summary("text", text)
    }

    private fun parseSnapshot(root: JsonObject): ParsedSseEvent {
        val data = root["data"] as? JsonObject ?: return ParsedSseEvent.Snapshot("", emptyList())
        val content = stringField(data, "content") ?: ""
        val progress =
            parseProgressSteps(data["progress_steps"] ?: data["progressSteps"])
        return ParsedSseEvent.Snapshot(content, progress)
    }

    private fun parseToolProgress(type: String, root: JsonObject): ParsedSseEvent.ToolProgress? {
        val data = root["data"] as? JsonObject
        val name =
            field(root, data, "display_name")
                ?: field(root, data, "tool_name")
                ?: field(root, data, "step_key")
        val items = when (type) {
            "tasks_steps" -> parseItems(data?.get("items") ?: root["items"])
            else -> null
        }
        val label = name ?: items?.firstOrNull()?.first ?: return null
        val id =
            field(root, data, "tool_call_id")
                ?: field(root, data, "step_key")
                ?: field(root, data, "tool_name")
                ?: label
        val status =
            when (type) {
                "tool_start" -> "running"
                "tool_end" -> "completed"
                "tool_failure" -> "failed"
                "tool_cancelled" -> "cancelled"
                else -> field(root, data, "status") ?: "running"
            }
        val detail =
            when (type) {
                "tool_failure" -> field(root, data, "error") ?: itemSummary(items)
                "tool_cancelled" -> field(root, data, "cancel_reason")
                else -> itemSummary(items)
            }
        return ParsedSseEvent.ToolProgress(id, label, status, detail)
    }

    private fun itemSummary(items: List<Pair<String, String?>>?): String? =
        items?.firstOrNull()?.let { it.second ?: it.first }

    private fun parseProgressSteps(value: JsonElement?): List<ChatToolProgress> {
        val array = value as? JsonArray ?: return emptyList()
        return array.mapNotNull { item ->
            val obj = item as? JsonObject ?: return@mapNotNull null
            val label =
                stringField(obj, "display_name")
                    ?: stringField(obj, "tool_name")
                    ?: stringField(obj, "step_key")
                    ?: parseItems(obj["items"])?.firstOrNull()?.first
                    ?: return@mapNotNull null
            val id =
                stringField(obj, "tool_call_id")
                    ?: stringField(obj, "step_key")
                    ?: label
            val parsedItems = parseItems(obj["items"])
            ChatToolProgress(
                id = id,
                label = label,
                status = stringField(obj, "status") ?: "running",
                detail = itemSummary(parsedItems),
            )
        }
    }

    private fun parseItems(value: JsonElement?): List<Pair<String, String?>>? {
        val array = value as? JsonArray ?: return null
        val parsed = mutableListOf<Pair<String, String?>>()
        for (item in array) {
            when (item) {
                is JsonPrimitive -> {
                    if (item.isString && item.content.isNotBlank()) parsed.add(item.content to null)
                }
                is JsonObject -> {
                    val text =
                        stringField(item, "text")
                            ?: stringField(item, "label")
                            ?: stringField(item, "content")
                    if (!text.isNullOrBlank()) {
                        val detail = stringField(item, "detail") ?: stringField(item, "status")
                        parsed.add(text to detail)
                    }
                }
                else -> Unit
            }
        }
        return parsed.takeIf { it.isNotEmpty() }
    }

    private fun extractText(root: JsonObject): String? =
        when (val data = root["data"]) {
            is JsonPrimitive -> if (data.isString) data.content else null
            is JsonObject ->
                stringField(data, "text")
                    ?: stringField(data, "content")
                    ?: stringField(data, "message")
                    ?: stringField(data, "delta")
            else -> stringField(root, "text") ?: stringField(root, "content")
        }

    private fun errorMessage(root: JsonObject, payload: String): String =
        stringField(root, "error")
            ?: when (val data = root["data"]) {
                is JsonPrimitive -> if (data.isString) data.content else null
                is JsonObject -> stringField(data, "message") ?: stringField(data, "text")
                else -> null
            }
            ?: stringField(root, "message")
            ?: payload.take(MAX_EVENT_PREVIEW)

    private fun field(root: JsonObject, data: JsonObject?, name: String): String? =
        stringField(root, name) ?: data?.let { stringField(it, name) }

    private fun dataPayload(block: String): String? {
        val dataLines = mutableListOf<String>()
        for (rawLine in block.lineSequence()) {
            val line = rawLine.removeSuffix("\r")
            if (line.startsWith("data:")) {
                val rest = line.removePrefix("data:")
                dataLines.add(rest.removePrefix(" "))
            }
        }
        if (dataLines.isEmpty()) return null
        return dataLines.joinToString("\n")
    }

    private fun summarize(root: JsonObject?, fallback: String): String {
        if (root == null) return fallback
        return when (val data = root["data"]) {
            is JsonPrimitive -> if (data.isString) data.content else data.toString()
            is JsonObject -> {
                stringField(data, "message")
                    ?: stringField(data, "text")
                    ?: stringField(data, "content")
                    ?: stringField(root, "message")
                    ?: data.toString()
            }
            null -> stringField(root, "message") ?: fallback
            else -> data.toString()
        }
    }

    private fun stringField(obj: JsonObject, name: String): String? {
        val value = obj[name] as? JsonPrimitive ?: return null
        if (value.isString) return value.content
        return value.content.takeIf { it != "null" }
    }

    private const val MAX_EVENT_PREVIEW = 500
}
