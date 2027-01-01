package com.myrmagent.mobile.session

import com.myrmagent.mobile.core.CoreTransport
import com.myrmagent.mobile.core.HandshakeCoordinator
import com.myrmagent.mobile.core.OkHttpTransport
import com.myrmagent.mobile.core.SecureApiClient
import com.myrmagent.mobile.data.HostRecord
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import uniffi.myrm_mobile_core.MobileClient
import uniffi.myrm_mobile_core.ToolApprovalBatchDto

/** One active host's native client, transport, coordinator, chat stream and approval queue. */
class HostSession(
    val record: HostRecord,
    val client: MobileClient,
    val transport: CoreTransport,
    val coordinator: HandshakeCoordinator,
    val api: SecureApiClient,
) : AutoCloseable {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val mutableApprovals = MutableStateFlow<List<ToolApprovalBatchDto>>(emptyList())
    val approvals: StateFlow<List<ToolApprovalBatchDto>> = mutableApprovals.asStateFlow()
    val chatController: ChatStreamController = ChatStreamController(api, scope) { batch -> addApproval(batch) }
    val chatState: StateFlow<ChatUiState> = chatController.state

    fun addApproval(batch: ToolApprovalBatchDto) {
        mutableApprovals.update { current ->
            if (current.any { it.requestId == batch.requestId }) current else current + batch
        }
    }

    fun dismissApproval(batchId: String) {
        mutableApprovals.update { current -> current.filterNot { it.requestId == batchId } }
    }

    fun clearApprovals() {
        mutableApprovals.value = emptyList()
    }

    fun refreshApprovalsSnapshot(): List<ToolApprovalBatchDto> = mutableApprovals.value

    override fun close() {
        chatController.reset()
        mutableApprovals.value = emptyList()
        scope.cancel()
        client.close()
    }

    companion object {
        fun create(
            record: HostRecord,
            client: MobileClient,
            transportFactory: () -> CoreTransport = { OkHttpTransport() },
        ): HostSession {
            val transport = transportFactory()
            val coordinator = HandshakeCoordinator(client, transport)
            val api = SecureApiClient(client, transport, coordinator)
            return HostSession(record, client, transport, coordinator, api)
        }
    }
}
