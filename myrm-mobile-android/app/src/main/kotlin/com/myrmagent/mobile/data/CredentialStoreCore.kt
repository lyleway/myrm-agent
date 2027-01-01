package com.myrmagent.mobile.data

import android.content.Context
import uniffi.myrm_mobile_core.CredentialStore
import java.nio.charset.StandardCharsets
import java.util.Base64
import java.util.concurrent.ConcurrentHashMap

/** Minimal key-value surface so encrypted credential storage can be unit-tested off-device. */
interface KeyValueStore {
    fun get(key: String): String?

    fun put(key: String, value: String)

    fun remove(key: String)
}

/** Encrypts credential values before they reach disk; the Android implementation uses AndroidKeyStore AES-GCM. */
interface CredentialCipher {
    fun encrypt(plaintext: ByteArray): ByteArray

    fun decrypt(payload: ByteArray): ByteArray
}

class EncryptedCredentialStore(
    private val keyValueStore: KeyValueStore,
    private val cipher: CredentialCipher,
) : CredentialStore {
    override fun load(key: String): String? {
        val encoded = keyValueStore.get(storageKey(key)) ?: return null
        return try {
            val payload = Base64.getDecoder().decode(encoded)
            String(cipher.decrypt(payload), StandardCharsets.UTF_8)
        } catch (_: Throwable) {
            null
        }
    }

    override fun save(key: String, value: String) {
        val encrypted = cipher.encrypt(value.toByteArray(StandardCharsets.UTF_8))
        keyValueStore.put(storageKey(key), Base64.getEncoder().encodeToString(encrypted))
    }

    override fun delete(key: String) {
        keyValueStore.remove(storageKey(key))
    }

    companion object {
        private const val PREFIX = "enc:"

        fun storageKey(key: String): String = PREFIX + key
    }
}

class SharedPreferencesKeyValueStore(
    context: Context,
    preferencesName: String = "myrm_mobile_core_credentials",
) : KeyValueStore {
    private val preferences = context.getSharedPreferences(preferencesName, Context.MODE_PRIVATE)

    override fun get(key: String): String? = preferences.getString(key, null)

    override fun put(key: String, value: String) {
        preferences.edit().putString(key, value).apply()
    }

    override fun remove(key: String) {
        preferences.edit().remove(key).apply()
    }
}

/** In-memory host store used by JVM unit tests (and by previews); no plaintext leaves the process. */
class InMemoryCredentialStore : CredentialStore {
    private val values = ConcurrentHashMap<String, String>()

    override fun load(key: String): String? = values[key]

    override fun save(key: String, value: String) {
        values[key] = value
    }

    override fun delete(key: String) {
        values.remove(key)
    }

    fun snapshot(): Map<String, String> = values.toMap()
}
