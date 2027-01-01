package com.myrmagent.mobile.support

import com.myrmagent.mobile.core.CoreTransport
import com.myrmagent.mobile.core.HttpStream
import com.myrmagent.mobile.core.OkHttpTransport
import com.myrmagent.mobile.data.InMemoryCredentialStore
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

fun makePairToken(chatId: String = "chat-live"): String {
    val body =
        """{"chat_id":"$chatId","purpose":"mobile_hub","exp":1800000000,"iat":1799996400,"jti":"j-1"}"""
    val encoded = Base64.getUrlEncoder().withoutPadding().encodeToString(body.toByteArray(Charsets.UTF_8))
    return "$encoded.signature"
}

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

    override fun openStream(request: HttpRequestSpec): HttpStream {
        recorded.add(request)
        return delegate.openStream(request)
    }

    fun requests(): List<HttpRequestSpec> = synchronized(recorded) { recorded.toList() }

    fun responses(): List<HttpResponse> = synchronized(recordedResponses) { recordedResponses.toList() }

    fun count(predicate: (HttpRequestSpec) -> Boolean): Int = requests().count(predicate)

    fun close() {
        (delegate as? OkHttpTransport)?.httpClient?.dispatcher?.executorService?.shutdown()
        (delegate as? OkHttpTransport)?.httpClient?.connectionPool?.evictAll()
    }
}
