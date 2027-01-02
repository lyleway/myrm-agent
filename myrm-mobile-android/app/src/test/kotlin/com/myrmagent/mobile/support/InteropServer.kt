package com.myrmagent.mobile.support

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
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

/** Spawns the Android loopback Python server using the real E2EE middleware on loopback. */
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
            .readTimeout(15, TimeUnit.SECONDS)
            .build()

    fun url(path: String): String = "$baseUrl$path"

    fun forgetSessions() {
        control("/__test/forget_sessions")
    }

    fun arm426() {
        control("/__test/arm_426")
    }

    fun mintToken(purpose: String = "mobile_hub_list", chatId: String? = null, ttlSeconds: Int = 3600): String {
        val body =
            buildJsonObject {
                put("purpose", purpose)
                if (chatId != null) put("chat_id", chatId)
                put("ttl_seconds", ttlSeconds)
            }.toString()
        val result = controlJson("/__test/mint_token", body)
        return result["token"]?.jsonPrimitive?.content ?: error("mint_token returned no token")
    }

    fun setChatState(
        chatId: String,
        running: Boolean = false,
        awaitingApproval: Boolean = false,
        attach: String = "stream",
        remove: Boolean = false,
        steerReject: Boolean = false,
    ) {
        val body =
            buildJsonObject {
                put("chat_id", chatId)
                put("running", running)
                put("awaiting_approval", awaitingApproval)
                put("attach", attach)
                put("remove", remove)
                put("steer_reject", steerReject)
            }.toString()
        control("/__test/set_chat_state", body)
    }

    fun setApprovals(approvalsJson: String, desktopOnly: Int = 0) {
        val body =
            buildJsonObject {
                put("approvals", Json.parseToJsonElement(approvalsJson))
                put("desktop_only", desktopOnly)
            }.toString()
        control("/__test/set_approvals", body)
    }

    fun setCronStatus(status: Int?) {
        val body =
            buildJsonObject {
                if (status == null) {
                    put("status", JsonNull)
                } else {
                    put("status", status)
                }
            }.toString()
        control("/__test/set_cron_status", body)
    }

    fun setAgentStream(mode: String) {
        val body = buildJsonObject { put("mode", mode) }.toString()
        control("/__test/set_agent_stream", body)
    }

    fun setCancel(mode: String) {
        val body = buildJsonObject { put("mode", mode) }.toString()
        control("/__test/set_cancel", body)
    }

    fun setChatFixture(
        chatId: String,
        actionMode: String? = null,
        agentId: String? = null,
        title: String? = null,
        messages: String? = null,
    ) {
        val body =
            buildJsonObject {
                put("chat_id", chatId)
                actionMode?.let { put("action_mode", it) }
                agentId?.let { put("agent_id", it) }
                title?.let { put("title", it) }
                messages?.let { put("messages", Json.parseToJsonElement(it)) }
            }.toString()
        control("/__test/set_chat_fixture", body)
    }

    fun setTakeover(mode: String = "404", payload: String? = null) {
        val body =
            buildJsonObject {
                put("mode", mode)
                payload?.let { put("payload", Json.parseToJsonElement(it)) }
            }.toString()
        control("/__test/set_takeover", body)
    }

    fun setRelayLanding(mode: String) {
        val body = buildJsonObject { put("mode", mode) }.toString()
        control("/__test/set_relay_landing", body)
    }

    fun streamStats(): JsonObject = controlGet("/__test/stream_stats")

    fun recorded(): JsonObject = controlGet("/__test/recorded")

    fun control(path: String, body: String? = null) {
        controlJson(path, body)
    }

    private fun controlJson(path: String, body: String?): JsonObject {
        val payload = body ?: "{}"
        val request =
            Request.Builder()
                .url(url(path))
                .post(payload.toRequestBody("application/json".toMediaType()))
                .build()
        return executeControl(path, request)
    }

    private fun controlGet(path: String): JsonObject {
        val request = Request.Builder().url(url(path)).get().build()
        return executeControl(path, request)
    }

    private fun executeControl(path: String, request: Request): JsonObject {
        controlClient.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            check(response.isSuccessful) { "control call $path failed: HTTP ${response.code}: $text" }
            return runCatching { Json.parseToJsonElement(text).jsonObject }
                .getOrDefault(JsonObject(emptyMap<String, JsonElement>()))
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
        fun start(strict: Boolean = false): InteropServer {
            val repoRoot = File(System.getProperty("myrm.mobile.repoRoot") ?: error("myrm.mobile.repoRoot is missing"))
            val script = File(repoRoot, "myrm-mobile-android/scripts/e2ee_android_interop_server.py")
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
                ) + if (strict) listOf("--strict") else emptyList()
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
