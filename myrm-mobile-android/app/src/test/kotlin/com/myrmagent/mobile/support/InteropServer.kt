package com.myrmagent.mobile.support

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.File
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.file.Files
import java.nio.file.Path
import java.util.Comparator
import java.util.concurrent.TimeUnit

/** Spawns the real Python server E2EE middleware (`myrm-mobile-core/tests/support/e2ee_interop_server.py`) on loopback. */
class InteropServer private constructor(
    port: Int,
    val desktopPublicKeyB64: String,
    private val process: Process,
    private val tempDir: Path,
) : AutoCloseable {
    val baseUrl: String = "http://127.0.0.1:$port"
    private val controlClient =
        OkHttpClient.Builder()
            .connectTimeout(5, TimeUnit.SECONDS)
            .readTimeout(10, TimeUnit.SECONDS)
            .build()

    fun url(path: String): String = "$baseUrl$path"

    fun forgetSessions() {
        control("/__test/forget_sessions")
    }

    fun arm426() {
        control("/__test/arm_426")
    }

    fun control(path: String) {
        val request =
            Request.Builder()
                .url(url(path))
                .post(ByteArray(0).toRequestBody("application/json".toMediaType()))
                .build()
        controlClient.newCall(request).execute().use { response ->
            check(response.isSuccessful) { "control call $path failed: HTTP ${response.code}" }
        }
    }

    override fun close() {
        controlClient.connectionPool.evictAll()
        controlClient.dispatcher.executorService.shutdown()
        process.destroy()
        if (!process.waitFor(5, TimeUnit.SECONDS)) {
            process.destroyForcibly()
            process.waitFor(5, TimeUnit.SECONDS)
        }
        runCatching { process.inputStream.close() }
        runCatching { process.errorStream.close() }
        runCatching { process.outputStream.close() }
        deleteRecursively(tempDir)
    }

    companion object {
        fun start(): InteropServer {
            val repoRoot = File(System.getProperty("myrm.mobile.repoRoot") ?: error("myrm.mobile.repoRoot is missing"))
            val script = File(repoRoot, "myrm-mobile-core/tests/support/e2ee_interop_server.py")
            check(script.isFile) { "missing interop server script: $script" }
            val serverRoot = File(repoRoot, "myrm-agent-server")
            val python = resolvePython(repoRoot)
            val port = ServerSocket(0).use { it.localPort }
            val tempDir = Files.createTempDirectory("myrm-mobile-android-interop-")
            val command =
                listOf(
                    python,
                    script.absolutePath,
                    "--port",
                    port.toString(),
                    "--server-root",
                    serverRoot.absolutePath,
                    "--data-dir",
                    tempDir.toAbsolutePath().toString(),
                )
            val logFile = tempDir.resolve("interop-server.log").toFile()
            val process =
                ProcessBuilder(command)
                    .redirectErrorStream(true)
                    .redirectOutput(logFile)
                    .start()
            process.outputStream.close()
            val banner =
                try {
                    waitForBanner(process, logFile)
                } catch (error: Throwable) {
                    process.destroyForcibly()
                    deleteRecursively(tempDir)
                    throw error
                }
            val key = banner.trim().removePrefix("READY ").trim()
            if (key.isEmpty()) {
                process.destroyForcibly()
                deleteRecursively(tempDir)
                error("unexpected interop server banner: $banner")
            }
            try {
                waitForPort(port)
            } catch (error: Throwable) {
                process.destroyForcibly()
                deleteRecursively(tempDir)
                throw error
            }
            return InteropServer(port, key, process, tempDir)
        }

        private fun waitForBanner(process: Process, logFile: File): String {
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
            while (System.nanoTime() < deadline) {
                val text = runCatching { logFile.readText() }.getOrDefault("")
                val banner = text.lineSequence().firstOrNull { it.startsWith("READY ") }
                if (banner != null) return banner
                if (!process.isAlive) {
                    val detail = text.takeLast(2000)
                    error("Python interop server exited before printing READY: $detail")
                }
                Thread.sleep(50)
            }
            val detail = runCatching { logFile.readText().takeLast(2000) }.getOrDefault("")
            error("Python interop server did not print READY in time: $detail")
        }

        private fun resolvePython(repoRoot: File): String {
            val env = System.getenv("MYRM_MOBILE_PYTHON")?.trim()
            if (!env.isNullOrEmpty()) return env
            val local = File(repoRoot, "myrm-agent-server/.venv/bin/python")
            if (local.isFile) return local.absolutePath
            error("MYRM_MOBILE_PYTHON is not set and myrm-agent-server/.venv/bin/python is missing")
        }

        private fun waitForPort(port: Int) {
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
            while (System.nanoTime() < deadline) {
                try {
                    Socket().use { socket ->
                        socket.connect(InetSocketAddress("127.0.0.1", port), 250)
                        return
                    }
                } catch (_: Exception) {
                    Thread.sleep(50)
                }
            }
            error("Python interop server did not listen on port $port")
        }

        private fun deleteRecursively(root: Path) {
            if (!Files.exists(root)) return
            Files.walk(root).use { stream ->
                stream.sorted(Comparator.reverseOrder()).forEach { path -> Files.deleteIfExists(path) }
            }
        }
    }
}
