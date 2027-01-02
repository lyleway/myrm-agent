package com.myrmagent.mobile.core

import kotlinx.coroutines.InternalCoroutinesApi
import kotlinx.coroutines.Job
import uniffi.myrm_mobile_core.RetryFailureKind
import java.io.IOException
import java.io.InterruptedIOException
import java.net.SocketTimeoutException
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** Binds a blocking network action to coroutine cancellation, including cancellation before bind(). */
@OptIn(InternalCoroutinesApi::class)
class StreamCancel(private val job: Job) {
    private val action = AtomicReference<(() -> Unit)?>(null)
    private val pending = AtomicBoolean(false)
    private val handle =
        job.invokeOnCompletion(onCancelling = true, invokeImmediately = true) { cause ->
            if (cause != null) {
                val current = action.get()
                if (current != null) {
                    runCatching { current() }
                } else {
                    pending.set(true)
                }
            }
        }

    fun bind(cancel: () -> Unit) {
        action.set(cancel)
        if (pending.get() || !job.isActive) runCatching { cancel() }
    }

    fun dispose() {
        handle.dispose()
    }
}

fun classifyTransportFailure(error: Throwable): RetryFailureKind? =
    when (error) {
        is SocketTimeoutException -> RetryFailureKind.TIMEOUT
        is InterruptedIOException -> RetryFailureKind.TIMEOUT
        is IOException -> RetryFailureKind.DISCONNECTED
        else -> null
    }
