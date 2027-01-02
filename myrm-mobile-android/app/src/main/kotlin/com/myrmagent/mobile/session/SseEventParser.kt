package com.myrmagent.mobile.session

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import uniffi.myrm_mobile_core.ToolApprovalBatchDto
import uniffi.myrm_mobile_core.parseToolApprovalEvent

sealed interface ParsedSseEvent {
    data class Summary(val type: String, val text: String) : ParsedSseEvent

    data class Approval(val batch: ToolApprovalBatchDto, val messageId: String?) : ParsedSseEvent

    data object Ignore : ParsedSseEvent
}

/** Parses one decrypted SSE event block from the core into a UI summary or a complete approval batch. */
object SseEventParser {
    fun parse(block: String): ParsedSseEvent {
        val payload = dataPayload(block) ?: return ParsedSseEvent.Ignore
        val element = runCatching { Json.parseToJsonElement(payload) }.getOrNull()
        val root = element as? JsonObject
        val type = root?.let { stringField(it, "type") } ?: "message"
        if (type == "tool_approval_request") {
            val batch = runCatching { parseToolApprovalEvent(block) }.getOrNull()
            if (batch != null) {
                val messageId =
                    root?.let { stringField(it, "messageId") ?: stringField(it, "message_id") }
                        ?.takeIf { it.isNotBlank() }
                return ParsedSseEvent.Approval(batch, messageId)
            }
        }
        val summary = summarize(root, payload)
        return ParsedSseEvent.Summary(type, summary.take(MAX_EVENT_PREVIEW))
    }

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

    private fun stringField(obj: JsonObject, name: String): String? =
        (obj[name] as? JsonPrimitive)?.takeIf { it.isString }?.content

    private const val MAX_EVENT_PREVIEW = 500
}
