package com.myrmagent.mobile.core

import uniffi.myrm_mobile_core.HttpHeader
import uniffi.myrm_mobile_core.HttpRequestSpec
import uniffi.myrm_mobile_core.HttpResponse
import java.io.InputStream

/** Transport boundary consumed by [HandshakeCoordinator] and [SecureApiClient]. */
interface CoreTransport {
    fun execute(request: HttpRequestSpec): HttpResponse

    fun openStream(request: HttpRequestSpec, bindCancel: (() -> Unit) -> Unit = {}): HttpStream
}

/** One raw HTTP response whose body is still streaming (used for E2EE SSE responses). */
interface HttpStream : AutoCloseable {
    val status: UShort
    val headers: List<HttpHeader>
    val body: InputStream
}
