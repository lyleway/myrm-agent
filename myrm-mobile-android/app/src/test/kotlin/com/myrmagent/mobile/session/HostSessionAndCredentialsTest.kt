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
        assertEquals(listOf("server"), roster.all().map { it.id })
        assertEquals(HostKind.SELF_HOSTED, roster.find("server")!!.kind)
        assertFalse(roster.all().any { it.baseUrl.contains("cloud.example") })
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
        assertEquals(2, reloaded.all().size)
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
            assertEquals("server", active.activeHostId.value)
            val tokenServer = makePairToken("chat-server")
            active.pairHost("server", pairingLink(server.baseUrl, server.desktopPublicKeyB64, tokenServer))
            assertEquals(tokenServer, store.load("myrm-mobile-core:server:pair_token"))
            assertEquals(server.desktopPublicKeyB64, store.load("myrm-mobile-core:server:desktop_public_key"))
            val serverSession = active.activeSession.value ?: error("server session was not created")
            assertEquals("server", serverSession.record.id)
            assertEquals(server.desktopPublicKeyB64, serverSession.api.sessionState().serverPublicKeyB64)

            val extra = active.addHost("Lab Host")
            val tokenExtra = makePairToken("chat-extra")
            active.pairHost(extra.id, pairingLink(server.baseUrl, server.desktopPublicKeyB64, tokenExtra))
            assertEquals(tokenServer, store.load("myrm-mobile-core:server:pair_token"))
            assertEquals(tokenExtra, store.load("myrm-mobile-core:${extra.id}:pair_token"))
            assertEquals("server", active.activeHostId.value)

            val batch = sampleApprovalBatch()
            serverSession.addApproval(batch)
            assertEquals(1, serverSession.approvals.value.size)
            serverSession.chatController.stop()
            assertEquals(StreamStatus.STOPPED, serverSession.chatState.value.status)

            active.switchHost(extra.id)
            assertEquals(extra.id, active.activeHostId.value)
            assertTrue(serverSession.approvals.value.isEmpty())
            assertEquals(ChatUiState(), serverSession.chatState.value)
            val extraSession = active.activeSession.value!!
            assertEquals(extra.id, extraSession.record.id)
            assertTrue(extraSession.approvals.value.isEmpty())
            assertEquals(tokenExtra, store.load("myrm-mobile-core:${extra.id}:pair_token"))

            active.revokeHost(extra.id)
            assertNull(store.load("myrm-mobile-core:${extra.id}:pair_token"))
            assertNull(store.load("myrm-mobile-core:${extra.id}:desktop_public_key"))
            assertEquals(tokenServer, store.load("myrm-mobile-core:server:pair_token"))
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

    @Test
    fun addAndPairHostIsAtomicOnFailureAndPreservesExistingHostOnSuccess() {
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
            val tokenOne = makePairToken("chat-one")
            active.pairHost("server", pairingLink(server.baseUrl, server.desktopPublicKeyB64, tokenOne))
            val originalSession = active.activeSession.value!!
            val hostsBefore = active.hosts.value.size

            var failed = false
            try {
                active.addAndPairHost("https://broken.example/mobile#invalid")
            } catch (_: Throwable) {
                failed = true
            }
            assertTrue(failed)
            assertEquals(hostsBefore, active.hosts.value.size)
            assertEquals("server", active.activeHostId.value)
            assertTrue(active.activeSession.value === originalSession)
            assertEquals(tokenOne, store.load("myrm-mobile-core:server:pair_token"))

            val tokenTwo = makePairToken("chat-two")
            active.addAndPairHost(pairingLink(server.baseUrl, server.desktopPublicKeyB64, tokenTwo))
            val newId = active.activeHostId.value!!
            assertEquals(hostsBefore + 1, active.hosts.value.size)
            assertTrue(newId != "server")
            assertEquals(tokenOne, store.load("myrm-mobile-core:server:pair_token"))
            assertEquals(tokenTwo, store.load("myrm-mobile-core:$newId:pair_token"))
            assertTrue(active.hosts.value.first { it.id == newId }.paired)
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
