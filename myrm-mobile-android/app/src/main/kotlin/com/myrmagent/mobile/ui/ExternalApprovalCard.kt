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
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.myrmagent.mobile.session.ExternalApprovalRecord

@Composable
fun ExternalApprovalCard(
    record: ExternalApprovalRecord,
    enabled: Boolean,
    onApprove: () -> Unit,
    onDeny: () -> Unit,
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant),
    ) {
        Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(
                "${record.actionType} · ${record.severity}",
                style = MaterialTheme.typography.titleSmall,
            )
            if (!record.reason.isNullOrBlank()) {
                Text(record.reason ?: "", style = MaterialTheme.typography.bodySmall)
            }
            Text(record.summary, style = MaterialTheme.typography.bodySmall)
            if (!record.expiresAt.isNullOrBlank()) {
                Text("Expires: ${record.expiresAt}", style = MaterialTheme.typography.labelSmall)
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = onApprove, enabled = enabled) { Text("Approve") }
                OutlinedButton(onClick = onDeny, enabled = enabled) { Text("Deny") }
            }
        }
    }
}
