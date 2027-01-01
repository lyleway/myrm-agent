package com.myrmagent.mobile.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle

@Composable
fun ApprovalsScreen(viewModel: MyrmViewModel) {
    val approvals by viewModel.approvals.collectAsStateWithLifecycle()
    if (approvals.isEmpty()) {
        Column(
            modifier = Modifier.fillMaxSize().padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text("Approvals", style = MaterialTheme.typography.headlineSmall)
            Text(
                "No pending batches. Tool approval cards arrive over the encrypted chat stream.",
                style = MaterialTheme.typography.bodyMedium,
            )
        }
        return
    }
    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Approvals", style = MaterialTheme.typography.headlineSmall)
        for (draft in approvals) {
            val batch = draft.batch
            Card(
                modifier = Modifier.fillMaxWidth(),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
            ) {
                Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        text = "Batch ${batch.requestId} (${batch.batchSize} item${if (batch.batchSize == 1u) "" else "s"})",
                        style = MaterialTheme.typography.titleMedium,
                    )
                    Text(
                        text = "Timeout: ${batch.timeoutBehavior.name.lowercase()} after ${batch.timeoutSeconds?.toString() ?: "?"}s",
                        style = MaterialTheme.typography.bodySmall,
                    )
                    draft.items.forEachIndexed { index, itemDraft ->
                        ApprovalItemCard(viewModel, draft, index, itemDraft)
                    }
                    if (draft.error != null) {
                        Text(
                            text = draft.error,
                            color = MaterialTheme.colorScheme.error,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                    Button(
                        onClick = { viewModel.submitApproval(batch.requestId) },
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text("Submit all ${batch.items.size} decisions")
                    }
                }
            }
        }
    }
}
