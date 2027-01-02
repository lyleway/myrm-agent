package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.CoreTransport
import com.myrmagent.mobile.data.HostRecord
import com.myrmagent.mobile.data.HostRoster
import com.myrmagent.mobile.data.HostTokenVault
import com.myrmagent.mobile.data.InMemoryCredentialStore
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import uniffi.myrm_mobile_core.CredentialStore
import uniffi.myrm_mobile_core.HttpRequestSpec
import uniffi.myrm_mobile_core.MobileChannel
import uniffi.myrm_mobile_core.MobileClient
import uniffi.myrm_mobile_core.PairingLinkInfo
import uniffi.myrm_mobile_core.parsePairingLink

/**
 * Owns the host roster and at most one active [HostSession]. Switching host closes the prior client, cancels its SSE
 * stream and clears approvals; credential keys stay namespaced per host id inside the host-injected store.
 */
class HostSessionManager(
    val roster: HostRoster,
    private val credentialStore: CredentialStore,
    private val transportFactory: () -> CoreTransport,
    private val clientFactory: (HostRecord, CredentialStore) -> MobileClient,
) {
    private val mutableHosts = MutableStateFlow(roster.all())
    val hosts: StateFlow<List<HostRecord>> = mutableHosts.asStateFlow()
    private val mutableActiveHostId = MutableStateFlow(roster.activeHostId())
    val activeHostId: StateFlow<String?> = mutableActiveHostId.asStateFlow()
    private val mutableActiveSession = MutableStateFlow<HostSession?>(null)
    val activeSession: StateFlow<HostSession?> = mutableActiveSession.asStateFlow()

    fun start() {
        val hostId = roster.activeHostId() ?: roster.all().firstOrNull()?.id ?: return
        if (mutableActiveSession.value?.record?.id == hostId) return
        switchHost(hostId)
    }

    fun switchHost(hostId: String) {
        if (!roster.select(hostId)) return
        closeActiveSession()
        val record = roster.find(hostId) ?: return
        val client = clientFactory(record, credentialStore)
        val session = HostSession.create(record, client, transportFactory, credentialStore)
        mutableHosts.value = roster.all()
        mutableActiveHostId.value = hostId
        mutableActiveSession.value = session
    }

    fun pairHost(hostId: String, link: String): PairingLinkInfo {
        val info = parseCompletePairingLink(link)
        val existing = roster.find(hostId) ?: error("Unknown host $hostId")
        val candidate = existing.copy(
            baseUrl = info.origin,
            channel = info.channel.name,
            relayDeviceId = info.relayDeviceId,
        )
        if (info.channel == MobileChannel.SELF_HOSTED_RELAY) {
            validateRelayLanding(info, candidate)
        }
        val provisional = clientFactory(candidate, credentialStore)
        try {
            provisional.adoptPairingLink(link)
        } catch (error: Throwable) {
            provisional.close()
            throw error
        }
        HostTokenVault(credentialStore, hostId).removeAll()
        roster.applyParsedLink(hostId, info)
        mutableHosts.value = roster.all()
        if (mutableActiveHostId.value == hostId) {
            closeActiveSession()
            val session =
                HostSession.create(roster.find(hostId) ?: candidate, provisional, transportFactory, credentialStore)
            mutableActiveHostId.value = hostId
            mutableActiveSession.value = session
        } else {
            provisional.close()
        }
        return info
    }

    /** Atomically validates and adds a new paired host without disturbing the active session on failure. */
    fun addAndPairHost(link: String): PairingLinkInfo {
        val info = parseCompletePairingLink(link)
        val label =
            runCatching { java.net.URI(info.origin).host }
                .getOrNull()
                ?.takeIf { it.isNotBlank() }
                ?: "Desktop"
        val provisionalProfile =
            com.myrmagent.mobile.data.HostRecord(
                id = "provisional",
                label = label,
                kind = com.myrmagent.mobile.data.HostKind.SELF_HOSTED,
                baseUrl = info.origin,
                channel = info.channel.name,
                relayDeviceId = info.relayDeviceId,
            )
        if (info.channel == MobileChannel.SELF_HOSTED_RELAY) {
            validateRelayLanding(info, provisionalProfile)
        }
        val verifier = clientFactory(provisionalProfile, InMemoryCredentialStore())
        try {
            verifier.adoptPairingLink(link)
        } finally {
            verifier.close()
        }
        val created = roster.addSelfHosted(label)
        var client: MobileClient? = null
        return try {
            val paired = roster.applyParsedLink(created.id, info) ?: error("Failed to persist host record")
            val nextClient = clientFactory(paired, credentialStore)
            client = nextClient
            nextClient.adoptPairingLink(link)
            val nextSession = HostSession.create(paired, nextClient, transportFactory, credentialStore)
            client = null
            roster.select(created.id)
            closeActiveSession()
            mutableHosts.value = roster.all()
            mutableActiveHostId.value = created.id
            mutableActiveSession.value = nextSession
            info
        } catch (error: Throwable) {
            client?.close()
            deleteHostCredentials(created.id)
            roster.remove(created.id)
            mutableHosts.value = roster.all()
            throw error
        }
    }

    fun addHost(label: String): HostRecord {
        val record = roster.addSelfHosted(label)
        mutableHosts.value = roster.all()
        return record
    }

    fun revokeHost(hostId: String) {
        if (mutableActiveSession.value?.record?.id == hostId) {
            closeActiveSession()
        }
        deleteHostCredentials(hostId)
        roster.markUnpaired(hostId)
        mutableHosts.value = roster.all()
        if (mutableActiveHostId.value == hostId) {
            val record = roster.find(hostId)
            if (record != null) {
                val client = clientFactory(record, credentialStore)
                val session = HostSession.create(record, client, transportFactory, credentialStore)
                mutableActiveSession.value = session
            }
        }
    }

    suspend fun loadSpawnOptions(): SpawnOptionsUi? {
        val session = mutableActiveSession.value ?: return null
        val options = session.loadSpawnOptions()
        if (mutableActiveSession.value !== session) return null
        roster.setProjects(session.record.id, options.projects)
        mutableHosts.value = roster.all()
        return options
    }

    suspend fun spawnSession(agentId: String, projectId: String?, initialMessage: String): SpawnedSessionUi {
        val session = mutableActiveSession.value ?: throw IllegalStateException("No active host session")
        return session.spawnSession(agentId, projectId, initialMessage)
    }

    suspend fun refreshActiveToken() {
        mutableActiveSession.value?.refreshActiveToken()
    }

    fun close() {
        closeActiveSession()
    }

    /** Validates a self-hosted relay's `/d/<device>` landing redirect and routing cookie without touching stored hosts. */
    private fun validateRelayLanding(info: PairingLinkInfo, profile: HostRecord) {
        val landingUrl = info.landingRequestUrl?.takeIf { it.isNotBlank() }
            ?: error("Relay pairing link has no landing URL")
        val temporaryClient = clientFactory(profile, InMemoryCredentialStore())
        try {
            val transport = transportFactory()
            try {
                val response =
                    transport.execute(
                        HttpRequestSpec(
                            method = "GET",
                            url = landingUrl,
                            headers = emptyList(),
                            body = null,
                            followRedirects = false,
                        ),
                    )
                temporaryClient.validateRelayLanding(response)
            } finally {
                (transport as? AutoCloseable)?.let { runCatching { it.close() } }
            }
        } finally {
            temporaryClient.close()
        }
    }

    private fun deleteHostCredentials(hostId: String) {
        HostTokenVault(credentialStore, hostId).removeAll()
        credentialStore.delete("myrm-mobile-core:$hostId:pair_token")
        credentialStore.delete("myrm-mobile-core:$hostId:desktop_public_key")
    }

    private fun parseCompletePairingLink(link: String): PairingLinkInfo {
        val info = parsePairingLink(link)
        require(!info.desktopPublicKeyB64.isNullOrBlank()) { "Pairing link is missing desktop public key" }
        require(!info.pairToken.isNullOrBlank()) { "Pairing link is missing pair token" }
        return info
    }

    private fun closeActiveSession() {
        mutableActiveSession.value?.let { session ->
            session.chatController.reset()
            session.clearApprovals()
            session.close()
        }
        mutableActiveSession.value = null
    }
}
