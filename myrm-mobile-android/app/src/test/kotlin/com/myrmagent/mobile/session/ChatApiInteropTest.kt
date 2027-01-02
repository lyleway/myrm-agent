package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.HandshakeCoordinator
import com.myrmagent.mobile.core.OkHttpTransport
import com.myrmagent.mobile.core.SecureApiClient
import com.myrmagent.mobile.data.HostRoster
import com.myrmagent.mobile.data.InMemoryCredentialStore
import com.myrmagent.mobile.support.InteropServer
import com.myrmagent.mobile.support.RecordingTransport
import com.myrmagent.mobile.support.createPair
import com.myrmagent.mobile.support.pairingLink
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.myrm_mobile_core.MobileClient

class ChatApiInteropTest {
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

    @Test
    fun strictServerEnforcesTokenPurposePerEndpoint() {
        val server = InteropServer.start(strict = true)
        val hubToken = server.mintToken("mobile_hub_list")
        val pair = createPair(server, token = hubToken)
        val recording = RecordingTransport()
        val coordinator = HandshakeCoordinator(pair.client, recording)
        val api = SecureApiClient(pair.client, recording, coordinator)
        try {
            runBlocking {
                val sessions = api.executeJson("GET", "/api/v1/remote-access/mobile/sessions")
                assertEquals(200, sessions.status.toInt())
                val denied = api.executeJson("GET", "/api/v1/agents/chat/chat-a/turn-state")
                assertEquals(401, denied.status.toInt())

                val controlToken = server.mintToken("mobile_hub", "chat-a")
                pair.client.storePairToken(controlToken)
                val hubDenied = api.executeJson("GET", "/api/v1/remote-access/mobile/sessions")
                assertEquals(401, hubDenied.status.toInt())
                val chatOk = api.executeJson("GET", "/api/v1/agents/chat/chat-a/turn-state")
                assertEquals(200, chatOk.status.toInt())
            }
        } finally {
            pair.client.close()
            recording.close()
            server.close()
        }
    }

    @Test
    fun externalApprovalsSteerCancelAndCronUseCanonicalPaths() {
        val server = InteropServer.start(strict = true)
        val manager = managerFor(server, InMemoryCredentialStore())
        try {
            val session = manager.activeSession.value ?: error("active session missing")
            server.setChatState("chat-a", running = true, awaitingApproval = false)
            server.setApprovals(
                """
                [{"id":"ap-1","action_type":"external_agent_permission","reason":"Run bash",
                "severity":"high","payload":{"agent":"codex","kind":"command","paths":["/tmp/work"]},
                "status":"pending","created_at":"2027-01-01T00:00:00Z","chat_id":"chat-a","expires_at":null}]
                """.trimIndent(),
                desktopOnly = 2,
            )
            val list = runBlocking { session.loadChatApprovals("chat-a") }
            assertEquals(1, list.approvals.size)
            assertEquals(2, list.desktopOnly)
            assertTrue(list.approvals[0].summary.contains("agent=codex"))
            assertTrue(list.approvals[0].summary.contains("paths=/tmp/work"))
            assertTrue(list.approvals[0].summary.contains("kind=command"))

            val resolved =
                runBlocking { session.resolveExternalApproval("chat-a", "ap-1", ExternalApprovalDecision.DENY) }
            assertTrue(resolved)
            val decisions = server.recorded()["approval_decisions"]!!.jsonArray
            assertEquals("deny", decisions[0].jsonObject["decision"]!!.jsonPrimitive.content)
            val missing =
                runBlocking { session.resolveExternalApproval("chat-a", "ap-1", ExternalApprovalDecision.APPROVE) }
            assertFalse(missing)

            val steered = runBlocking { session.steer("chat-a", "focus on tests") }
            assertTrue(steered.accepted)
            val cancelled = runBlocking { session.cancelTurn("chat-a") }
            assertTrue(cancelled)
            val recorded = server.recorded()
            assertTrue(
                recorded["steered"]!!.jsonArray.any {
                    it.jsonObject["message"]!!.jsonPrimitive.content == "focus on tests"
                },
            )
            assertTrue(
                recorded["cancelled"]!!.jsonArray.any { it.jsonPrimitive.content == "chat-a" },
            )

            val jobs = runBlocking { session.api.getCronJobs() }
            assertEquals(1, jobs.size)
            assertEquals("Daily report", jobs[0].name)
            assertTrue(jobs[0].schedule.contains("0 8 * * *"))
            assertTrue(jobs[0].schedule.contains("tz=Asia/Shanghai"))
            runBlocking { session.api.triggerCronJob("job-1") }

            val noSlash = runBlocking { session.api.executeJson("GET", "/api/v1/cron?limit=20") }
            assertEquals(
                "canonical slash path is required because the alias middleware rewrites AAD before E2EE",
                400,
                noSlash.status.toInt(),
            )

            server.setCronStatus(401)
            val denied = runBlocking { runCatching { session.api.getCronJobs() } }
            assertTrue(denied.isFailure)
            val error = denied.exceptionOrNull()
            assertTrue(error is CronAccessException)
            assertNotNull(error?.message)
            assertTrue(error?.message?.contains("401") == true)
            server.setCronStatus(null)
        } finally {
            manager.close()
            server.close()
        }
    }
}
