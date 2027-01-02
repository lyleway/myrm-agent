package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.CoreTransport
import com.myrmagent.mobile.core.HandshakeCoordinator
import com.myrmagent.mobile.core.OkHttpTransport
import com.myrmagent.mobile.core.SecureApiClient
import com.myrmagent.mobile.core.TokenScope
import com.myrmagent.mobile.data.HostRecord
import com.myrmagent.mobile.data.HostTokenVault
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import uniffi.myrm_mobile_core.CredentialStore
import uniffi.myrm_mobile_core.MobileClient
import uniffi.myrm_mobile_core.MobileHubSessionsDto
import uniffi.myrm_mobile_core.PairTokenClaimsDto
import uniffi.myrm_mobile_core.ToolApprovalBatchDto
import uniffi.myrm_mobile_core.parsePairTokenClaims
import java.util.concurrent.ConcurrentHashMap

/** One active host's native client, transport, coordinator, token slots, chat stream and approval queue. */
class HostSession private constructor(
    val record: HostRecord,
    val client: MobileClient,
    val transport: CoreTransport,
    val coordinator: HandshakeCoordinator,
    val api: SecureApiClient,
    private val tokenVault: HostTokenVault,
    private val tokens: HostTokenController,
) : AutoCloseable {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val mutableApprovals = MutableStateFlow<List<ToolApprovalBatchDto>>(emptyList())
    val approvals: StateFlow<List<ToolApprovalBatchDto>> = mutableApprovals.asStateFlow()
    val chatController: ChatStreamController = ChatStreamController(api, scope) { batch, messageId ->
        addApproval(batch, messageId)
    }
    val chatState: StateFlow<ChatUiState> = chatController.state
    private val approvalMessageIds = ConcurrentHashMap<String, String>()

    fun addApproval(batch: ToolApprovalBatchDto, messageId: String? = null) {
        if (!messageId.isNullOrBlank()) approvalMessageIds[batch.requestId] = messageId
        mutableApprovals.update { current ->
            if (current.any { it.requestId == batch.requestId }) current else current + batch
        }
    }

    fun approvalMessageId(batchId: String): String? = approvalMessageIds[batchId]

    fun dismissApproval(batchId: String) {
        approvalMessageIds.remove(batchId)
        mutableApprovals.update { current -> current.filterNot { it.requestId == batchId } }
    }

    fun clearApprovals() {
        approvalMessageIds.clear()
        mutableApprovals.value = emptyList()
    }

    fun refreshApprovalsSnapshot(): List<ToolApprovalBatchDto> = mutableApprovals.value

    suspend fun ensureHubToken() = api.withTokenLock { tokens.ensureHubTokenLocked() }

    suspend fun ensureChatToken(chatId: String) = api.withTokenLock { tokens.ensureChatTokenLocked(chatId) }

    suspend fun refreshActiveToken(): PairTokenClaimsDto? = api.withTokenLock { tokens.refreshActiveTokenLocked() }

    suspend fun loadHub(): MobileHubSessionsDto = api.getHub(TokenScope.HUB)

    suspend fun loadSpawnOptions(): SpawnOptionsUi = api.getSpawnOptions(TokenScope.HUB)

    suspend fun spawnSession(agentId: String, projectId: String?, initialMessage: String): SpawnedSessionUi {
        val spawned = api.spawnChat(agentId, projectId, initialMessage, TokenScope.HUB)
        val claims = parsePairTokenClaims(spawned.token)
        if (claims?.purpose != "mobile_hub" || claims.chatId != spawned.chatId) {
            throw HostTokenUnavailableException("Spawn returned an unexpected chat token")
        }
        tokenVault.rememberChatToken(spawned.token, spawned.chatId)
        return spawned
    }

    suspend fun turnState(chatId: String) = api.getTurnState(chatId, TokenScope.CHAT)

    suspend fun cancelTurn(chatId: String): Boolean = api.cancelChat(chatId, TokenScope.CHAT)

    /** Stops the local stream immediately, then asks the host to cancel the active turn asynchronously. */
    fun stopChat(chatId: String?, onRemoteCancelFailed: (Throwable) -> Unit = {}) {
        chatController.stop()
        if (chatId.isNullOrBlank()) return
        scope.launch {
            val error = runCatching { cancelTurn(chatId) }.exceptionOrNull()
            if (error != null && error !is CancellationException) onRemoteCancelFailed(error)
        }
    }

    suspend fun steer(chatId: String, message: String): SteerResult =
        api.steerChat(chatId, message, TokenScope.CHAT)

    suspend fun loadChatApprovals(chatId: String): ChatApprovalList =
        api.getChatApprovals(chatId, TokenScope.CHAT)

    suspend fun resolveExternalApproval(
        chatId: String,
        approvalId: String,
        decision: ExternalApprovalDecision,
    ): Boolean = api.resolveChatApproval(chatId, approvalId, decision, TokenScope.CHAT)

    suspend fun loadTakeoverSnapshot(chatId: String): TakeoverSnapshotUi? =
        api.getTakeoverSnapshot(chatId, TokenScope.CHAT)

    override fun close() {
        chatController.reset()
        approvalMessageIds.clear()
        mutableApprovals.value = emptyList()
        scope.cancel()
        (transport as? AutoCloseable)?.let { runCatching { it.close() } }
        client.close()
    }

    companion object {
        fun create(
            record: HostRecord,
            client: MobileClient,
            transportFactory: () -> CoreTransport = { OkHttpTransport() },
            credentialStore: CredentialStore,
        ): HostSession {
            val transport = transportFactory()
            val coordinator = HandshakeCoordinator(client, transport)
            val api = SecureApiClient(client, transport, coordinator)
            val vault = HostTokenVault(credentialStore, record.id)
            val tokens =
                HostTokenController(client, vault) { method, path, bodyJson ->
                    api.executeJson(method, path, bodyJson, tokenScope = TokenScope.ACTIVE)
                }
            api.tokenActivator = tokens
            vault.seedFromCoreStore()
            return HostSession(record, client, transport, coordinator, api, vault, tokens)
        }
    }
}
