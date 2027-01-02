package com.myrmagent.mobile.core

import com.myrmagent.mobile.support.InteropServer
import com.myrmagent.mobile.support.RecordingTransport
import com.myrmagent.mobile.support.createPair
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.myrm_mobile_core.HttpRequestSpec
import uniffi.myrm_mobile_core.HttpResponse
import java.io.ByteArrayInputStream
import java.net.SocketTimeoutException
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

class RetryAndBoundsTest {
    private enum class FailureMode { TIMEOUT, HTTP_500 }

    private class FailOnceTransport(private val delegate: CoreTransport) : CoreTransport, AutoCloseable {
        private val armed = Collections.synchronizedMap(mutableMapOf<String, FailureMode>())

        override fun close() {
            (delegate as? AutoCloseable)?.let { runCatching { it.close() } }
        }

        fun arm(method: String, suffix: String, mode: FailureMode) {
            armed["${method.uppercase()} $suffix"] = mode
        }

        private fun take(request: HttpRequestSpec): FailureMode? {
            val method = request.method.uppercase()
            synchronized(armed) {
                val entry = armed.entries.firstOrNull { (key, _) ->
                    val (armedMethod, suffix) = key.split(" ", limit = 2)
                    armedMethod == method && request.url.endsWith(suffix)
                } ?: return null
                armed.remove(entry.key)
                return entry.value
            }
        }

        override fun execute(request: HttpRequestSpec): HttpResponse {
            when (take(request)) {
                FailureMode.TIMEOUT -> throw SocketTimeoutException("synthetic read timeout")
                FailureMode.HTTP_500 -> return HttpResponse(500u, emptyList(), ByteArray(0))
                null -> Unit
            }
            return delegate.execute(request)
        }

        override fun openStream(request: HttpRequestSpec, bindCancel: (() -> Unit) -> Unit): HttpStream {
            if (take(request) == FailureMode.TIMEOUT) throw SocketTimeoutException("synthetic stream timeout")
            return delegate.openStream(request, bindCancel)
        }
    }

    private class BarrierTransport(private val delegate: CoreTransport) : CoreTransport, AutoCloseable {
        private val armed = AtomicInteger(0)
        private val seen = AtomicInteger(0)
        @Volatile
        private var latch = CountDownLatch(1)

        fun arm(expected: Int) {
            seen.set(0)
            latch = CountDownLatch(expected)
            armed.set(expected)
        }

        override fun execute(request: HttpRequestSpec): HttpResponse {
            val expected = armed.get()
            if (expected > 0 && request.method == "GET" && request.url.endsWith("/mobile/sessions")) {
                val index = seen.incrementAndGet()
                if (index <= expected) {
                    val current = latch
                    current.countDown()
                    current.await(5, TimeUnit.SECONDS)
                }
            }
            return delegate.execute(request)
        }

        override fun openStream(request: HttpRequestSpec, bindCancel: (() -> Unit) -> Unit): HttpStream =
            delegate.openStream(request, bindCancel)

        override fun close() {
            (delegate as? AutoCloseable)?.let { runCatching { it.close() } }
        }
    }

    @Test
    fun safeReadRetriesTimeoutAnd5xxOnceWhileWritesNeverReplay() {
        val server = InteropServer.start()
        val pair = createPair(server)
        val failing = FailOnceTransport(OkHttpTransport())
        val recording = RecordingTransport(failing)
        val coordinator = HandshakeCoordinator(pair.client, recording)
        val api = SecureApiClient(pair.client, recording, coordinator)
        try {
            runBlocking {
                api.ensureSession()
                recording.reset()
                failing.arm("GET", "/api/v1/remote-access/mobile/sessions", FailureMode.TIMEOUT)
                val read = api.executeJson("GET", "/api/v1/remote-access/mobile/sessions")
                assertEquals(200, read.status.toInt())
                assertEquals(
                    "safe read retries once after timeout",
                    2,
                    recording.count { it.method == "GET" && it.url.endsWith("/mobile/sessions") },
                )

                recording.reset()
                failing.arm("POST", "/api/v1/echo", FailureMode.TIMEOUT)
                val writeFailure = runCatching { api.executeJson("POST", "/api/v1/echo", """{"message":"hi"}""") }
                assertTrue(writeFailure.isFailure)
                assertTrue(writeFailure.exceptionOrNull() is SocketTimeoutException)
                assertEquals(
                    "write timeout must not replay",
                    1,
                    recording.count { it.method == "POST" && it.url.endsWith("/api/v1/echo") },
                )

                recording.reset()
                failing.arm("GET", "/api/v1/remote-access/mobile/sessions", FailureMode.HTTP_500)
                val read5xx = api.executeJson("GET", "/api/v1/remote-access/mobile/sessions")
                assertEquals(200, read5xx.status.toInt())
                assertEquals(
                    "safe read retries once after 5xx",
                    2,
                    recording.count { it.method == "GET" && it.url.endsWith("/mobile/sessions") },
                )

                recording.reset()
                failing.arm("POST", "/api/v1/echo", FailureMode.HTTP_500)
                val write5xx = api.executeJson("POST", "/api/v1/echo", """{"message":"hi"}""")
                assertEquals(500, write5xx.status.toInt())
                assertEquals(
                    "write 5xx must not replay",
                    1,
                    recording.count { it.method == "POST" && it.url.endsWith("/api/v1/echo") },
                )
            }
        } finally {
            pair.client.close()
            recording.close()
            server.close()
        }
    }

    @Test
    fun concurrentSessionUnknownReadsShareOneRehandshake() {
        val server = InteropServer.start()
        val pair = createPair(server)
        val barrier = BarrierTransport(OkHttpTransport())
        val recording = RecordingTransport(barrier)
        val coordinator = HandshakeCoordinator(pair.client, recording)
        val api = SecureApiClient(pair.client, recording, coordinator)
        try {
            runBlocking {
                val initial = api.executeJson("GET", "/api/v1/remote-access/mobile/sessions")
                assertEquals(200, initial.status.toInt())
                recording.reset()
                barrier.arm(4)
                server.forgetSessions()
                val statuses =
                    (1..4)
                        .map {
                            async(Dispatchers.IO) {
                                api.executeJson("GET", "/api/v1/remote-access/mobile/sessions").status.toInt()
                            }
                        }
                        .awaitAll()
                assertTrue(statuses.all { it == 200 })
                assertEquals(
                    "concurrent 409 reads must share one re-handshake",
                    1,
                    recording.count {
                        it.method == "POST" && it.url.endsWith("/api/v1/remote-access/e2ee/handshake")
                    },
                )
                assertEquals(
                    "each read replays exactly once",
                    8,
                    recording.count { it.method == "GET" && it.url.endsWith("/mobile/sessions") },
                )
            }
        } finally {
            pair.client.close()
            recording.close()
            server.close()
        }
    }

    @Test
    fun boundedReadRejectsOversizedBodies() {
        val payload = ByteArray(8) { it.toByte() }
        assertArrayEquals(payload, readBounded(ByteArrayInputStream(payload), 8))
        val oversized = runCatching { readBounded(ByteArrayInputStream(ByteArray(9)), 8) }
        assertTrue(oversized.isFailure)
        assertTrue(oversized.exceptionOrNull() is ResponseTooLargeException)
    }
}
