package com.myrmagent.mobile.data

import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import uniffi.myrm_mobile_core.CredentialStore
import uniffi.myrm_mobile_core.PairTokenClaimsDto
import uniffi.myrm_mobile_core.parsePairTokenClaims

/**
 * Persists the hub-list token and per-chat control tokens separately inside the host namespace. The hub token is
 * never overwritten by a chat control token, so returning to Hub after opening a chat keeps the list reachable.
 */
class HostTokenVault(
    private val store: CredentialStore,
    private val hostId: String,
    private val nowSeconds: () -> Long = { System.currentTimeMillis() / 1000 },
) {
    private val json = Json { ignoreUnknownKeys = true }

    fun seedFromCoreStore() {
        val token = store.load(corePairKey())?.takeIf { it.isNotBlank() } ?: return
        remember(token)
    }

    fun savedHubToken(): String? = store.load(hubKey())?.takeIf { it.isNotBlank() }

    fun savedChatToken(chatId: String): String? = chatTokenMap()[chatId]?.takeIf { it.isNotBlank() }

    fun rememberHubToken(token: String) {
        remember(token)
    }

    fun rememberChatToken(token: String, chatId: String) {
        if (token.isBlank() || chatId.isBlank()) return
        val map = chatTokenMap().toMutableMap()
        map[chatId] = token
        saveChatTokenMap(map)
    }

    fun rememberRefreshedToken(token: String) {
        remember(token)
    }

    fun removeAll() {
        store.delete(hubKey())
        store.delete(chatTokensKey())
    }

    fun isUnexpired(token: String?): Boolean {
        if (token.isNullOrBlank()) return false
        val claims = parsePairTokenClaims(token) ?: return false
        val exp = claims.exp ?: return true
        return nowSeconds() < exp
    }

    fun claims(token: String?): PairTokenClaimsDto? = token?.let { parsePairTokenClaims(it) }

    private fun remember(token: String) {
        if (token.isBlank()) return
        val claims = parsePairTokenClaims(token) ?: return
        when (claims.purpose) {
            "mobile_hub_list" -> store.save(hubKey(), token)
            "mobile_hub" -> {
                val chatId = claims.chatId?.takeIf { it.isNotBlank() } ?: return
                val map = chatTokenMap().toMutableMap()
                map[chatId] = token
                saveChatTokenMap(map)
            }
        }
    }

    private fun chatTokenMap(): Map<String, String> {
        val raw = store.load(chatTokensKey())?.takeIf { it.isNotBlank() } ?: return emptyMap()
        return runCatching { json.decodeFromString<Map<String, String>>(raw) }.getOrDefault(emptyMap())
    }

    private fun saveChatTokenMap(map: Map<String, String>) {
        store.save(chatTokensKey(), json.encodeToString(map))
    }

    private fun hubKey(): String = hubTokenKey(hostId)

    private fun chatTokensKey(): String = chatTokensKey(hostId)

    private fun corePairKey(): String = "myrm-mobile-core:$hostId:pair_token"

    companion object {
        fun hubTokenKey(hostId: String): String = "myrm-mobile-ui:$hostId:hub_list_token"

        fun chatTokensKey(hostId: String): String = "myrm-mobile-ui:$hostId:chat_tokens"
    }
}
