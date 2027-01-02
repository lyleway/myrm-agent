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
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.myrmagent.mobile.session.StreamStatus

@Composable
fun ChatScreen(viewModel: MyrmViewModel, onOpenApprovals: () -> Unit = {}) {
    val chat by viewModel.chat.collectAsStateWithLifecycle()
    val selectedChatId by viewModel.selectedChatId.collectAsStateWithLifecycle()
    val chatInput by viewModel.chatInput.collectAsStateWithLifecycle()
    val approvals by viewModel.approvals.collectAsStateWithLifecycle()
    val external by viewModel.externalApprovals.collectAsStateWithLifecycle()
    val activeChatId = selectedChatId.trim().ifBlank { chat.chatId.orEmpty() }

    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text("Chat", style = MaterialTheme.typography.headlineSmall)
        OutlinedTextField(
            value = selectedChatId,
            onValueChange = { viewModel.setSelectedChatId(it) },
            label = { Text("Chat id") },
            modifier = Modifier.fillMaxWidth(),
            singleLine = true,
        )
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(
                onClick = { viewModel.attachChat(selectedChatId.trim()) },
                enabled = selectedChatId.isNotBlank(),
            ) {
                Text("Load / attach")
            }
            OutlinedButton(onClick = { viewModel.stopChat() }) { Text("Stop") }
        }
        val turnLabel =
            when {
                chat.awaitingApproval -> "Awaiting approval"
                chat.turnRunning -> "Running"
                chat.streaming -> "Streaming"
                chat.status == StreamStatus.LIVE -> "Live"
                else -> null
            }
        if (turnLabel != null) {
            Text(turnLabel, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
        }
        if (chat.status != StreamStatus.IDLE && chat.status != StreamStatus.LIVE) {
            Surface(
                color = when (chat.status) {
                    StreamStatus.STOPPED -> Color(0xFF4A2020)
                    else -> Color(0xFF4A3B12)
                },
                shape = MaterialTheme.shapes.small,
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(modifier = Modifier.padding(10.dp)) {
                    Text(
                        text = "Connection: ${chat.status.name.lowercase()}" +
                            (chat.statusDetail?.let { " — $it" } ?: ""),
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        }
        if (approvals.isNotEmpty() || external.approvals.isNotEmpty()) {
            PendingApprovalBanner(
                toolApprovalCount = approvals.sumOf { it.batch.items.size },
                externalApprovalCount = external.approvals.size,
                onOpenApprovals = onOpenApprovals,
            )
        }
        if (chat.toolProgress.isNotEmpty()) {
            ToolProgressCard(chat.toolProgress)
        }
        TakeoverPreviewCard(viewModel, activeChatId)
        if (chat.loadingHistory) {
            Text("Loading conversation history…", style = MaterialTheme.typography.bodySmall)
        }
        if (chat.historyError != null) {
            Text(
                text = chat.historyError ?: "",
                color = MaterialTheme.colorScheme.error,
                style = MaterialTheme.typography.bodySmall,
            )
        }
        if (chat.hasMoreHistory && chat.nextCursor != null) {
            OutlinedButton(
                onClick = { viewModel.loadOlderHistory(activeChatId) },
                enabled = !chat.loadingOlder && activeChatId.isNotBlank(),
            ) {
                Text(if (chat.loadingOlder) "Loading older messages…" else "Load older messages")
            }
        }
        if (chat.lines.isEmpty() && !chat.loadingHistory) {
            Text(
                "No messages yet. Loading a chat fetches its history and the active stream.",
                style = MaterialTheme.typography.bodySmall,
            )
        }
        for (line in chat.lines) {
            ChatBubble(line)
        }
        OutlinedTextField(
            value = chatInput,
            onValueChange = { viewModel.setChatInput(it) },
            label = { Text("Message (send starts a turn or steers a running turn)") },
            modifier = Modifier.fillMaxWidth(),
            minLines = 2,
        )
        Button(
            onClick = {
                viewModel.sendMessage(selectedChatId.trim(), chatInput)
                viewModel.setChatInput("")
            },
            enabled = selectedChatId.isNotBlank() && chatInput.isNotBlank(),
        ) {
            Text("Send over E2EE")
        }
        if (chat.error != null) {
            Text(chat.error ?: "", color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
        }
    }
}
