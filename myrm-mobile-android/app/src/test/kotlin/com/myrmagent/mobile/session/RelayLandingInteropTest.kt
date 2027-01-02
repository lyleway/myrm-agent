package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.CoreTransport
import com.myrmagent.mobile.core.HttpStream
import com.myrmagent.mobile.core.OkHttpTransport
import com.myrmagent.mobile.data.HostRoster
import com.myrmagent.mobile.data.InMemoryCredentialStore
import com.myrmagent.mobile.support.InteropServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.myrm_mobile_core.HttpRequestSpec
import uniffi.myrm_mobile_core.HttpResponse
import uniffi.myrm_mobile_core.MobileChannel
import uniffi.myrm_mobile_core.MobileClient
import java.util.Collections

class RelayLandingInteropTest {
    private class RewritingTransport(private val targetBaseUrl: String) : CoreTransport, AutoCloseable {
        private val delegate = OkHttpTransport()
        @Volatile
        var closed: Boolean = false
            private set

        override fun execute(request: HttpRequestSpec): HttpResponse {
            val url =
                if (request.url.startsWith(RELAY_ORIGIN)) {
                    targetBaseUrl + request.url.removePrefix(RELAY_ORIGIN)
                } else {
                    request.url
                }
            return delegate.execute(
                HttpRequestSpec(
                    method = request.method,
                    url = url,
                    headers = request.headers,
                    body = request.body,
                    followRedirects = request.followRedirects,
                ),
            )
        }

        override fun openStream(request: HttpRequestSpec, bindCancel: (() -> Unit) -> Unit): HttpStream =
            delegate.openStream(request, bindCancel)

        override fun close() {
            if (closed) return
            closed = true
            delegate.close()
        }
    }

    @Test
    fun selfHostedRelayLandingRequires302AndCookieBeforePersisting() {
        val server = InteropServer.start(strict = true)
        val store = InMemoryCredentialStore()
        val transports = Collections.synchronizedList(mutableListOf<RewritingTransport>())
        val manager =
            HostSessionManager(
                roster = HostRoster(),
                credentialStore = store,
                transportFactory = { RewritingTransport(server.baseUrl).also { transports.add(it) } },
                clientFactory = { record, credentials -> MobileClient(record.toProfile(), credentials) },
            )
        try {
            manager.start()
            val device = "abcdefghijklmnopqrstuv"
            val relayLink =
                "$RELAY_ORIGIN/d/$device/mobile/status/c1" +
                    "#e2ee=${server.desktopPublicKeyB64}&pair=${server.mintToken("mobile_hub_list")}"

            server.setRelayLanding("200")
            val beforeFailure = transports.size
            val failed = runCatching { manager.pairHost("server", relayLink) }
            assertTrue(failed.isFailure)
            val rosterAfterFailure = manager.roster.find("server")!!
            assertEquals("https://server.example", rosterAfterFailure.baseUrl)
            assertFalse(rosterAfterFailure.paired)
            assertFalse(rosterAfterFailure.channelValue() == MobileChannel.SELF_HOSTED_RELAY)
            assertTrue("no credential may be written on failed landing validation", store.snapshot().isEmpty())
            assertEquals(1, transports.size - beforeFailure)
            assertTrue("temporary landing transport must be closed", transports.last().closed)

            server.setRelayLanding("ok")
            val info = manager.pairHost("server", relayLink)
            assertEquals(MobileChannel.SELF_HOSTED_RELAY, info.channel)
            assertEquals(device, info.relayDeviceId)
            assertEquals(RELAY_ORIGIN, info.origin)
            val persisted = manager.roster.find("server")!!
            assertEquals(RELAY_ORIGIN, persisted.baseUrl)
            assertEquals(MobileChannel.SELF_HOSTED_RELAY.name, persisted.channel)
            assertEquals(device, persisted.relayDeviceId)
            assertTrue(persisted.paired)
            assertEquals(RELAY_ORIGIN, manager.activeSession.value?.record?.baseUrl)
            assertEquals(device, manager.activeSession.value?.record?.relayDeviceId)
        } finally {
            manager.close()
            server.close()
        }
        assertTrue("all transports closed with the manager", transports.all { it.closed })
    }

    private companion object {
        const val RELAY_ORIGIN = "https://relay.example"
    }
}
