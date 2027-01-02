package com.myrmagent.mobile.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.myrmagent.mobile.approval.ApprovalBatchDraft
import com.myrmagent.mobile.approval.ApprovalDecisionType
import com.myrmagent.mobile.approval.ApprovalItemDraft
import com.myrmagent.mobile.approval.ApprovalPlanner

@Composable
fun ApprovalItemCard(
    viewModel: MyrmViewModel,
    draft: ApprovalBatchDraft,
    itemIndex: Int,
    itemDraft: ApprovalItemDraft,
    enabled: Boolean = true,
) {
    val item = draft.batch.items[itemIndex]
    val batchId = draft.batch.requestId
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant),
    ) {
        Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(
                text = "#${item.index.toInt() + 1} ${item.toolName}",
                style = MaterialTheme.typography.titleMedium,
            )
            if (item.description.isNotBlank()) {
                Text(text = item.description, style = MaterialTheme.typography.bodySmall)
            }
            RiskBadges(item)
            for ((field, initialText) in itemDraft.initialTexts) {
                OutlinedTextField(
                    value = itemDraft.editedTexts[field] ?: initialText,
                    onValueChange = { text -> viewModel.updateApprovalArg(batchId, itemIndex, field, text) },
                    label = { Text(field) },
                    modifier = Modifier.fillMaxWidth(),
                    enabled = enabled,
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(
                    onClick = { viewModel.setApprovalDecision(batchId, itemIndex, ApprovalDecisionType.APPROVE) },
                    enabled = enabled,
                ) {
                    Text("Approve")
                }
                OutlinedButton(
                    onClick = { viewModel.setApprovalDecision(batchId, itemIndex, ApprovalDecisionType.EDIT) },
                    enabled = enabled,
                ) {
                    Text("Edit & approve")
                }
                OutlinedButton(
                    onClick = { viewModel.setApprovalDecision(batchId, itemIndex, ApprovalDecisionType.REJECT) },
                    enabled = enabled,
                ) {
                    Text("Reject")
                }
            }
            val selected = itemDraft.decision
            if (selected != null) {
                Text(
                    text = "Selected: ${selected.wire}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.primary,
                )
            }
            if (itemDraft.invalidFields.isNotEmpty()) {
                Text(
                    text = "Invalid fields: ${itemDraft.invalidFields.joinToString()}",
                    color = MaterialTheme.colorScheme.error,
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            if (itemDraft.error != null) {
                Text(
                    text = itemDraft.error,
                    color = MaterialTheme.colorScheme.error,
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
    }
}

@Composable
private fun RiskBadges(item: uniffi.myrm_mobile_core.ToolApprovalItemDto) {
    val badges = ApprovalPlanner.riskBadges(item)
    if (badges.isEmpty()) return
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        var rowIndex = 0
        while (rowIndex < badges.size) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                for (label in badges.drop(rowIndex).take(2)) {
                    Surface(
                        color = riskColor(label),
                        shape = MaterialTheme.shapes.small,
                    ) {
                        Text(
                            text = label,
                            modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onPrimary,
                        )
                    }
                }
            }
            rowIndex += 2
        }
    }
}

private fun riskColor(label: String) = when {
    label.startsWith("HELD") || label.startsWith("IRREVERSIBLE") || label.startsWith("SOCIALLY") ->
        androidx.compose.ui.graphics.Color(0xFF8B2E2E)
    label.startsWith("SPEND") || label.startsWith("DUAL") -> androidx.compose.ui.graphics.Color(0xFF6A4B12)
    else -> androidx.compose.ui.graphics.Color(0xFF2E5A7A)
}
