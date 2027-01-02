package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.OkHttpTransport
import com.myrmagent.mobile.data.CredentialCipher
import com.myrmagent.mobile.data.EncryptedCredentialStore
import com.myrmagent.mobile.data.HostKind
import com.myrmagent.mobile.data.HostRoster
import com.myrmagent.mobile.data.InMemoryCredentialStore
import com.myrmagent.mobile.data.KeyValueStore
import com.myrmagent.mobile.support.InteropServer
import com.myrmagent.mobile.support.makePairToken
import com.myrmagent.mobile.support.pairingLink
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.myrm_mobile_core.MobileClient
import uniffi.myrm_mobile_core.parsePairingLink
import uniffi.myrm_mobile_core.parseToolApprovalEvent
import java.util.Base64

class HostSessionAndCredentialsTest {
    private class FakeKeyValueStore : KeyValueStore {
        val values = mutableMapOf<String, String>()

        override fun get(key: String): String? = values[key]

        override fun put(key: String, value: String) {
            values[key] = value
        }

        override fun remove(key: String) {
            values.remove(key)
        }
    }

    private class XorCipher(private val mask: Int = 0x5A) : CredentialCipher {
        private fun xor(bytes: ByteArray) = ByteArray(bytes.size) { index -> (bytes[index].toInt() xor mask).toByte() }

        override fun encrypt(plaintext: ByteArray): ByteArray = xor(plaintext)

        override fun decrypt(payload: ByteArray): ByteArray = xor(payload)
    }

    @Test
    fun encryptedCredentialStoreNeverWritesPlaintext() {
        val disk = FakeKeyValueStore()
        val store = EncryptedCredentialStore(disk, XorCipher())
        val secret = "pair-token-secret-for-test"
        store.save("myrm-mobile-core:cloud:pair_token", secret)
        assertEquals(1, disk.values.size)
        val raw = disk.values.values.single()
        assertFalse(raw.contains(secret))
        assertEquals(secret, store.load("myrm-mobile-core:cloud:pair_token"))
        store.delete("myrm-mobile-core:cloud:pair_token")
        assertNull(store.load("myrm-mobile-core:cloud:pair_token"))
        assertNull(store.load("missing"))
        disk.values[EncryptedCredentialStore.storageKey("bad")] = "!!not-base64!!"
        assertNull(store.load("bad"))
    }

    @Test
    fun hostRosterPersistsDefaultsCustomSlotsAndOnlyHostSuppliedProjects() {
        val disk = FakeKeyValueStore()
        val roster = HostRoster(disk)
        assertEquals(listOf("cloud", "server"), roster.all().map { it.id })
        assertEquals(HostKind.CLOUD, roster.find("cloud")!!.kind)
        assertEquals(HostKind.SELF_HOSTED, roster.find("server")!!.kind)
        val added = roster.addSelfHosted("Lab Host")
        assertTrue(roster.select(added.id))
        val key = Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(32) { index -> (index + 1).toByte() })
        val info = parsePairingLink("http://192.168.1.8:8080/mobile/status/c1#e2ee=$key&pair=tok")
        val updated = roster.applyParsedLink(added.id, info)!!
        assertEquals("http://192.168.1.8:8080", updated.baseUrl)
        assertEquals("LAN", updated.channel)
        assertEquals("LAN", updated.toProfile().channel.name)
        val withProjects = roster.setProjects(added.id, listOf(com.myrmagent.mobile.data.StoredProject("proj-1", "Demo")))!!
        assertEquals("proj-1", withProjects.projects.single().id)
        assertEquals("Demo", withProjects.projects.single().name)

        val reloaded = HostRoster(disk)
        assertEquals(added.id, reloaded.activeHostId())
        assertEquals(3, reloaded.all().size)
        assertEquals("http://192.168.1.8:8080", reloaded.find(added.id)!!.baseUrl)
        assertTrue(reloaded.find(added.id)!!.paired)
    }

    @Test
    fun switchingAndRevokingHostsIsolatesCredentialsAndClearsState() {
        val server = InteropServer.start()
        val store = InMemoryCredentialStore()
        val roster = HostRoster(FakeKeyValueStore())
        var manager: HostSessionManager? = null
        try {
            val active =
                HostSessionManager(
                    roster = roster,
                    credentialStore = store,
                    transportFactory = { OkHttpTransport() },
                    clientFactory = { record, credentials -> MobileClient(record.toProfile(), credentials) },
                )
            manager = active
            active.start()
            assertEquals("cloud", active.activeHostId.value)
            val tokenCloud = makePairToken("chat-cloud")
            active.pairHost("cloud", pairingLink(server.baseUrl, server.desktopPublicKeyB64, tokenCloud))
            assertEquals(tokenCloud, store.load("myrm-mobile-core:cloud:pair_token"))
            assertEquals(server.desktopPublicKeyB64, store.load("myrm-mobile-core:cloud:desktop_public_key"))
            val cloudSession = active.activeSession.value ?: error("cloud session was not created")
            assertEquals("cloud", cloudSession.record.id)
            assertEquals(server.desktopPublicKeyB64, cloudSession.api.sessionState().serverPublicKeyB64)

            val tokenServer = makePairToken("chat-server")
            active.pairHost("server", pairingLink(server.baseUrl, server.desktopPublicKeyB64, tokenServer))
            assertEquals(tokenCloud, store.load("myrm-mobile-core:cloud:pair_token"))
            assertEquals(tokenServer, store.load("myrm-mobile-core:server:pair_token"))
            assertEquals("cloud", active.activeHostId.value)

            val batch = sampleApprovalBatch()
            cloudSession.addApproval(batch)
            assertEquals(1, cloudSession.approvals.value.size)
            cloudSession.chatController.stop()
            assertEquals(StreamStatus.STOPPED, cloudSession.chatState.value.status)

            active.switchHost("server")
            assertEquals("server", active.activeHostId.value)
            assertTrue(cloudSession.approvals.value.isEmpty())
            assertEquals(ChatUiState(), cloudSession.chatState.value)
            val serverSession = active.activeSession.value!!
            assertEquals("server", serverSession.record.id)
            assertTrue(serverSession.approvals.value.isEmpty())
            assertEquals(tokenServer, store.load("myrm-mobile-core:server:pair_token"))

            active.revokeHost("server")
            assertNull(store.load("myrm-mobile-core:server:pair_token"))
            assertNull(store.load("myrm-mobile-core:server:desktop_public_key"))
            assertEquals(tokenCloud, store.load("myrm-mobile-core:cloud:pair_token"))
            val afterRevoke = active.activeSession.value
            assertNotNull(afterRevoke)
            assertFalse(afterRevoke!!.api.sessionState().established)
            assertNull(afterRevoke.api.sessionState().serverPublicKeyB64)
            assertTrue(afterRevoke.approvals.value.isEmpty())
        } finally {
            manager?.close()
            server.close()
        }
    }

    private fun sampleApprovalBatch() =
        parseToolApprovalEvent(
            """
            data: {"type":"tool_approval_request","data":{
            "actionRequests":[{"action":"bash","args":{"command":"ls"},"description":"run"}],
            "reviewConfigs":[{"allowedDecisions":["approve","reject"]}],
            "extensions":{"timeout":{"seconds":60,"expiresAt":1800000060,"behavior":"deny"},"approval":{"requestId":"req-1","sessionKey":"s","batchSize":1},"displayMode":"approval"}
            }}

            """.trimIndent().replace("\n", " "),
        )!!
}
