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
fun ChatScreen(viewModel: MyrmViewModel) {
    val chat by viewModel.chat.collectAsStateWithLifecycle()
    val selectedChatId by viewModel.selectedChatId.collectAsStateWithLifecycle()
    val chatInput by viewModel.chatInput.collectAsStateWithLifecycle()
    val approvals by viewModel.approvals.collectAsStateWithLifecycle()
    val external by viewModel.externalApprovals.collectAsStateWithLifecycle()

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
                Text("Attach stream")
            }
            OutlinedButton(onClick = { viewModel.stopChat() }) { Text("Stop") }
        }
        val turnLabel =
            when {
                chat.awaitingApproval -> "Awaiting approval"
                chat.turnRunning -> "Running"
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
            Text(
                "${approvals.sumOf { it.batch.items.size }} tool approval item(s) and " +
                    "${external.approvals.size} external approval(s) waiting in Approvals",
                color = MaterialTheme.colorScheme.primary,
                style = MaterialTheme.typography.bodySmall,
            )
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
        Text("Stream events (${chat.events.size})", style = MaterialTheme.typography.titleMedium)
        if (chat.events.isEmpty()) {
            Text("No events yet. Attach a chat stream to consume SSE frames.", style = MaterialTheme.typography.bodySmall)
        }
        for (event in chat.events) {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(modifier = Modifier.padding(10.dp)) {
                    Text(event.type, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
                    Text(event.text, style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
}
