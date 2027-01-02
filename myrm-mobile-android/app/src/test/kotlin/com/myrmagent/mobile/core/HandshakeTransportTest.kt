package com.myrmagent.mobile.core

import com.myrmagent.mobile.session.ParsedSseEvent
import com.myrmagent.mobile.session.SseEventParser
import com.myrmagent.mobile.support.InteropServer
import com.myrmagent.mobile.support.RecordingTransport
import com.myrmagent.mobile.support.createPair
import com.myrmagent.mobile.support.makePairToken
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.myrm_mobile_core.ResponseKind
import uniffi.myrm_mobile_core.parseMobileSessionsResponse
import uniffi.myrm_mobile_core.parseTurnStateResponse
import java.util.Collections

class HandshakeTransportTest {
    @Test
    fun okHttpTransportDisablesRedirectsAndTransportRetries() {
        val transport = OkHttpTransport()
        try {
            assertFalse(transport.httpClient.followRedirects)
            assertFalse(transport.httpClient.followSslRedirects)
            assertFalse(transport.httpClient.retryOnConnectionFailure)
            assertFalse(transport.sseClient.followRedirects)
            assertFalse(transport.sseClient.followSslRedirects)
            assertFalse(transport.sseClient.retryOnConnectionFailure)
            assertEquals(0L, transport.sseClient.readTimeoutMillis)
        } finally {
            transport.close()
        }
    }

    @Test
    fun concurrentHandshakeUsesSingleLeaderAndHandlesUpgrade426() {
        val server = InteropServer.start()
        try {
            val pair = createPair(server)
            val recording = RecordingTransport()
            val coordinator = HandshakeCoordinator(pair.client, recording)
            try {
                val states =
                    runBlocking {
                        (1..8)
                            .map { async(Dispatchers.IO) { coordinator.ensureSession() } }
                            .awaitAll()
                    }
                assertTrue(states.all { it.established })
                assertTrue(states.all { it.generation == states.first().generation })
                val helloCount =
                    recording.count {
                        it.method == "POST" && it.url.endsWith("/api/v1/remote-access/e2ee/handshake")
                    }
                assertEquals(1, helloCount)
            } finally {
                pair.client.close()
                recording.close()
            }

            val secondPair = createPair(server, profileId = "second", token = makePairToken("chat-2"))
            val recording2 = RecordingTransport()
            val coordinator2 = HandshakeCoordinator(secondPair.client, recording2)
            try {
                server.arm426()
                val firstAttempt = runBlocking { runCatching { coordinator2.ensureSession() } }
                assertTrue(firstAttempt.isFailure)
                val secondAttempt = runBlocking { coordinator2.ensureSession() }
                assertTrue(secondAttempt.established)
                val hellos =
                    recording2.count {
                        it.method == "POST" && it.url.endsWith("/api/v1/remote-access/e2ee/handshake")
                    }
                assertEquals(2, hellos)
            } finally {
                secondPair.client.close()
                recording2.close()
            }
        } finally {
            server.close()
        }
    }

    @Test
    fun sealedRoundtripSseRecoveryAndWriteBoundaries() {
        val server = InteropServer.start()
        try {
            val pair = createPair(server)
            val recording = RecordingTransport()
            val coordinator = HandshakeCoordinator(pair.client, recording)
            val api = SecureApiClient(pair.client, recording, coordinator)
            try {
                runBlocking {
                    val firstState = api.ensureSession()
                    assertTrue(firstState.established)
                    assertEquals(1L, firstState.generation.toLong())

                    val sessionsResponse = api.executeJson("GET", "/api/v1/remote-access/mobile/sessions")
                    assertEquals(200, sessionsResponse.status.toInt())
                    assertEquals(ResponseKind.JSON, sessionsResponse.kind)
                    val sessionsText = SecureApiClient.bodyText(sessionsResponse)
                    val rawSessions = recording.responses().last()
                    assertFalse(String(rawSessions.body, Charsets.UTF_8).contains(pair.token))
                    assertEquals(
                        "application/e2ee+json",
                        rawSessions.headers.first { it.name.equals("content-type", ignoreCase = true) }.value,
                    )
                    val sessionsDto = parseMobileSessionsResponse(sessionsText)
                    assertEquals(1, sessionsDto.activeSessions.size)
                    assertEquals("chat-live", sessionsDto.activeSessions.first().chatId)
                    val sessionsJson = Json.parseToJsonElement(sessionsText).jsonObject
                    assertEquals(pair.token, sessionsJson["data"]!!.jsonObject["echoPairToken"]!!.jsonPrimitive.content)

                    val getRequest = recording.requests().last { it.method == "GET" && it.url.endsWith("/sessions") }
                    val pairHeader = getRequest.headers.first { it.name.equals("X-E2EE-Pair-Token", ignoreCase = true) }.value
                    assertNotEquals(pair.token, pairHeader)
                    assertFalse(pairHeader.contains(pair.token))

                    val body = """{"message":"hello","count":2}"""
                    val posted = api.executeJson("POST", "/api/v1/echo", body)
                    assertEquals(200, posted.status.toInt())
                    val postText = SecureApiClient.bodyText(posted)
                    val rawEcho = recording.responses().last()
                    assertFalse(String(rawEcho.body, Charsets.UTF_8).contains("hello"))
                    val echoed = Json.parseToJsonElement(postText).jsonObject["data"]!!.jsonObject
                    assertEquals("hello", echoed["received"]!!.jsonObject["message"]!!.jsonPrimitive.content)
                    assertEquals(pair.token, echoed["pairToken"]!!.jsonPrimitive.content)
                    val postRequest = recording.requests().last { it.method == "POST" && it.url.endsWith("/api/v1/echo") }
                    val wireBody = String(postRequest.body ?: ByteArray(0), Charsets.UTF_8)
                    assertFalse(wireBody.contains("hello"))
                    assertEquals(
                        "application/e2ee+json",
                        postRequest.headers.first { it.name.equals("content-type", ignoreCase = true) }.value,
                    )

                    val unicode = api.executeJson("GET", "/api/v1/chats/%E4%BD%A0%E5%A5%BD/echo")
                    val unicodeJson = Json.parseToJsonElement(SecureApiClient.bodyText(unicode)).jsonObject
                    assertEquals("你好", unicodeJson["data"]!!.jsonObject["name"]!!.jsonPrimitive.content)

                    val turn = api.executeJson("GET", "/api/v1/agents/chat/c1/turn-state")
                    val turnDto = parseTurnStateResponse(SecureApiClient.bodyText(turn))
                    assertTrue(turnDto.running)
                    assertFalse(turnDto.awaitingApproval)

                    val rawEvents = Collections.synchronizedList(mutableListOf<String>())
                    val eventTimes = Collections.synchronizedList(mutableListOf<Long>())
                    api.streamEvents("GET", "/api/v1/agents/chat/c1/attach") { block ->
                        rawEvents.add(block)
                        eventTimes.add(System.nanoTime())
                    }
                    val streamFinishedAt = System.nanoTime()
                    assertEquals(3, rawEvents.size)
                    assertEquals(3, eventTimes.size)
                    assertTrue(rawEvents[0].contains("hello"))
                    assertTrue(rawEvents[1].contains("你好"))
                    assertEquals(": ping\n\n", rawEvents[2])
                    assertTrue(
                        "first SSE event must arrive before the delayed second event",
                        eventTimes[1] - eventTimes[0] >= 150_000_000L,
                    )
                    assertTrue(
                        "first SSE event must not be buffered until stream close",
                        streamFinishedAt - eventTimes[0] >= 150_000_000L,
                    )
                    val firstParsed = SseEventParser.parse(rawEvents[0])
                    assertTrue(firstParsed is ParsedSseEvent.Summary)
                    firstParsed as ParsedSseEvent.Summary
                    assertEquals("text", firstParsed.type)
                    assertEquals("hello", firstParsed.text)

                    val beforeReadGen = api.sessionState().generation
                    val beforeReadCount = recording.count { it.method == "GET" && it.url.endsWith("/sessions") }
                    server.forgetSessions()
                    val recovered = api.executeJson("GET", "/api/v1/remote-access/mobile/sessions")
                    assertEquals(200, recovered.status.toInt())
                    assertTrue(api.sessionState().generation > beforeReadGen)
                    val afterReadCount = recording.count { it.method == "GET" && it.url.endsWith("/sessions") }
                    assertEquals(beforeReadCount + 2, afterReadCount)

                    server.forgetSessions()
                    val beforePostGen = api.sessionState().generation
                    val beforeWriteCount = recording.count { it.method == "POST" && it.url.endsWith("/v1/echo") }
                    val writeFailure = runCatching { api.executeJson("POST", "/api/v1/echo", """{"approval":"approve"}""") }
                    assertTrue(writeFailure.isFailure)
                    assertTrue(writeFailure.exceptionOrNull() is WriteSessionUnknownException)
                    assertEquals(
                        "a write must never be automatically replayed",
                        beforeWriteCount + 1,
                        recording.count { it.method == "POST" && it.url.endsWith("/v1/echo") },
                    )
                    assertTrue(api.sessionState().generation > beforePostGen)
                    assertTrue(api.sessionState().established)
                    val explicitRetry = api.executeJson("POST", "/api/v1/echo", """{"approval":"approve"}""")
                    assertEquals(200, explicitRetry.status.toInt())

                    val conflict = api.executeJson("POST", "/api/v1/conflict", """{"approval":true}""")
                    assertEquals(409, conflict.status.toInt())
                    assertEquals(ResponseKind.JSON, conflict.kind)
                    assertEquals(1, recording.count { it.method == "POST" && it.url.endsWith("/api/v1/conflict") })

                    val redirectFailure = runCatching { api.executeJson("POST", "/api/v1/redirect-post") }
                    assertTrue(redirectFailure.isFailure)
                    assertEquals(
                        "redirect response must not be followed or retried",
                        1,
                        recording.count { it.method == "POST" && it.url.endsWith("/api/v1/redirect-post") },
                    )
                }
            } finally {
                pair.client.close()
                recording.close()
            }
        } finally {
            server.close()
        }
    }
}
