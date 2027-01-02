package com.myrmagent.mobile.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.myrmagent.mobile.approval.ApprovalGate
import com.myrmagent.mobile.session.ExternalApprovalDecision

@Composable
fun ApprovalsScreen(viewModel: MyrmViewModel) {
    val approvals by viewModel.approvals.collectAsStateWithLifecycle()
    val external by viewModel.externalApprovals.collectAsStateWithLifecycle()
    val submitting by viewModel.submitting.collectAsStateWithLifecycle()
    val approvalNotice by viewModel.approvalNotice.collectAsStateWithLifecycle()
    val selectedChatId by viewModel.selectedChatId.collectAsStateWithLifecycle()
    val chat by viewModel.chat.collectAsStateWithLifecycle()
    val resumed = rememberIsResumed()
    val chatId = selectedChatId.ifBlank { chat.chatId ?: "" }

    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text("Approvals", style = MaterialTheme.typography.headlineSmall)
            OutlinedButton(onClick = { viewModel.refreshApprovals() }) { Text("Refresh") }
        }
        if (!resumed) {
            Text(
                "Approvals require an unlocked, active app. Decisions are disabled while inactive.",
                color = MaterialTheme.colorScheme.error,
                style = MaterialTheme.typography.bodySmall,
            )
        }
        if (external.desktopOnly > 0) {
            Text(
                "${external.desktopOnly} more approval(s) for this chat require the desktop.",
                color = MaterialTheme.colorScheme.secondary,
                style = MaterialTheme.typography.bodySmall,
            )
        }
        if (approvalNotice != null) {
            Text(
                approvalNotice ?: "",
                color = MaterialTheme.colorScheme.primary,
                style = MaterialTheme.typography.bodySmall,
            )
        }
        if (external.error != null) {
            Text(external.error ?: "", color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
        }
        Text(
            "External agent approvals (${external.approvals.size})",
            style = MaterialTheme.typography.titleMedium,
        )
        if (chatId.isBlank()) {
            Text(
                "Open a chat from the Hub to load its external agent approvals.",
                style = MaterialTheme.typography.bodySmall,
            )
        } else if (external.approvals.isEmpty()) {
            Text("No external agent permission requests for this chat.", style = MaterialTheme.typography.bodySmall)
        } else {
            for (record in external.approvals) {
                val key = "external:${record.id}"
                ExternalApprovalCard(
                    record = record,
                    enabled = ApprovalGate.enabled(resumed, key, submitting),
                    onApprove = { viewModel.resolveExternalApproval(record.id, ExternalApprovalDecision.APPROVE) },
                    onDeny = { viewModel.resolveExternalApproval(record.id, ExternalApprovalDecision.DENY) },
                )
            }
        }
        Text("Tool approval batches (${approvals.size})", style = MaterialTheme.typography.titleMedium)
        if (approvals.isEmpty()) {
            Text(
                "No pending batches. Tool approval cards arrive over the encrypted chat stream.",
                style = MaterialTheme.typography.bodyMedium,
            )
        }
        for (draft in approvals) {
            val batch = draft.batch
            val batchId = batch.requestId
            val enabled = ApprovalGate.enabled(resumed, batchId, submitting)
            Card(
                modifier = Modifier.fillMaxWidth(),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
            ) {
                Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        text = "Batch $batchId (${batch.batchSize} item${if (batch.batchSize == 1u) "" else "s"})",
                        style = MaterialTheme.typography.titleMedium,
                    )
                    Text(
                        text = "Timeout: ${batch.timeoutBehavior.name.lowercase()} after ${batch.timeoutSeconds?.toString() ?: "?"}s",
                        style = MaterialTheme.typography.bodySmall,
                    )
                    draft.items.forEachIndexed { index, itemDraft ->
                        ApprovalItemCard(viewModel, draft, index, itemDraft, enabled)
                    }
                    if (draft.error != null) {
                        Text(
                            text = draft.error,
                            color = MaterialTheme.colorScheme.error,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                    Button(
                        onClick = { viewModel.submitApproval(batchId) },
                        enabled = enabled,
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(if (batchId in submitting) "Submitting…" else "Submit all ${batch.items.size} decisions")
                    }
                }
            }
        }
    }
}
