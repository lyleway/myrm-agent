package com.myrmagent.mobile.approval

import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject

/** Initial edit-field texts mirroring the shared approval-card contract (`myrm-mobile-core` stringifyEntryValue). */
@OptIn(kotlinx.serialization.ExperimentalSerializationApi::class)
object ApprovalArgTexts {
    private val prettyJson = Json { prettyPrint = true; prettyPrintIndent = "  " }
    private val renderJson = Json { prettyPrint = true }

    fun initialTexts(argsJson: String): Map<String, String> {
        val root = runCatching { Json.parseToJsonElement(argsJson).jsonObject }.getOrNull() ?: return emptyMap()
        return root.mapValues { (_, value) -> stringifyEntryValue(value) }
    }

    fun stringifyEntryValue(value: JsonElement): String =
        when (value) {
            JsonNull -> ""
            is JsonPrimitive -> if (value.isString) value.content else value.toString()
            else -> prettyJson.encodeToString(JsonElement.serializer(), value)
        }

    /** Encodes a map of edited field texts as the `edits_json` object expected by the core. */
    fun editsJson(texts: Map<String, String>): String =
        JsonObject(texts.mapValues { (_, text) -> JsonPrimitive(text) }).toString()

    fun changedTexts(initial: Map<String, String>, current: Map<String, String>): Map<String, String> =
        current.filter { (key, text) -> initial[key] != null && initial[key] != text }

    fun renderPretty(value: JsonElement): String = renderJson.encodeToString(JsonElement.serializer(), value)
}
