package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.OkHttpTransport
import com.myrmagent.mobile.data.HostRoster
import com.myrmagent.mobile.data.InMemoryCredentialStore
import com.myrmagent.mobile.support.InteropServer
import com.myrmagent.mobile.support.pairingLink
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.myrm_mobile_core.MobileClient

class ChatStreamControllerInteropTest {
    private fun managerFor(server: InteropServer, store: InMemoryCredentialStore): HostSessionManager {
        val manager =
            HostSessionManager(
                roster = HostRoster(),
                credentialStore = store,
                transportFactory = { OkHttpTransport() },
                clientFactory = { record, credentials -> MobileClient(record.toProfile(), credentials) },
            )
        manager.start()
        manager.pairHost(
            "cloud",
            pairingLink(server.baseUrl, server.desktopPublicKeyB64, server.mintToken("mobile_hub_list")),
        )
        return manager
    }

    private fun waitFor(timeoutMillis: Long = 5_000, condition: () -> Boolean) {
        runBlocking {
            withTimeout(timeoutMillis) {
                while (!condition()) delay(25)
            }
        }
    }

    @Test
    fun attachStopsOnAuthFailureAndMissingTurnAndEndsWhenIdle() {
        val server = InteropServer.start(strict = true)
        val manager = managerFor(server, InMemoryCredentialStore())
        try {
            val session = manager.activeSession.value ?: error("active session missing")
            server.setChatState("chat-403", attach = "403")
            session.chatController.attach("chat-403")
            waitFor { session.chatState.value.status == StreamStatus.STOPPED }
            assertTrue(session.chatState.value.error?.contains("403") == true)

            server.setChatState("chat-401", attach = "401")
            session.chatController.attach("chat-401")
            waitFor { session.chatState.value.status == StreamStatus.STOPPED }
            assertTrue(session.chatState.value.error?.contains("401") == true)

            server.setChatState("chat-404", attach = "404")
            session.chatController.attach("chat-404")
            waitFor { session.chatState.value.status == StreamStatus.IDLE }
            assertNull(session.chatState.value.error)

            server.setChatState("chat-idle", running = false, attach = "stream")
            session.chatController.attach("chat-idle")
            waitFor {
                session.chatState.value.status == StreamStatus.IDLE &&
                    session.chatState.value.events.any { it.text.contains("hello") }
            }
            session.chatController.reset()
            assertNull(session.chatState.value.chatId)
        } finally {
            manager.close()
            server.close()
        }
    }

    @Test
    fun attachEndsAfterReconnectingWhenTurnIsNoLongerRunning() {
        val server = InteropServer.start(strict = true)
        val manager = managerFor(server, InMemoryCredentialStore())
        try {
            val session = manager.activeSession.value ?: error("active session missing")
            server.setChatState("chat-running", running = true, attach = "stream")
            session.chatController.attach("chat-running")
            waitFor {
                session.chatState.value.events.any { it.text.contains("hello") }
            }
            server.setChatState("chat-running", running = false, attach = "404")
            waitFor(6_000) { session.chatState.value.status == StreamStatus.IDLE }
            assertNull(session.chatState.value.error)
            session.chatController.stop()
            assertEquals(StreamStatus.STOPPED, session.chatState.value.status)
        } finally {
            manager.close()
            server.close()
        }
    }
}
