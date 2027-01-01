package com.myrmagent.mobile.core

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import uniffi.myrm_mobile_core.HandshakeTicket
import uniffi.myrm_mobile_core.MobileClient
import uniffi.myrm_mobile_core.SessionStateDto

/**
 * Coroutine single-flight handshake coordinator.
 *
 * Concurrent callers share the attempt id returned by the core. Only the leader whose [HandshakeTicket.isLeader] is
 * true sends `e2ee_hello`; followers wait on the leader's deferred result. Renewal after an exact
 * `409 e2ee_session_unknown` goes through the same single-flight path.
 */
class HandshakeCoordinator(
    private val client: MobileClient,
    private val transport: CoreTransport,
) {
    private val mutex = Mutex()
    private val inflight = mutableMapOf<ULong, CompletableDeferred<SessionStateDto>>()

    suspend fun ensureSession(): SessionStateDto =
        withContext(Dispatchers.IO) { runHandshake(forceRenew = false, staleGeneration = null) }

    suspend fun renewSession(staleGeneration: ULong): SessionStateDto =
        withContext(Dispatchers.IO) { runHandshake(forceRenew = true, staleGeneration = staleGeneration) }

    private suspend fun runHandshake(forceRenew: Boolean, staleGeneration: ULong?): SessionStateDto {
        repeat(MAX_FLIGHT_RETRIES) {
            val state = client.sessionState()
            if (sessionReady(state, forceRenew, staleGeneration)) {
                return state
            }
            val ticket = client.beginHandshake()
            val attemptId = ticket.attemptId()
            if (ticket.isLeader()) {
                val current = client.sessionState()
                if (sessionReady(current, forceRenew, staleGeneration)) {
                    ticket.close()
                    return current
                }
                return leadHandshake(ticket, attemptId)
            }
            ticket.close()
            val joined = joinInflight(attemptId, forceRenew, staleGeneration)
            if (joined != null) {
                return joined
            }
        }
        throw IllegalStateException("Secure handshake did not converge")
    }

    private suspend fun leadHandshake(ticket: HandshakeTicket, attemptId: ULong): SessionStateDto {
        val deferred = CompletableDeferred<SessionStateDto>()
        mutex.withLock { inflight[attemptId] = deferred }
        return try {
            val state = performHandshake(ticket)
            deferred.complete(state)
            state
        } catch (error: Throwable) {
            deferred.completeExceptionally(error)
            throw error
        } finally {
            mutex.withLock {
                if (inflight[attemptId] === deferred) {
                    inflight.remove(attemptId)
                }
            }
            ticket.close()
        }
    }

    private suspend fun joinInflight(
        attemptId: ULong,
        forceRenew: Boolean,
        staleGeneration: ULong?,
    ): SessionStateDto? {
        val deadline = System.nanoTime() + JOIN_WINDOW_NANOS
        while (System.nanoTime() < deadline) {
            val state = client.sessionState()
            if (sessionReady(state, forceRenew, staleGeneration)) {
                return state
            }
            val pending = mutex.withLock { inflight[attemptId] }
            if (pending != null) {
                val joined = pending.await()
                return if (forceRenew && staleGeneration != null && joined.generation == staleGeneration) {
                    client.sessionState()
                } else {
                    joined
                }
            }
            delay(JOIN_POLL_MILLIS)
        }
        return null
    }

    private fun sessionReady(state: SessionStateDto, forceRenew: Boolean, staleGeneration: ULong?): Boolean {
        if (!state.established) return false
        if (!forceRenew) return true
        return staleGeneration != null && state.generation != staleGeneration
    }

    private fun performHandshake(ticket: HandshakeTicket): SessionStateDto {
        val attempt = ticket.attempt()
        return try {
            val request = attempt.request()
            val response = transport.execute(request)
            attempt.complete(response)
        } finally {
            attempt.close()
        }
    }

    private companion object {
        const val MAX_FLIGHT_RETRIES = 4
        const val JOIN_WINDOW_NANOS = 2_000_000_000L
        const val JOIN_POLL_MILLIS = 5L
    }
}
