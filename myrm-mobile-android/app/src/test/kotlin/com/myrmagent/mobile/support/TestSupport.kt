package com.myrmagent.mobile.support

import com.myrmagent.mobile.core.CoreTransport
import com.myrmagent.mobile.core.HttpStream
import com.myrmagent.mobile.core.OkHttpTransport
import com.myrmagent.mobile.data.InMemoryCredentialStore
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import uniffi.myrm_mobile_core.HttpRequestSpec
import uniffi.myrm_mobile_core.HttpResponse
import uniffi.myrm_mobile_core.MobileClient
import uniffi.myrm_mobile_core.MobileChannel
import uniffi.myrm_mobile_core.CredentialStore
import java.util.Base64
import java.util.Collections

data class TestPair(
    val client: MobileClient,
    val token: String,
    val store: CredentialStore,
    val tokenSource: InMemoryCredentialStore? = null,
)

fun makeToken(
    purpose: String,
    chatId: String? = null,
    exp: Long = 1800000000L,
    jti: String = "j-1",
): String {
    val body =
        buildJsonObject {
            if (chatId == null) {
                put("chat_id", JsonNull)
            } else {
                put("chat_id", chatId)
            }
            put("purpose", purpose)
            put("exp", exp)
            put("iat", 1799996400L)
            put("jti", jti)
        }.toString()
    val encoded = Base64.getUrlEncoder().withoutPadding().encodeToString(body.toByteArray(Charsets.UTF_8))
    return "$encoded.signature"
}

fun makePairToken(chatId: String = "chat-live"): String = makeToken("mobile_hub", chatId)

fun pairingLink(baseUrl: String, desktopKey: String, token: String): String =
    "$baseUrl/mobile#e2ee=$desktopKey&pair=$token"

fun createPair(
    server: InteropServer,
    profileId: String = "test",
    store: InMemoryCredentialStore = InMemoryCredentialStore(),
    token: String = makePairToken(),
): TestPair {
    val profile =
        uniffi.myrm_mobile_core.HostProfile(
            profileId = profileId,
            baseUrl = server.baseUrl,
            channel = MobileChannel.LAN,
            relayDeviceId = null,
            registeredProjects = emptyList(),
        )
    val client = MobileClient(profile, store)
    val link = pairingLink(server.baseUrl, server.desktopPublicKeyB64, token)
    try {
        client.adoptPairingLink(link)
    } catch (error: Throwable) {
        client.close()
        throw error
    }
    return TestPair(client, token, store, store)
}

class RecordingTransport(val delegate: CoreTransport = OkHttpTransport()) : CoreTransport {
    private val recorded = Collections.synchronizedList(mutableListOf<HttpRequestSpec>())
    private val recordedResponses = Collections.synchronizedList(mutableListOf<HttpResponse>())

    override fun execute(request: HttpRequestSpec): HttpResponse {
        recorded.add(request)
        val response = delegate.execute(request)
        recordedResponses.add(response)
        return response
    }

    override fun openStream(request: HttpRequestSpec, bindCancel: (() -> Unit) -> Unit): HttpStream {
        recorded.add(request)
        return delegate.openStream(request, bindCancel)
    }

    fun requests(): List<HttpRequestSpec> = synchronized(recorded) { recorded.toList() }

    fun responses(): List<HttpResponse> = synchronized(recordedResponses) { recordedResponses.toList() }

    fun count(predicate: (HttpRequestSpec) -> Boolean): Int = requests().count(predicate)

    fun reset() {
        synchronized(recorded) { recorded.clear() }
        synchronized(recordedResponses) { recordedResponses.clear() }
    }

    fun close() {
        (delegate as? AutoCloseable)?.let { runCatching { it.close() } }
    }
}
