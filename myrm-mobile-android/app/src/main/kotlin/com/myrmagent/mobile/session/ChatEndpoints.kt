package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.SecureApiClient
import com.myrmagent.mobile.core.TokenScope
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

data class ChatDetailUi(
    val id: String,
    val title: String?,
    val actionMode: String,
    val agentId: String?,
)

data class ChatHistoryMessage(
    val messageId: String?,
    val role: String,
    val content: String,
)

data class ChatMessagesPage(
    val messages: List<ChatHistoryMessage>,
    val hasMore: Boolean,
    val nextCursor: String?,
)

/** Reads chat metadata; `actionMode` and `agent_id` feed the agent-stream turn payload. */
suspend fun SecureApiClient.getChatDetail(
    chatId: String,
    tokenScope: TokenScope = TokenScope.CHAT,
): ChatDetailUi {
    val path = "/api/v1/chats/${encodePathSegment(chatId)}"
    val opened = executeJson("GET", path, tokenScope = tokenScope, chatId = chatId)
    ensureOk(opened)
    val root = parseResponseObject(opened)
    val data = root["data"] as? JsonObject ?: error("Chat detail response has no data object")
    val chat = data["chat"] as? JsonObject ?: error("Chat detail response has no chat object")
    val actionMode =
        jsonStringField(chat, "actionMode")?.takeIf { it == "agent" || it == "fast" } ?: "agent"
    val agentId = jsonStringField(chat, "agent_id") ?: jsonStringField(chat, "agentId")
    return ChatDetailUi(
        id = jsonStringField(chat, "id") ?: chatId,
        title = jsonStringField(chat, "title"),
        actionMode = actionMode,
        agentId = agentId,
    )
}

/** Loads one ascending-order message page; pass `before = nextCursor` to prepend older history. */
suspend fun SecureApiClient.getChatMessages(
    chatId: String,
    before: String? = null,
    limit: Int = 50,
    tokenScope: TokenScope = TokenScope.CHAT,
): ChatMessagesPage {
    val boundedLimit = limit.coerceIn(1, 100)
    val query =
        buildString {
            append("?limit=").append(boundedLimit)
            if (!before.isNullOrBlank()) append("&before=").append(encodePathSegment(before))
        }
    val path = "/api/v1/chats/${encodePathSegment(chatId)}/messages$query"
    val opened = executeJson("GET", path, tokenScope = tokenScope, chatId = chatId)
    ensureOk(opened)
    val root = parseResponseObject(opened)
    val data = root["data"] as? JsonObject ?: error("Chat messages response has no data object")
    val messages =
        (data["messages"] as? JsonArray)?.mapNotNull { item ->
            val obj = item as? JsonObject ?: return@mapNotNull null
            val role = jsonStringField(obj, "role") ?: return@mapNotNull null
            val content = (obj["content"] as? JsonPrimitive)?.takeIf { it.isString }?.content ?: return@mapNotNull null
            ChatHistoryMessage(
                messageId = jsonStringField(obj, "messageId") ?: jsonStringField(obj, "id"),
                role = role,
                content = content,
            )
        } ?: emptyList()
    return ChatMessagesPage(
        messages = messages,
        hasMore = jsonBooleanField(data, "has_more") ?: jsonBooleanField(data, "hasMore") ?: false,
        nextCursor = jsonStringField(data, "next_cursor") ?: jsonStringField(data, "nextCursor"),
    )
}

private fun parseResponseObject(opened: uniffi.myrm_mobile_core.OpenedResponse): JsonObject =
    Json.parseToJsonElement(SecureApiClient.bodyText(opened)) as? JsonObject
        ?: error("Response is not a JSON object")
