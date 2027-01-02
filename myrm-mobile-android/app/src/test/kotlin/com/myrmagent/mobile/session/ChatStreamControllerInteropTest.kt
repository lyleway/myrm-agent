package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.OkHttpTransport
import com.myrmagent.mobile.data.HostRoster
import com.myrmagent.mobile.data.InMemoryCredentialStore
import com.myrmagent.mobile.support.InteropServer
import com.myrmagent.mobile.support.pairingLink
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.myrm_mobile_core.MobileClient
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference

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
                    session.chatState.value.lines.any { it.text.contains("hello") }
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
                session.chatState.value.lines.any { it.text.contains("hello") }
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

    @Test
    fun longBlockingStreamCancellationClosesSocketAndNeverLeaksAcrossChatsOrStop() {
        val server = InteropServer.start(strict = true)
        val manager = managerFor(server, InMemoryCredentialStore())
        try {
            val session = manager.activeSession.value ?: error("active session missing")
            server.setChatState("chat-long", running = true, attach = "long")
            session.chatController.attach("chat-long")
            waitFor {
                session.chatState.value.chatId == "chat-long" &&
                    session.chatState.value.lines.any { it.text.contains("first") }
            }
            waitFor { server.streamStats()["active"]!!.jsonPrimitive.int >= 1 }

            server.setChatState("chat-b", running = false, attach = "stream")
            session.chatController.attach("chat-b")
            waitFor {
                session.chatState.value.chatId == "chat-b" &&
                    session.chatState.value.status == StreamStatus.IDLE &&
                    session.chatState.value.lines.any { it.text.contains("hello") }
            }
            waitFor(3_000) { server.streamStats()["active"]!!.jsonPrimitive.int == 0 }
            val closedAfterSwitch = server.streamStats()["closed"]!!.jsonPrimitive.int
            assertTrue(closedAfterSwitch >= 1)
            Thread.sleep(350)
            assertEquals("chat-b", session.chatState.value.chatId)
            assertTrue(session.chatState.value.lines.none { it.text.contains("late-") })

            server.setChatState("chat-long-2", running = true, attach = "long")
            session.chatController.attach("chat-long-2")
            waitFor {
                session.chatState.value.chatId == "chat-long-2" &&
                    session.chatState.value.lines.any { it.text.contains("first") }
            }
            session.chatController.stop()
            assertEquals(StreamStatus.STOPPED, session.chatState.value.status)
            waitFor(3_000) { server.streamStats()["active"]!!.jsonPrimitive.int == 0 }
            Thread.sleep(350)
            assertEquals(StreamStatus.STOPPED, session.chatState.value.status)
            assertTrue(session.chatState.value.lines.none { it.text.contains("late-") })
            assertTrue(server.streamStats()["closed"]!!.jsonPrimitive.int > closedAfterSwitch)
        } finally {
            manager.close()
            server.close()
        }
    }

    @Test
    fun approvalResumeOpensEarlyHandles409AndKeepsOriginalMessageId() {
        val server = InteropServer.start(strict = true)
        val manager = managerFor(server, InMemoryCredentialStore())
        try {
            val session = manager.activeSession.value ?: error("active session missing")
            server.setAgentStream("slow")
            val openedAt = AtomicLong(0L)
            val resultAt = AtomicLong(0L)
            val firstResult = CompletableDeferred<Result<ApprovalResumeOutcome>>()
            session.chatController.resolveApproval(
                chatId = "chat-approval",
                resumeValueJson = """{"decisions":[]}""",
                messageId = "msg-77",
                onOpened = { openedAt.set(System.nanoTime()) },
                onResult = {
                    resultAt.set(System.nanoTime())
                    firstResult.complete(it)
                },
            )
            runBlocking {
                val outcome = withTimeout(5_000) { firstResult.await() }
                assertTrue(outcome.isSuccess)
                assertEquals(ApprovalResumeOutcome.ACCEPTED, outcome.getOrNull())
                assertTrue(openedAt.get() > 0L)
                assertTrue(resultAt.get() - openedAt.get() >= 200_000_000L)
            }
            val body = server.recorded()["last_agent_stream_body"]!!.jsonObject
            assertEquals("msg-77", body["message_id"]!!.jsonPrimitive.content)

            server.setAgentStream("409")
            val openedOnConflict = AtomicBoolean(false)
            val conflictResult = CompletableDeferred<Result<ApprovalResumeOutcome>>()
            session.chatController.resolveApproval(
                chatId = "chat-approval",
                resumeValueJson = """{"decisions":[]}""",
                messageId = "msg-78",
                onOpened = { openedOnConflict.set(true) },
                onResult = { conflictResult.complete(it) },
            )
            runBlocking {
                val outcome = withTimeout(5_000) { conflictResult.await() }
                assertTrue(outcome.isSuccess)
                assertEquals(ApprovalResumeOutcome.ALREADY_RESOLVED, outcome.getOrNull())
            }
            assertFalse(openedOnConflict.get())
            assertEquals("Approval already resolved", session.chatState.value.statusDetail)

            val block =
                """data: {"type":"tool_approval_request","messageId":"msg-99","data":{"actionRequests":[{"action":"bash","args":{"command":"ls"}}],"reviewConfigs":[{"allowedDecisions":["approve","reject"]}],"extensions":{"approval":{"requestId":"req-99","sessionKey":"s","batchSize":1}}}}"""
            val parsed = SseEventParser.parse(block)
            assertTrue(parsed is ParsedSseEvent.Approval)
            parsed as ParsedSseEvent.Approval
            assertEquals("msg-99", parsed.messageId)
            assertEquals("req-99", parsed.batch.requestId)
        } finally {
            manager.close()
            server.close()
        }
    }

    @Test
    fun cancellationWhileWaitingForResponseHeadersReleasesCallPromptly() {
        val server = InteropServer.start(strict = true)
        val manager = managerFor(server, InMemoryCredentialStore())
        try {
            val session = manager.activeSession.value ?: error("active session missing")
            server.setChatState("chat-slow-header", running = true, attach = "slow_headers")
            session.chatController.attach("chat-slow-header")
            waitFor { server.streamStats()["slow_header_requests"]!!.jsonPrimitive.int >= 1 }
            server.setChatState("chat-b", running = false, attach = "stream")
            val started = System.nanoTime()
            session.chatController.attach("chat-b")
            waitFor(3_000) { server.streamStats()["slow_header_disconnects"]!!.jsonPrimitive.int >= 1 }
            val elapsedMillis = (System.nanoTime() - started) / 1_000_000
            assertTrue("slow-header call must cancel before the 5s server timeout, took ${elapsedMillis}ms", elapsedMillis < 2_500)
            waitFor {
                session.chatState.value.chatId == "chat-b" &&
                    session.chatState.value.status == StreamStatus.IDLE
            }
        } finally {
            manager.close()
            server.close()
        }
    }

    @Test
    fun stopChatStopsLocallyImmediatelyAndReportsRemoteCancelFailure() {
        val server = InteropServer.start(strict = true)
        val manager = managerFor(server, InMemoryCredentialStore())
        try {
            val session = manager.activeSession.value ?: error("active session missing")
            server.setChatState("chat-stop", running = true, attach = "long")
            session.chatController.attach("chat-stop")
            waitFor {
                session.chatState.value.chatId == "chat-stop" &&
                    session.chatState.value.lines.any { it.text.contains("first") }
            }
            server.setCancel("slow")
            val started = System.nanoTime()
            val slowFailure = AtomicReference<Throwable?>(null)
            session.stopChat("chat-stop") { slowFailure.set(it) }
            val elapsedMillis = (System.nanoTime() - started) / 1_000_000
            assertEquals(StreamStatus.STOPPED, session.chatState.value.status)
            assertTrue("local stop must not await remote cancel, took ${elapsedMillis}ms", elapsedMillis < 250)
            waitFor(3_000) {
                server.recorded()["cancelled"]!!.jsonArray.any { it.jsonPrimitive.content == "chat-stop" }
            }
            waitFor(3_000) { server.streamStats()["active"]!!.jsonPrimitive.int == 0 }
            Thread.sleep(1_100)
            assertNull(slowFailure.get())

            server.setChatState("chat-fail", running = true, attach = "long")
            session.chatController.attach("chat-fail")
            waitFor {
                session.chatState.value.chatId == "chat-fail" &&
                    session.chatState.value.lines.any { it.text.contains("first") }
            }
            server.setCancel("500")
            val failure = AtomicReference<Throwable?>(null)
            session.stopChat("chat-fail") { failure.set(it) }
            assertEquals(StreamStatus.STOPPED, session.chatState.value.status)
            waitFor(3_000) { failure.get() != null }
            assertTrue(failure.get()?.message?.contains("500") == true)
            session.chatController.reportStopFailure("Stopped locally, but remote cancel failed: ${failure.get()?.message}")
            assertTrue(session.chatState.value.error?.contains("remote cancel failed") == true)
            assertEquals(StreamStatus.STOPPED, session.chatState.value.status)
        } finally {
            manager.close()
            server.close()
        }
    }

    @Test
    fun sendMessageCallbacksCoverPreOpenFailSteerRejectAcceptAndMidstreamError() {
        val server = InteropServer.start(strict = true)
        val manager = managerFor(server, InMemoryCredentialStore())
        try {
            val session = manager.activeSession.value ?: error("active session missing")
            val controller = session.chatController

            // 1. Idle send failing before stream opens -> onFailed, removes optimistic user bubble.
            server.setChatState("chat-send-fail", running = false)
            server.setAgentStream("409")
            val failAccepted = AtomicBoolean(false)
            val failFired = AtomicBoolean(false)
            controller.sendMessage("chat-send-fail", "fail msg", { failAccepted.set(true) }, { failFired.set(true) })
            waitFor { failFired.get() && session.chatState.value.status == StreamStatus.STOPPED }
            assertFalse(failAccepted.get())
            assertTrue(session.chatState.value.lines.none { it.text == "fail msg" })

            // 2. Running /steer rejected -> onFailed, does not append user line.
            server.setChatState("chat-steer-reject", running = true, steerReject = true)
            val steerRejAccepted = AtomicBoolean(false)
            val steerRejFailed = AtomicBoolean(false)
            controller.sendMessage("chat-steer-reject", "steer no", { steerRejAccepted.set(true) }, { steerRejFailed.set(true) })
            waitFor { steerRejFailed.get() }
            assertFalse(steerRejAccepted.get())
            assertTrue(session.chatState.value.lines.none { it.text == "steer no" })

            // 3a. Running /steer accepted -> onAccepted, never onFailed.
            server.setChatState("chat-steer-ok", running = true, steerReject = false)
            val steerOkAccepted = AtomicBoolean(false)
            val steerOkFailed = AtomicBoolean(false)
            controller.sendMessage("chat-steer-ok", "steer yes", { steerOkAccepted.set(true) }, { steerOkFailed.set(true) })
            waitFor { steerOkAccepted.get() }
            assertFalse(steerOkFailed.get())
            assertTrue(session.chatState.value.lines.any { it.role == ChatRole.USER && it.text == "steer yes" })

            // 3b. Idle send opened cleanly -> onAccepted, never onFailed.
            server.setChatState("chat-send-ok", running = false)
            server.setAgentStream("slow")
            val okAccepted = AtomicBoolean(false)
            val okFailed = AtomicBoolean(false)
            controller.sendMessage("chat-send-ok", "hello ok", { okAccepted.set(true) }, { okFailed.set(true) })
            waitFor { okAccepted.get() && session.chatState.value.status == StreamStatus.IDLE }
            assertFalse(okFailed.get())
            assertTrue(session.chatState.value.lines.any { it.role == ChatRole.USER && it.text == "hello ok" })

            // 4. Midstream error after stream opened -> onAccepted, NEVER onFailed, keeps user bubble.
            server.setChatState("chat-midstream", running = false)
            server.setAgentStream("midstream_error")
            val midAccepted = AtomicBoolean(false)
            val midFailed = AtomicBoolean(false)
            controller.sendMessage("chat-midstream", "midstream msg", { midAccepted.set(true) }, { midFailed.set(true) })
            waitFor { session.chatState.value.status == StreamStatus.STOPPED && session.chatState.value.error != null }
            assertTrue(midAccepted.get())
            assertFalse(midFailed.get())
            assertTrue(session.chatState.value.lines.any { it.role == ChatRole.USER && it.text == "midstream msg" })
        } finally {
            manager.close()
            server.close()
        }
    }
}
