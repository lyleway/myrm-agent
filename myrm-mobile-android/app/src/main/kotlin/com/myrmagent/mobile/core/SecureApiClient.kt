package com.myrmagent.mobile.core

import uniffi.myrm_mobile_core.HttpHeader
import uniffi.myrm_mobile_core.HttpResponse
import uniffi.myrm_mobile_core.MobileClient
import uniffi.myrm_mobile_core.OpenedResponse
import uniffi.myrm_mobile_core.PreparedRequest
import uniffi.myrm_mobile_core.ResponseKind
import uniffi.myrm_mobile_core.SessionStateDto
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.IOException

class ApiException(val status: Int, message: String, val kind: ResponseKind? = null) : Exception(message)

class WriteSessionUnknownException(message: String) : Exception(message)

/**
 * Host-side authenticated request/stream runner.
 *
 * Safe reads that receive the exact plaintext `409 e2ee_session_unknown` renew the session once and replay through
 * `prepareRetry`; writes never replay automatically even after re-handshaking.
 */
class SecureApiClient(
    private val client: MobileClient,
    private val transport: CoreTransport,
    private val coordinator: HandshakeCoordinator,
) {
    suspend fun ensureSession(): SessionStateDto = coordinator.ensureSession()

    fun sessionState(): SessionStateDto = client.sessionState()

    fun parseMobileSessions(response: OpenedResponse): uniffi.myrm_mobile_core.MobileHubSessionsDto =
        uniffi.myrm_mobile_core.parseMobileSessionsResponse(bodyText(response))

    suspend fun executeJson(
        method: String,
        path: String,
        bodyJson: String? = null,
        extraHeaders: List<HttpHeader> = emptyList(),
    ): OpenedResponse =
        withContext(Dispatchers.IO) { executeJsonBlocking(method, path, bodyJson, extraHeaders) }

    private suspend fun executeJsonBlocking(
        method: String,
        path: String,
        bodyJson: String?,
        extraHeaders: List<HttpHeader>,
    ): OpenedResponse {
        coordinator.ensureSession()
        val prepared = client.prepareRequest(method, path, bodyJson?.encodeToByteArray(), headersFor(bodyJson, extraHeaders))
        val generation = client.sessionState().generation
        try {
            val opened = transport.execute(prepared.request()).let { client.openResponse(prepared, it) }
            if (opened.kind != ResponseKind.SESSION_UNKNOWN) {
                return opened
            }
            if (!prepared.isSafeRead()) {
                coordinator.renewSession(generation)
                throw WriteSessionUnknownException(
                    "The secure session expired on a write. Reconnected without replaying; verify server state before retrying explicitly.",
                )
            }
            coordinator.renewSession(generation)
            val retry = client.prepareRetry(prepared)
            try {
                val response = transport.execute(retry.request())
                return client.openResponse(retry, response)
            } finally {
                retry.close()
            }
        } finally {
            prepared.close()
        }
    }

    suspend fun streamEvents(
        method: String,
        path: String,
        bodyJson: String? = null,
        extraHeaders: List<HttpHeader> = emptyList(),
        onEvent: (String) -> Unit,
    ) = withContext(Dispatchers.IO) {
        streamEventsBlocking(method, path, bodyJson, extraHeaders, onEvent)
    }

    private suspend fun streamEventsBlocking(
        method: String,
        path: String,
        bodyJson: String?,
        extraHeaders: List<HttpHeader>,
        onEvent: (String) -> Unit,
    ) {
        coordinator.ensureSession()
        var prepared: PreparedRequest =
            client.prepareRequest(method, path, bodyJson?.encodeToByteArray(), headersFor(bodyJson, extraHeaders))
        var generation = client.sessionState().generation
        var recovered = false
        try {
            while (true) {
                val stream = transport.openStream(prepared.request())
                val contentType = stream.headers.firstOrNull { it.name.equals("content-type", ignoreCase = true) }?.value
                val isEventStream =
                    stream.status == HTTP_OK && contentType != null && contentType.substringBefore(';').trim().equals("text/event-stream", ignoreCase = true)
                if (!isEventStream) {
                    val bytes = stream.body.use { it.readBytes() }
                    val status = stream.status
                    val headers = stream.headers
                    stream.close()
                    val opened = client.openResponse(prepared, HttpResponse(status, headers, bytes))
                    if (opened.kind == ResponseKind.SESSION_UNKNOWN) {
                        if (prepared.isSafeRead() && !recovered) {
                            coordinator.renewSession(generation)
                            val retry = client.prepareRetry(prepared)
                            prepared.close()
                            prepared = retry
                            recovered = true
                            generation = client.sessionState().generation
                            continue
                        }
                        if (!prepared.isSafeRead()) {
                            coordinator.renewSession(generation)
                            throw WriteSessionUnknownException(
                                "The secure session expired on a write stream. Reconnected without replaying; verify server state.",
                            )
                        }
                    }
                    throw ApiException(
                        opened.status.toInt(),
                        "Expected event stream, got ${opened.kind} (${opened.status}): ${bodyText(opened).take(240)}",
                        opened.kind,
                    )
                }
                val decoder = client.openEventStream(prepared, stream.status, stream.headers)
                try {
                    stream.use { active ->
                        val input = active.body
                        val buffer = ByteArray(STREAM_BUFFER_BYTES)
                        while (true) {
                            val read = input.read(buffer)
                            if (read < 0) break
                            if (read == 0) continue
                            val events = decoder.pushChunk(buffer.copyOf(read))
                            for (event in events) {
                                onEvent(String(event.plaintext, Charsets.UTF_8))
                            }
                        }
                    }
                    decoder.finish()
                } finally {
                    decoder.close()
                }
                return
            }
        } finally {
            prepared.close()
        }
    }

    private fun headersFor(bodyJson: String?, extraHeaders: List<HttpHeader>): List<HttpHeader> {
        if (bodyJson == null) return extraHeaders
        return extraHeaders + HttpHeader("Content-Type", "application/json")
    }

    companion object {
        private const val HTTP_OK: UShort = 200u
        private const val STREAM_BUFFER_BYTES = 8192

        fun bodyText(response: OpenedResponse): String = String(response.body, Charsets.UTF_8)
    }
}
