package com.myrmagent.mobile.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.myrmagent.mobile.session.ChatLine
import com.myrmagent.mobile.session.ChatRole
import com.myrmagent.mobile.session.ChatToolProgress

@Composable
fun ChatBubble(line: ChatLine) {
    val isUser = line.role == ChatRole.USER
    var showPreview by remember(line.id) { mutableStateOf(false) }
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = if (isUser) Arrangement.End else Arrangement.Start,
    ) {
        Surface(
            color =
                if (isUser) {
                    MaterialTheme.colorScheme.primaryContainer
                } else {
                    MaterialTheme.colorScheme.surfaceVariant
                },
            contentColor =
                if (isUser) {
                    MaterialTheme.colorScheme.onPrimaryContainer
                } else {
                    MaterialTheme.colorScheme.onSurfaceVariant
                },
            shape = RoundedCornerShape(12.dp),
            modifier = Modifier.fillMaxWidth(0.86f),
        ) {
            Column(
                modifier = Modifier.padding(10.dp),
                verticalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                Text(
                    text = if (isUser) "You" else "Assistant",
                    style = MaterialTheme.typography.labelSmall,
                )
                Text(text = line.text, style = MaterialTheme.typography.bodyMedium)
                if (line.streaming) {
                    Text(
                        text = "Streaming…",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.primary,
                    )
                }
                if (!isUser && line.text.length > PREVIEW_TEXT_THRESHOLD) {
                    OutlinedButton(onClick = { showPreview = !showPreview }) {
                        Text(if (showPreview) "Hide preview" else "Open preview")
                    }
                    if (showPreview) {
                        ReadOnlyWebViewPreview(
                            html = HtmlPreviewDocument.fromPlainText("Message preview", line.text),
                            modifier = Modifier.fillMaxWidth().height(280.dp),
                        )
                    }
                }
            }
        }
    }
}

private const val PREVIEW_TEXT_THRESHOLD = 600

@Composable
fun PendingApprovalBanner(
    toolApprovalCount: Int,
    externalApprovalCount: Int,
    onOpenApprovals: () -> Unit,
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(
                    text = "Approvals waiting",
                    style = MaterialTheme.typography.titleSmall,
                    color = MaterialTheme.colorScheme.onPrimaryContainer,
                )
                Text(
                    text = "$toolApprovalCount tool approval item(s) and $externalApprovalCount external approval(s)",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onPrimaryContainer,
                )
            }
            Button(onClick = onOpenApprovals) { Text("Review") }
        }
    }
}

@Composable
fun ToolProgressCard(items: List<ChatToolProgress>) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text(text = "Tool progress", style = MaterialTheme.typography.titleSmall)
            for (item in items.takeLast(5)) {
                val detail = listOfNotNull(item.label, item.status, item.detail).joinToString(" · ")
                Text(text = detail, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}
