package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.ApiException
import com.myrmagent.mobile.core.SecureApiClient
import com.myrmagent.mobile.core.TokenActivator
import com.myrmagent.mobile.core.TokenScope
import com.myrmagent.mobile.data.HostTokenVault
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import uniffi.myrm_mobile_core.MobileClient
import uniffi.myrm_mobile_core.OpenedResponse
import uniffi.myrm_mobile_core.PairTokenClaimsDto
import uniffi.myrm_mobile_core.parsePairTokenClaims

class HostTokenUnavailableException(message: String) : Exception(message)

/** Owns the hub/chat token slots for one host and keeps the core's single pair-token slot on the requested role. */
class HostTokenController(
    private val client: MobileClient,
    private val vault: HostTokenVault,
    private val executeActive: suspend (method: String, path: String, bodyJson: String?) -> OpenedResponse,
) : TokenActivator {
    private fun activateHubTokenLocked(): Boolean {
        vault.seedFromCoreStore()
        val token = vault.savedHubToken() ?: return false
        if (!vault.isUnexpired(token)) return false
        client.storePairToken(token)
        return true
    }

    suspend fun ensureHubTokenLocked() {
        if (activateHubTokenLocked()) return
        val saved = vault.savedHubToken()
            ?: throw HostTokenUnavailableException("No hub-list token is stored for this host")
        client.storePairToken(saved)
        val refreshed = refreshActiveTokenLocked()
        if (refreshed?.purpose != "mobile_hub_list") {
            throw HostTokenUnavailableException("Hub-list token refresh did not return a hub-list token")
        }
        if (!activateHubTokenLocked()) {
            throw HostTokenUnavailableException("Refreshed hub-list token is not usable")
        }
    }

    suspend fun ensureChatTokenLocked(chatId: String) {
        vault.seedFromCoreStore()
        if (isUsableChatToken(client.pairTokenClaims(), chatId)) return
        val saved = vault.savedChatToken(chatId)
        val savedClaims = saved?.let { parsePairTokenClaims(it) }
        if (saved != null && isUsableChatToken(savedClaims, chatId) && vault.isUnexpired(saved)) {
            client.storePairToken(saved)
            return
        }
        ensureHubTokenLocked()
        val body =
            JsonObject(
                mapOf(
                    "purpose" to JsonPrimitive("mobile_hub"),
                    "chat_id" to JsonPrimitive(chatId),
                ),
            ).toString()
        val response = executeActive("POST", "/api/v1/remote-access/pairing-token", body)
        if (response.status.toInt() !in 200..299) {
            throw ApiException(
                response.status.toInt(),
                "Pairing token upgrade failed: ${SecureApiClient.bodyText(response).take(200)}",
                response.kind,
            )
        }
        val token = extractDataToken(SecureApiClient.bodyText(response))
            ?: throw HostTokenUnavailableException("Pairing token upgrade returned no token")
        val claims = parsePairTokenClaims(token)
        if (claims?.purpose != "mobile_hub" || claims.chatId != chatId) {
            throw HostTokenUnavailableException("Pairing token upgrade returned an unexpected token")
        }
        client.storePairToken(token)
        vault.rememberChatToken(token, chatId)
    }

    suspend fun refreshActiveTokenLocked(): PairTokenClaimsDto? {
        client.pairTokenClaims() ?: throw HostTokenUnavailableException("No active pairing token to refresh")
        val response = executeActive("POST", "/api/v1/remote-access/pairing-token/refresh", "{}")
        if (response.status.toInt() !in 200..299) {
            throw ApiException(
                response.status.toInt(),
                "Pairing token refresh failed: ${SecureApiClient.bodyText(response).take(200)}",
                response.kind,
            )
        }
        val token = extractDataToken(SecureApiClient.bodyText(response))
            ?: throw HostTokenUnavailableException("Pairing token refresh returned no token")
        client.storePairToken(token)
        vault.rememberRefreshedToken(token)
        return parsePairTokenClaims(token)
    }

    override suspend fun activate(scope: TokenScope, chatId: String?) {
        when (scope) {
            TokenScope.ACTIVE -> Unit
            TokenScope.HUB -> ensureHubTokenLocked()
            TokenScope.CHAT -> {
                val id = chatId?.takeIf { it.isNotBlank() }
                    ?: throw HostTokenUnavailableException("Chat token scope requires a chat id")
                ensureChatTokenLocked(id)
            }
        }
    }

    private fun isUsableChatToken(claims: PairTokenClaimsDto?, chatId: String): Boolean {
        if (claims == null || claims.purpose != "mobile_hub" || claims.chatId != chatId) return false
        val exp = claims.exp ?: return true
        return System.currentTimeMillis() / 1000 < exp
    }

    private fun extractDataToken(text: String): String? =
        runCatching {
            Json.parseToJsonElement(text).jsonObject["data"]?.jsonObject?.get("token")?.jsonPrimitive?.content
        }.getOrNull()?.takeIf { it.isNotBlank() }
}
