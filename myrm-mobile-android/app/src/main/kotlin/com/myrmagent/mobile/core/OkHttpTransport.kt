package com.myrmagent.mobile.core

import okhttp3.Call
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import uniffi.myrm_mobile_core.HttpHeader
import uniffi.myrm_mobile_core.HttpRequestSpec
import uniffi.myrm_mobile_core.HttpResponse
import java.io.IOException
import java.io.InputStream
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * OkHttp bridge for core-built requests. Redirects and transport-level retries are disabled so a sealed write is
 * never followed or resent behind the core's back. REST and SSE use separate clients so a long-lived stream is not
 * cut by the REST read timeout, and every buffered response body is bounded.
 */
class OkHttpTransport(
    restReadTimeoutSeconds: Long = 30,
    sseReadTimeoutSeconds: Long = 0,
) : CoreTransport, AutoCloseable {
    val httpClient: OkHttpClient = buildClient(restReadTimeoutSeconds)
    val sseClient: OkHttpClient = buildClient(sseReadTimeoutSeconds)

    override fun execute(request: HttpRequestSpec): HttpResponse {
        httpClient.newCall(buildRequest(request)).execute().use { response ->
            val limit =
                if (response.isSuccessful) {
                    ResponseLimits.MAX_BODY_BYTES
                } else {
                    ResponseLimits.MAX_ERROR_BODY_BYTES
                }
            val body = response.body?.byteStream()?.use { readBounded(it, limit) } ?: ByteArray(0)
            return HttpResponse(
                status = response.code.toUShort(),
                headers = headersOf(response),
                body = body,
            )
        }
    }

    override fun openStream(request: HttpRequestSpec, bindCancel: (() -> Unit) -> Unit): HttpStream {
        val call = sseClient.newCall(buildRequest(request))
        bindCancel { call.cancel() }
        val response = call.execute()
        val body = response.body
        if (body == null) {
            val status = response.code
            response.close()
            call.cancel()
            throw IOException("HTTP $status response has no body stream")
        }
        return OkHttpStream(call, response)
    }

    override fun close() {
        closeClient(httpClient)
        closeClient(sseClient)
    }

    private fun buildClient(readTimeoutSeconds: Long): OkHttpClient =
        OkHttpClient.Builder()
            .followRedirects(false)
            .followSslRedirects(false)
            .retryOnConnectionFailure(false)
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(readTimeoutSeconds, TimeUnit.SECONDS)
            .writeTimeout(30, TimeUnit.SECONDS)
            .build()

    private fun closeClient(client: OkHttpClient) {
        client.dispatcher.cancelAll()
        client.dispatcher.executorService.shutdown()
        client.connectionPool.evictAll()
    }

    private fun buildRequest(spec: HttpRequestSpec): Request {
        require(!spec.followRedirects) { "core requests must not follow redirects" }
        val builder = Request.Builder().url(spec.url)
        for (header in spec.headers) {
            builder.header(header.name, header.value)
        }
        val payload = spec.body
        if (payload != null || spec.method.uppercase() in METHODS_REQUIRING_BODY) {
            builder.method(spec.method, (payload ?: ByteArray(0)).toRequestBody(null))
        } else {
            builder.method(spec.method, null)
        }
        return builder.build()
    }

    private fun headersOf(response: Response): List<HttpHeader> {
        val headers = response.headers
        return (0 until headers.size).map { index -> HttpHeader(headers.name(index), headers.value(index)) }
    }

    private class OkHttpStream(private val call: Call, private val response: Response) : HttpStream {
        private val closed = AtomicBoolean(false)
        override val status: UShort = response.code.toUShort()
        override val headers: List<HttpHeader> = buildList {
            val raw = response.headers
            for (index in 0 until raw.size) {
                add(HttpHeader(raw.name(index), raw.value(index)))
            }
        }
        override val body: InputStream = response.body?.byteStream() ?: ByteArray(0).inputStream()

        override fun close() {
            if (!closed.compareAndSet(false, true)) return
            try {
                call.cancel()
            } finally {
                runCatching { response.close() }
            }
        }
    }

    private companion object {
        val METHODS_REQUIRING_BODY = setOf("POST", "PUT", "PATCH")
    }
}
