package com.myrmagent.mobile.core

import java.security.MessageDigest
import java.util.Base64

/** Desktop-compatible display fingerprint of the pinned static public key (SHA-512, first 8 bytes). */
object KeyFingerprint {
    fun ofPublicKeyB64(value: String?): String? {
        if (value.isNullOrBlank()) return null
        return try {
            val normalized = value.trim()
            val padded = normalized + "=".repeat((4 - normalized.length % 4) % 4)
            val decoded = Base64.getUrlDecoder().decode(padded)
            if (decoded.size != PUBLIC_KEY_BYTES) return null
            val digest = MessageDigest.getInstance("SHA-512").digest(decoded)
            val hex = digest.take(FINGERPRINT_BYTES).joinToString("") { byte -> "%02x".format(byte.toInt() and 0xFF) }
            hex.chunked(4).joinToString(" ")
        } catch (_: IllegalArgumentException) {
            null
        }
    }

    private const val PUBLIC_KEY_BYTES = 32
    private const val FINGERPRINT_BYTES = 8
}
