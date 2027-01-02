package com.myrmagent.mobile.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.InternalCoroutinesApi
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.job
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import uniffi.myrm_mobile_core.HttpHeader
import uniffi.myrm_mobile_core.HttpResponse
import uniffi.myrm_mobile_core.MobileClient
import uniffi.myrm_mobile_core.OpenedResponse
import uniffi.myrm_mobile_core.PreparedRequest
import uniffi.myrm_mobile_core.ResponseKind
import uniffi.myrm_mobile_core.RetryFailureKind
import uniffi.myrm_mobile_core.SessionStateDto
import uniffi.myrm_mobile_core.retryDecision
import java.io.IOException
import java.io.InterruptedIOException
import java.net.SocketTimeoutException

class ApiException(val status: Int, message: String, val kind: ResponseKind? = null) : Exception(message)

class WriteSessionUnknownException(message: String) : Exception(message)

/**
 * Host-side authenticated request/stream runner.
 *
 * Safe reads retry once on timeout/disconnect/5xx according to the core `retryDecision`, and recover once from an
 * exact plaintext `409 e2ee_session_unknown` through `prepareRetry`. Writes never replay automatically. Token-scoped
 * requests atomically activate the hub or chat control token while preparing the sealed request.
 */
class SecureApiClient(
    private val client: MobileClient,
    private val transport: CoreTransport,
    private val coordinator: HandshakeCoordinator,
) {
    var tokenActivator: TokenActivator? = null
    private val tokenMutex = Mutex()

    suspend fun <T> withTokenLock(block: suspend () -> T): T = tokenMutex.withLock { block() }

    suspend fun ensureSession(): SessionStateDto = coordinator.ensureSession()

    fun sessionState(): SessionStateDto = client.sessionState()

    fun parseMobileSessions(response: OpenedResponse): uniffi.myrm_mobile_core.MobileHubSessionsDto =
        uniffi.myrm_mobile_core.parseMobileSessionsResponse(bodyText(response))

    suspend fun executeJson(
        method: String,
        path: String,
        bodyJson: String? = null,
        extraHeaders: List<HttpHeader> = emptyList(),
        tokenScope: TokenScope = TokenScope.ACTIVE,
        chatId: String? = null,
    ): OpenedResponse =
        withContext(Dispatchers.IO) {
            executeJsonWithPolicy(method, path, bodyJson, extraHeaders, tokenScope, chatId)
        }

    private suspend fun executeJsonWithPolicy(
        method: String,
        path: String,
        bodyJson: String?,
        extraHeaders: List<HttpHeader>,
        tokenScope: TokenScope,
        chatId: String?,
    ): OpenedResponse {
        val normalized = method.uppercase()
        var transientUsed = 0
        var recoveryUsed = false
        var prepared: PreparedRequest? = null
        try {
            while (true) {
                val current: PreparedRequest
                val generation: ULong
                if (prepared != null) {
                    current = prepared
                    prepared = null
                    generation = coordinator.ensureSession().generation
                } else {
                    val handle = prepareWithToken(normalized, path, bodyJson, extraHeaders, tokenScope, chatId)
                    current = handle.request
                    generation = handle.generation
                }
                val raw =
                    try {
                        transport.execute(current.request())
                    } catch (error: Throwable) {
                        if (error is CancellationException || error is ResponseTooLargeException) {
                            current.close()
                            throw error
                        }
                        val decision = classifyFailure(error)?.let { retryDecision(normalized, it) }
                        if (decision != null && decision.allowed && transientUsed < decision.maxAttempts.toInt()) {
                            transientUsed += 1
                            current.close()
                            continue
                        }
                        current.close()
                        throw error
                    }
                val opened =
                    try {
                        client.openResponse(current, raw)
                    } catch (error: Throwable) {
                        current.close()
                        throw error
                    }
                if (opened.kind == ResponseKind.SESSION_UNKNOWN) {
                    val decision = retryDecision(normalized, RetryFailureKind.SESSION_UNKNOWN)
                    if (current.isSafeRead()) {
                        val recoveryAttempt = current.isSessionRecoveryAttempt()
                        if (decision.allowed && decision.requiresRehandshake && !recoveryUsed && !recoveryAttempt) {
                            recoveryUsed = true
                            val retry =
                                try {
                                    coordinator.renewSession(generation)
                                    prepareRetryWithToken(current, tokenScope, chatId)
                                } catch (error: Throwable) {
                                    current.close()
                                    throw error
                                }
                            current.close()
                            prepared = retry
                            continue
                        }
                        current.close()
                        throw ApiException(opened.status.toInt(), decision.reason, opened.kind)
                    }
                    current.close()
                    coordinator.renewSession(generation)
                    throw WriteSessionUnknownException(
                        "The secure session expired on a write. Reconnected without replaying; verify server state before retrying explicitly.",
                    )
                }
                if (opened.status.toInt() >= 500) {
                    val decision = retryDecision(normalized, RetryFailureKind.SERVER_ERROR)
                    if (decision.allowed && transientUsed < decision.maxAttempts.toInt()) {
                        transientUsed += 1
                        current.close()
                        continue
                    }
                }
                current.close()
                return opened
            }
        } finally {
            prepared?.close()
        }
    }

    suspend fun streamEvents(
        method: String,
        path: String,
        bodyJson: String? = null,
        extraHeaders: List<HttpHeader> = emptyList(),
        tokenScope: TokenScope = TokenScope.ACTIVE,
        chatId: String? = null,
        onOpened: () -> Unit = {},
        onEvent: (String) -> Unit,
    ) = withContext(Dispatchers.IO) {
        streamEventsWithPolicy(method, path, bodyJson, extraHeaders, tokenScope, chatId, onOpened, onEvent)
    }

    @OptIn(InternalCoroutinesApi::class)
    private suspend fun streamEventsWithPolicy(
        method: String,
        path: String,
        bodyJson: String?,
        extraHeaders: List<HttpHeader>,
        tokenScope: TokenScope,
        chatId: String?,
        onOpened: () -> Unit,
        onEvent: (String) -> Unit,
    ) {
        val normalized = method.uppercase()
        var transientUsed = 0
        var recoveryUsed = false
        var prepared: PreparedRequest? = null
        try {
            while (true) {
                val current: PreparedRequest
                val generation: ULong
                if (prepared != null) {
                    current = prepared
                    prepared = null
                    generation = coordinator.ensureSession().generation
                } else {
                    val handle = prepareWithToken(normalized, path, bodyJson, extraHeaders, tokenScope, chatId)
                    current = handle.request
                    generation = handle.generation
                }
                val stream =
                    try {
                        transport.openStream(current.request())
                    } catch (error: Throwable) {
                        if (error is CancellationException) {
                            current.close()
                            throw error
                        }
                        val decision = classifyFailure(error)?.let { retryDecision(normalized, it) }
                        if (decision != null && decision.allowed && transientUsed < decision.maxAttempts.toInt()) {
                            transientUsed += 1
                            current.close()
                            continue
                        }
                        current.close()
                        throw error
                    }
                val streamJob = currentCoroutineContext().job
                val closeOnCancel =
                    streamJob.invokeOnCompletion(onCancelling = true, invokeImmediately = true) { cause ->
                        if (cause != null) runCatching { stream.close() }
                    }
                try {
                    currentCoroutineContext().ensureActive()
                    val status = stream.status
                    val headers = stream.headers
                    val contentType = headers.firstOrNull { it.name.equals("content-type", ignoreCase = true) }?.value
                    val isEventStream =
                        status == HTTP_OK &&
                            contentType != null &&
                            contentType.substringBefore(';').trim().equals("text/event-stream", ignoreCase = true)
                    if (!isEventStream) {
                        val limit =
                            if (status.toInt() in 200..299) {
                                ResponseLimits.MAX_BODY_BYTES
                            } else {
                                ResponseLimits.MAX_ERROR_BODY_BYTES
                            }
                        val bytes =
                            try {
                                readBounded(stream.body, limit)
                            } catch (error: Throwable) {
                                current.close()
                                throw error
                            }
                        val opened =
                            try {
                                client.openResponse(current, HttpResponse(status, headers, bytes))
                            } catch (error: Throwable) {
                                current.close()
                                throw error
                            }
                        if (opened.kind == ResponseKind.SESSION_UNKNOWN) {
                            val decision = retryDecision(normalized, RetryFailureKind.SESSION_UNKNOWN)
                            if (current.isSafeRead()) {
                                val recoveryAttempt = current.isSessionRecoveryAttempt()
                                if (decision.allowed && decision.requiresRehandshake && !recoveryUsed && !recoveryAttempt) {
                                    recoveryUsed = true
                                    val retry =
                                        try {
                                            coordinator.renewSession(generation)
                                            prepareRetryWithToken(current, tokenScope, chatId)
                                        } catch (error: Throwable) {
                                            current.close()
                                            throw error
                                        }
                                    current.close()
                                    prepared = retry
                                    continue
                                }
                                current.close()
                                throw ApiException(opened.status.toInt(), decision.reason, opened.kind)
                            }
                            current.close()
                            coordinator.renewSession(generation)
                            throw WriteSessionUnknownException(
                                "The secure session expired on a write stream. Reconnected without replaying; verify server state.",
                            )
                        }
                        if (opened.status.toInt() >= 500) {
                            val decision = retryDecision(normalized, RetryFailureKind.SERVER_ERROR)
                            if (decision.allowed && transientUsed < decision.maxAttempts.toInt()) {
                                transientUsed += 1
                                current.close()
                                continue
                            }
                        }
                        current.close()
                        throw ApiException(
                            opened.status.toInt(),
                            "Expected event stream, got ${opened.kind} (${opened.status}): ${bodyText(opened).take(240)}",
                            opened.kind,
                        )
                    }
                    val decoder =
                        try {
                            client.openEventStream(current, status, headers)
                        } catch (error: Throwable) {
                            current.close()
                            throw error
                        }
                    try {
                        currentCoroutineContext().ensureActive()
                        onOpened()
                        val input = stream.body
                        val buffer = ByteArray(STREAM_BUFFER_BYTES)
                        while (true) {
                            currentCoroutineContext().ensureActive()
                            val read =
                                try {
                                    input.read(buffer)
                                } catch (error: Throwable) {
                                    currentCoroutineContext().ensureActive()
                                    throw error
                                }
                            if (read < 0) break
                            if (read == 0) continue
                            currentCoroutineContext().ensureActive()
                            val events = decoder.pushChunk(buffer.copyOf(read))
                            for (event in events) {
                                currentCoroutineContext().ensureActive()
                                onEvent(String(event.plaintext, Charsets.UTF_8))
                            }
                        }
                        currentCoroutineContext().ensureActive()
                        decoder.finish()
                    } finally {
                        decoder.close()
                        current.close()
                    }
                    return
                } finally {
                    closeOnCancel.dispose()
                    runCatching { stream.close() }
                }
            }
        } finally {
            prepared?.close()
        }
    }

    private data class PreparedHandle(val request: PreparedRequest, val generation: ULong)

    private suspend fun prepareWithToken(
        method: String,
        path: String,
        bodyJson: String?,
        extraHeaders: List<HttpHeader>,
        tokenScope: TokenScope,
        chatId: String?,
    ): PreparedHandle {
        val headers = headersFor(bodyJson, extraHeaders)
        if (tokenScope == TokenScope.ACTIVE) {
            val state = coordinator.ensureSession()
            val request = client.prepareRequest(method, path, bodyJson?.encodeToByteArray(), headers)
            return PreparedHandle(request, state.generation)
        }
        return tokenMutex.withLock {
            tokenActivator?.activate(tokenScope, chatId)
            val state = coordinator.ensureSession()
            val request = client.prepareRequest(method, path, bodyJson?.encodeToByteArray(), headers)
            PreparedHandle(request, state.generation)
        }
    }

    private suspend fun prepareRetryWithToken(
        prepared: PreparedRequest,
        tokenScope: TokenScope,
        chatId: String?,
    ): PreparedRequest {
        if (tokenScope == TokenScope.ACTIVE) return client.prepareRetry(prepared)
        return tokenMutex.withLock {
            tokenActivator?.activate(tokenScope, chatId)
            client.prepareRetry(prepared)
        }
    }

    private fun classifyFailure(error: Throwable): RetryFailureKind? =
        when (error) {
            is SocketTimeoutException -> RetryFailureKind.TIMEOUT
            is InterruptedIOException -> RetryFailureKind.TIMEOUT
            is IOException -> RetryFailureKind.DISCONNECTED
            else -> null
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
