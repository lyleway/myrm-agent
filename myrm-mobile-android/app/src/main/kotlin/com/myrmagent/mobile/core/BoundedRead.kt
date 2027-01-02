package com.myrmagent.mobile.core

import java.io.ByteArrayOutputStream
import java.io.InputStream

class ResponseTooLargeException(val limitBytes: Int) : Exception("Response body exceeds $limitBytes bytes")

object ResponseLimits {
    const val MAX_BODY_BYTES = 32 * 1024 * 1024
    const val MAX_ERROR_BODY_BYTES = 1024 * 1024
}

/** Reads an HTTP body with a hard memory ceiling so a hostile or broken peer cannot exhaust the process heap. */
fun readBounded(input: InputStream, limitBytes: Int): ByteArray {
    val output = ByteArrayOutputStream()
    val buffer = ByteArray(8192)
    while (true) {
        val read = input.read(buffer)
        if (read < 0) break
        if (read == 0) continue
        if (output.size() + read > limitBytes) throw ResponseTooLargeException(limitBytes)
        output.write(buffer, 0, read)
    }
    return output.toByteArray()
}
