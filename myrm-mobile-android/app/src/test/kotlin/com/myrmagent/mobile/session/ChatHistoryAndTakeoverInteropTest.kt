package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.OkHttpTransport
import com.myrmagent.mobile.data.HostRoster
import com.myrmagent.mobile.data.InMemoryCredentialStore
import com.myrmagent.mobile.support.InteropServer
import com.myrmagent.mobile.support.pairingLink
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.myrm_mobile_core.MobileClient

class ChatHistoryAndTakeoverInteropTest {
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
            "server",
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
    fun attachLoadsHistoryPaginatesAndUsesDetailForTurnBody() {
        val server = InteropServer.start(strict = true)
        val manager = managerFor(server, InMemoryCredentialStore())
        try {
            val session = manager.activeSession.value ?: error("active session missing")
            val historyJson =
                (1..52).joinToString(prefix = "[", postfix = "]") { index ->
                    val role = if (index % 2 == 1) "user" else "assistant"
                    """{"messageId":"m-$index","role":"$role","content":"history $index"}"""
                }
            server.setChatFixture(
                chatId = "chat-history",
                actionMode = "fast",
                agentId = "agent-custom",
                messages = historyJson,
            )
            server.setChatState("chat-history", running = false, attach = "404")
            session.chatController.attach("chat-history")
            waitFor {
                session.chatState.value.lines.size == 50 &&
                    session.chatState.value.status == StreamStatus.IDLE &&
                    !session.chatState.value.loadingHistory
            }
            val initial = session.chatState.value
            assertEquals(ChatRole.USER, initial.lines.first().role)
            assertEquals("history 3", initial.lines.first().text)
            assertEquals(ChatRole.ASSISTANT, initial.lines.last().role)
            assertEquals("history 52", initial.lines.last().text)
            assertEquals("fast", initial.actionMode)
            assertEquals("agent-custom", initial.agentId)
            assertTrue(initial.hasMoreHistory)
            assertEquals("m-3", initial.nextCursor)

            session.chatController.loadOlderHistory("chat-history")
            waitFor {
                session.chatState.value.lines.size == 52 && !session.chatState.value.loadingOlder
            }
            val full = session.chatState.value
            assertEquals("history 1", full.lines.first().text)
            assertEquals("history 2", full.lines[1].text)
            assertEquals("history 3", full.lines[2].text)
            assertEquals("history 52", full.lines.last().text)
            assertFalse(full.hasMoreHistory)
            assertNull(full.nextCursor)

            session.chatController.sendMessage("chat-history", "follow up")
            waitFor {
                session.chatState.value.lines.any { it.role == ChatRole.USER && it.text == "follow up" } &&
                    session.chatState.value.status == StreamStatus.IDLE
            }
            waitFor {
                server.recorded()["last_agent_stream_body"].toString().startsWith("{")
            }
            val body = server.recorded()["last_agent_stream_body"]!!.jsonObject
            assertEquals("fast", body["action_mode"]!!.jsonPrimitive.content)
            assertEquals("agent-custom", body["agent_id"]!!.jsonPrimitive.content)
            assertEquals("follow up", body["query"]!!.jsonPrimitive.content)
            assertTrue(!body["message_id"]!!.jsonPrimitive.content.isNullOrBlank())
        } finally {
            manager.close()
            server.close()
        }
    }

    @Test
    fun catchupSnapshotMergesStreamingBubbleAndKeepsFinishedHistory() {
        val server = InteropServer.start(strict = true)
        val manager = managerFor(server, InMemoryCredentialStore())
        try {
            val session = manager.activeSession.value ?: error("active session missing")
            server.setChatFixture(
                chatId = "chat-snapshot",
                messages =
                    """
                    [
                      {"messageId":"h-1","role":"user","content":"finished question"},
                      {"messageId":"h-2","role":"assistant","content":"finished answer"}
                    ]
                    """.trimIndent(),
            )
            server.setChatState("chat-snapshot", running = false, attach = "snapshot")
            session.chatController.attach("chat-snapshot")
            waitFor {
                session.chatState.value.status == StreamStatus.IDLE &&
                    session.chatState.value.lines.size == 3
            }
            val state = session.chatState.value
            assertEquals("finished answer", state.lines[1].text)
            assertFalse(state.lines[1].streaming)
            assertEquals("Partial answer continued", state.lines[2].text)
            assertFalse(state.lines[2].streaming)
            assertFalse(state.streaming)
            assertTrue(state.toolProgress.any { it.id == "call-1" && it.label == "bash" && it.status == "completed" })

            server.setChatFixture(
                chatId = "chat-cancel",
                messages = """[{"messageId":"c-1","role":"user","content":"cancel me"}]""",
            )
            server.setChatState("chat-cancel", running = false, attach = "cancel")
            session.chatController.attach("chat-cancel")
            waitFor {
                session.chatState.value.status == StreamStatus.IDLE &&
                    session.chatState.value.lines.size == 2
            }
            val cancelled = session.chatState.value
            assertEquals("partial before cancel", cancelled.lines[1].text)
            assertFalse(cancelled.lines[1].streaming)
            assertFalse(cancelled.streaming)
        } finally {
            manager.close()
            server.close()
        }
    }

    @Test
    fun takeoverSnapshotLoadsOverChatTokenAndDegradesOn404() {
        val server = InteropServer.start(strict = true)
        val manager = managerFor(server, InMemoryCredentialStore())
        try {
            val session = manager.activeSession.value ?: error("active session missing")
            server.setTakeover("ok")
            val snapshot = runBlocking { session.loadTakeoverSnapshot("chat-snap") }
            assertNotNull(snapshot)
            snapshot!!
            assertEquals("aGVsbG8=", snapshot.screenshotBase64)
            assertEquals("image/png", snapshot.mimeType)
            assertEquals("https://example.com/takeover", snapshot.pageUrl)
            assertEquals("Takeover preview", snapshot.pageTitle)
            assertEquals(1280, snapshot.viewportWidth)
            assertEquals(720, snapshot.viewportHeight)
            assertEquals(1, snapshot.refCount)
            assertEquals("mobile_hub", session.client.pairTokenClaims()?.purpose)

            server.setTakeover("404")
            assertNull(runBlocking { session.loadTakeoverSnapshot("chat-snap") })
        } finally {
            manager.close()
            server.close()
        }
    }
}
