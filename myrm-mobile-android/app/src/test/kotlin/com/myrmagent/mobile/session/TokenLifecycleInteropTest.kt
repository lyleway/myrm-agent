package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.OkHttpTransport
import com.myrmagent.mobile.data.HostRoster
import com.myrmagent.mobile.data.HostTokenVault
import com.myrmagent.mobile.data.InMemoryCredentialStore
import com.myrmagent.mobile.support.InteropServer
import com.myrmagent.mobile.support.makeToken
import com.myrmagent.mobile.support.pairingLink
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.myrm_mobile_core.MobileClient

class TokenLifecycleInteropTest {
    private fun managerFor(server: InteropServer, token: String, store: InMemoryCredentialStore): HostSessionManager {
        val manager =
            HostSessionManager(
                roster = HostRoster(),
                credentialStore = store,
                transportFactory = { OkHttpTransport() },
                clientFactory = { record, credentials -> MobileClient(record.toProfile(), credentials) },
            )
        manager.start()
        manager.pairHost("server", pairingLink(server.baseUrl, server.desktopPublicKeyB64, token))
        return manager
    }

    @Test
    fun vaultSeparatesHubAndChatTokensAndRefreshDoesNotOverwrite() {
        val store = InMemoryCredentialStore()
        val vault = HostTokenVault(store, "host-a", nowSeconds = { 1000L })
        val hubOne = makeToken("mobile_hub_list", exp = 2000L, jti = "hub-1")
        val chatA = makeToken("mobile_hub", "chat-a", exp = 2000L, jti = "chat-a-1")
        val chatB = makeToken("mobile_hub", "chat-b", exp = 2000L, jti = "chat-b-1")
        vault.rememberHubToken(hubOne)
        vault.rememberChatToken(chatA, "chat-a")
        vault.rememberChatToken(chatB, "chat-b")
        assertEquals(hubOne, vault.savedHubToken())
        assertEquals(chatA, vault.savedChatToken("chat-a"))
        assertEquals(chatB, vault.savedChatToken("chat-b"))

        val hubTwo = makeToken("mobile_hub_list", exp = 2000L, jti = "hub-2")
        vault.rememberRefreshedToken(hubTwo)
        assertEquals(hubTwo, vault.savedHubToken())
        assertEquals(chatA, vault.savedChatToken("chat-a"))

        val chatATwo = makeToken("mobile_hub", "chat-a", exp = 2000L, jti = "chat-a-2")
        vault.rememberRefreshedToken(chatATwo)
        assertEquals(chatATwo, vault.savedChatToken("chat-a"))
        assertEquals(hubTwo, vault.savedHubToken())
        assertEquals(chatB, vault.savedChatToken("chat-b"))

        assertTrue(vault.isUnexpired(hubTwo))
        assertFalse(vault.isUnexpired(makeToken("mobile_hub_list", exp = 500L)))
        assertFalse(vault.isUnexpired("not-a-token"))

        val otherHost = HostTokenVault(store, "host-b", nowSeconds = { 1000L })
        assertNull(otherHost.savedHubToken())
        assertNull(otherHost.savedChatToken("chat-a"))
        vault.removeAll()
        assertNull(vault.savedHubToken())
        assertNull(vault.savedChatToken("chat-a"))
        assertNull(vault.savedChatToken("chat-b"))
    }

    @Test
    fun strictServerDualTokenFlowKeepsHubReachableAndRefreshesWithoutOverwriting() {
        val server = InteropServer.start(strict = true)
        val store = InMemoryCredentialStore()
        val hubToken = server.mintToken("mobile_hub_list")
        var manager: HostSessionManager? = null
        try {
            manager = managerFor(server, hubToken, store)
            val session = manager.activeSession.value ?: error("active session missing")
            val vault = HostTokenVault(store, "server")
            assertEquals(hubToken, vault.savedHubToken())

            val hub = runBlocking { session.loadHub() }
            assertEquals("chat-live", hub.activeSessions.first().chatId)
            val options = runBlocking { manager.loadSpawnOptions() } ?: error("spawn options missing")
            assertEquals(listOf("proj-1"), options.projects.map { it.id })
            assertEquals(listOf("proj-1"), manager.roster.find("server")!!.projects.map { it.id })

            val spawned = runBlocking { manager.spawnSession("agent-1", "proj-1", "hello") }
            assertEquals("chat-spawn-1", spawned.chatId)
            assertEquals(spawned.token, vault.savedChatToken(spawned.chatId))
            assertEquals(hubToken, vault.savedHubToken())
            assertEquals("mobile_hub_list", session.client.pairTokenClaims()?.purpose)

            runBlocking { session.loadHub() }
            assertEquals("mobile_hub_list", session.client.pairTokenClaims()?.purpose)
            assertEquals(hubToken, vault.savedHubToken())

            runBlocking { session.ensureChatToken("chat-a") }
            assertEquals("mobile_hub", session.client.pairTokenClaims()?.purpose)
            assertEquals("chat-a", session.client.pairTokenClaims()?.chatId)
            val savedChatA = vault.savedChatToken("chat-a")
            assertNotNull(savedChatA)
            runBlocking { session.loadHub() }
            assertEquals(hubToken, vault.savedHubToken())

            runBlocking { session.ensureChatToken("chat-b") }
            assertEquals("chat-b", session.client.pairTokenClaims()?.chatId)
            runBlocking { session.loadHub() }
            assertEquals("mobile_hub_list", session.client.pairTokenClaims()?.purpose)
            val savedChatB = vault.savedChatToken("chat-b")

            runBlocking { session.ensureChatToken("chat-a") }
            val refreshedChat = runBlocking { session.refreshActiveToken() }
            assertEquals("mobile_hub", refreshedChat?.purpose)
            assertEquals("chat-a", refreshedChat?.chatId)
            assertEquals(hubToken, vault.savedHubToken())
            assertNotEquals(savedChatA, vault.savedChatToken("chat-a"))
            val refreshedChatA = vault.savedChatToken("chat-a")

            runBlocking { session.loadHub() }
            val refreshedHub = runBlocking { session.refreshActiveToken() }
            assertEquals("mobile_hub_list", refreshedHub?.purpose)
            assertNotEquals(hubToken, vault.savedHubToken())
            assertEquals(refreshedChatA, vault.savedChatToken("chat-a"))
            assertEquals(savedChatB, vault.savedChatToken("chat-b"))
            runBlocking { session.loadHub() }
            assertEquals("mobile_hub_list", session.client.pairTokenClaims()?.purpose)
        } finally {
            manager?.close()
            server.close()
        }
    }

    @Test
    fun expiredHubTokenIsRefreshedBeforeHubRequest() {
        val server = InteropServer.start(strict = true)
        val store = InMemoryCredentialStore()
        val expired = server.mintToken("mobile_hub_list", ttlSeconds = -10)
        var manager: HostSessionManager? = null
        try {
            manager = managerFor(server, expired, store)
            val session = manager.activeSession.value ?: error("active session missing")
            val vault = HostTokenVault(store, "server")
            assertEquals(expired, vault.savedHubToken())
            val hub = runBlocking { session.loadHub() }
            assertEquals("chat-live", hub.activeSessions.first().chatId)
            assertNotEquals(expired, vault.savedHubToken())
            assertEquals("mobile_hub_list", session.client.pairTokenClaims()?.purpose)
        } finally {
            manager?.close()
            server.close()
        }
    }
}
