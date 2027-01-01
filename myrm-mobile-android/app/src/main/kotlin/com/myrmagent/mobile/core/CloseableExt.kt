package com.myrmagent.mobile.core

/** Closes a UniFFI native handle without letting a close failure mask the primary result. */
inline fun <T : AutoCloseable?, R> T.useNative(block: (T) -> R): R {
    try {
        return block(this)
    } finally {
        try {
            this?.close()
        } catch (_: Throwable) {
            // Native handles are best-effort cleanup; the original outcome wins.
        }
    }
}
