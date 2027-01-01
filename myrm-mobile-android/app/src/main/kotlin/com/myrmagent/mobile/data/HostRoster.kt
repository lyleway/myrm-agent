package com.myrmagent.mobile.data

import kotlinx.serialization.Serializable
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import uniffi.myrm_mobile_core.HostProfile
import uniffi.myrm_mobile_core.MobileChannel
import uniffi.myrm_mobile_core.PairingLinkInfo
import uniffi.myrm_mobile_core.RegisteredProject

@Serializable
enum class HostKind { CLOUD, SELF_HOSTED }

@Serializable
data class StoredProject(val id: String, val name: String)

@Serializable
data class HostRecord(
    val id: String,
    val label: String,
    val kind: HostKind,
    val baseUrl: String,
    val channel: String,
    val relayDeviceId: String? = null,
    val projects: List<StoredProject> = emptyList(),
    val paired: Boolean = false,
) {
    fun channelValue(): MobileChannel =
        runCatching { MobileChannel.valueOf(channel) }.getOrDefault(MobileChannel.PUBLIC_TUNNEL)

    fun toProfile(): HostProfile =
        HostProfile(
            profileId = id,
            baseUrl = baseUrl,
            channel = channelValue(),
            relayDeviceId = relayDeviceId,
            registeredProjects = projects.map { RegisteredProject(it.id, it.name) },
        )
}

@Serializable
private data class HostRosterSnapshot(
    val hosts: List<HostRecord>,
    val activeHostId: String?,
)

/**
 * Multi-host roster (default cloud + self-hosted slots, extendable). Only host-supplied project identifiers and labels
 * are stored; the app never browses or constructs arbitrary host filesystem paths.
 */
class HostRoster(private val store: KeyValueStore? = null) {
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }
    private val hosts: MutableList<HostRecord> = mutableListOf()
    private var activeId: String? = null
    private var nextHostNumber: Int = 1

    init {
        load()
    }

    fun all(): List<HostRecord> = hosts.toList()

    fun activeHostId(): String? = activeId

    fun activeHost(): HostRecord? = hosts.firstOrNull { it.id == activeId }

    fun find(id: String): HostRecord? = hosts.firstOrNull { it.id == id }

    fun select(hostId: String): Boolean {
        if (hosts.none { it.id == hostId }) return false
        activeId = hostId
        persist()
        return true
    }

    fun addSelfHosted(label: String): HostRecord {
        val cleanLabel = label.trim().ifEmpty { "Self-hosted Host" }.take(60)
        var id: String
        do {
            id = "host-${nextHostNumber++}"
        } while (hosts.any { it.id == id })
        val record =
            HostRecord(
                id = id,
                label = cleanLabel,
                kind = HostKind.SELF_HOSTED,
                baseUrl = "https://$id.example",
                channel = MobileChannel.PUBLIC_TUNNEL.name,
            )
        hosts.add(record)
        if (activeId == null) activeId = id
        persist()
        return record
    }

    fun applyParsedLink(hostId: String, info: PairingLinkInfo): HostRecord? {
        val index = hosts.indexOfFirst { it.id == hostId }
        if (index < 0) return null
        val updated =
            hosts[index].copy(
                baseUrl = info.origin,
                channel = info.channel.name,
                relayDeviceId = info.relayDeviceId,
                paired = info.desktopPublicKeyB64 != null,
            )
        hosts[index] = updated
        persist()
        return updated
    }

    fun setProjects(hostId: String, projects: List<StoredProject>): HostRecord? {
        val index = hosts.indexOfFirst { it.id == hostId }
        if (index < 0) return null
        val updated = hosts[index].copy(projects = projects)
        hosts[index] = updated
        persist()
        return updated
    }

    fun markUnpaired(hostId: String): HostRecord? {
        val index = hosts.indexOfFirst { it.id == hostId }
        if (index < 0) return null
        val updated = hosts[index].copy(paired = false)
        hosts[index] = updated
        persist()
        return updated
    }

    fun remove(hostId: String): Boolean {
        val removed = hosts.removeAll { it.id == hostId }
        if (!removed) return false
        if (activeId == hostId) activeId = hosts.firstOrNull()?.id
        persist()
        return true
    }

    private fun load() {
        val raw = store?.get(STORAGE_KEY)
        if (raw != null) {
            try {
                val snapshot = json.decodeFromString<HostRosterSnapshot>(raw)
                if (snapshot.hosts.isNotEmpty()) {
                    hosts.addAll(snapshot.hosts)
                    activeId = snapshot.activeHostId?.takeIf { id -> hosts.any { it.id == id } } ?: hosts.first().id
                    nextHostNumber = hosts.mapNotNull { host -> host.id.removePrefix("host-").toIntOrNull() }.maxOrNull()?.plus(1) ?: 1
                    return
                }
            } catch (_: Throwable) {
                // Corrupt roster falls back to defaults; credentials remain namespaced by host id.
            }
        }
        hosts.addAll(defaultHosts())
        activeId = hosts.first().id
    }

    private fun persist() {
        val target = store ?: return
        target.put(STORAGE_KEY, json.encodeToString(HostRosterSnapshot(hosts.toList(), activeId)))
    }

    companion object {
        private const val STORAGE_KEY = "myrm_mobile_android_host_roster_v1"

        fun defaultHosts(): List<HostRecord> =
            listOf(
                HostRecord(
                    id = "cloud",
                    label = "Myrm Cloud",
                    kind = HostKind.CLOUD,
                    baseUrl = "https://cloud.example",
                    channel = MobileChannel.PUBLIC_TUNNEL.name,
                ),
                HostRecord(
                    id = "server",
                    label = "Self-hosted Server",
                    kind = HostKind.SELF_HOSTED,
                    baseUrl = "https://server.example",
                    channel = MobileChannel.PUBLIC_TUNNEL.name,
                ),
            )
    }
}
