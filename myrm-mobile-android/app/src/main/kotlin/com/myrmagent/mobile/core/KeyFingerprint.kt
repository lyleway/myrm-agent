package com.myrmagent.mobile.core

import java.security.MessageDigest
import java.util.Base64

/** Stable display fingerprint of a desktop static public key from a pairing link or session state. */
object KeyFingerprint {
    fun ofPublicKeyB64(value: String?): String? {
        if (value.isNullOrBlank()) return null
        return try {
            val normalized = value.trim()
            val padded = normalized + "=".repeat((4 - normalized.length % 4) % 4)
            val decoded = Base64.getUrlDecoder().decode(padded)
            val digest = MessageDigest.getInstance("SHA-256").digest(decoded)
            val grouped = digest.joinToString(" ") { byte -> "%02X".format(byte) }
            "SHA256 $grouped"
        } catch (_: IllegalArgumentException) {
            null
        }
    }
}
