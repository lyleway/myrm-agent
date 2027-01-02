package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.SecureApiClient
import com.myrmagent.mobile.core.TokenScope
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject

data class TakeoverSnapshotUi(
    val screenshotBase64: String,
    val mimeType: String,
    val pageUrl: String,
    val pageTitle: String,
    val viewportWidth: Int?,
    val viewportHeight: Int?,
    val refCount: Int,
)

/**
 * Loads a chat-scoped browser takeover snapshot over the sealed CHAT token channel. A missing active browser (404)
 * is an expected state and returns null so the chat surface can degrade quietly instead of showing an error.
 */
suspend fun SecureApiClient.getTakeoverSnapshot(
    chatId: String,
    tokenScope: TokenScope = TokenScope.CHAT,
): TakeoverSnapshotUi? {
    val path = "/api/v1/remote-access/mobile/takeover/${encodePathSegment(chatId)}/snapshot"
    val opened = executeJson("GET", path, tokenScope = tokenScope, chatId = chatId)
    if (opened.status.toInt() == 404) return null
    ensureOk(opened)
    val root =
        Json.parseToJsonElement(SecureApiClient.bodyText(opened)) as? JsonObject
            ?: error("Takeover snapshot response is not a JSON object")
    val data = root["data"] as? JsonObject ?: error("Takeover snapshot response has no data object")
    return TakeoverSnapshotUi(
        screenshotBase64 = jsonStringField(data, "screenshot_base64") ?: "",
        mimeType = jsonStringField(data, "mime_type") ?: "image/jpeg",
        pageUrl = jsonStringField(data, "page_url") ?: "",
        pageTitle = jsonStringField(data, "page_title") ?: "",
        viewportWidth = jsonIntField(data, "viewport_width"),
        viewportHeight = jsonIntField(data, "viewport_height"),
        refCount = (data["refs"] as? JsonObject)?.size ?: 0,
    )
}
