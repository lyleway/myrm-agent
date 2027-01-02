package com.myrmagent.mobile.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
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
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import uniffi.myrm_mobile_core.ActiveSessionDto
import uniffi.myrm_mobile_core.RecentSessionDto

@Composable
fun HubScreen(viewModel: MyrmViewModel, onOpenChat: () -> Unit = {}) {
    val hosts by viewModel.hosts.collectAsStateWithLifecycle()
    val activeHostId by viewModel.activeHostId.collectAsStateWithLifecycle()
    val sessionState by viewModel.sessionState.collectAsStateWithLifecycle()
    val hub by viewModel.hub.collectAsStateWithLifecycle()
    val active = hosts.firstOrNull { it.id == activeHostId }

    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Hub", style = MaterialTheme.typography.headlineSmall)
        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            for (host in hosts) {
                if (host.id == activeHostId) {
                    Button(onClick = { viewModel.switchHost(host.id) }) { Text(host.label) }
                } else {
                    OutlinedButton(onClick = { viewModel.switchHost(host.id) }) { Text(host.label) }
                }
            }
        }
        Card(
            modifier = Modifier.fillMaxWidth(),
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant),
        ) {
            Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(active?.let { "${it.label} · ${it.channelValue().name}" } ?: "No host selected")
                Text(
                    text = if (active?.paired == true) "Pairing link adopted" else "Not paired: paste a pairing link in Settings",
                    style = MaterialTheme.typography.bodySmall,
                )
                val stateText =
                    when {
                        sessionState?.established == true ->
                            "E2EE session active · generation ${sessionState?.generation} · ${sessionState?.sessionIdPrefix ?: "-"}"
                        else -> "E2EE session not established yet"
                    }
                Text(stateText, style = MaterialTheme.typography.bodySmall)
                val fingerprint = com.myrmagent.mobile.core.KeyFingerprint.ofPublicKeyB64(sessionState?.serverPublicKeyB64)
                if (fingerprint != null) {
                    Text(
                        "Desktop fingerprint: $fingerprint",
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { viewModel.refreshHub() }, enabled = !hub.loading) { Text("Refresh hub") }
            if (hub.loading) {
                CircularProgressIndicator()
            }
        }
        if (hub.error != null) {
            Text(hub.error ?: "", color = MaterialTheme.colorScheme.error)
        }
        HubSpawnSection(viewModel, onSpawned = onOpenChat)
        val sessions = hub.sessions
        if (sessions != null) {
            Text(
                "Parallel slots: ${sessions.availableSlots}/${sessions.maxConcurrent}",
                style = MaterialTheme.typography.titleMedium,
            )
            if (sessions.curtainActive) {
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer)) {
                    Text(
                        "Screen privacy curtain is active",
                        modifier = Modifier.padding(12.dp),
                        color = MaterialTheme.colorScheme.onPrimaryContainer,
                    )
                }
            }
            Text("Active sessions (${sessions.activeSessions.size})", style = MaterialTheme.typography.titleMedium)
            if (sessions.activeSessions.isEmpty()) {
                Text("No active sessions", style = MaterialTheme.typography.bodySmall)
            } else {
                for (session in sessions.activeSessions) {
                    ActiveSessionCard(session) {
                        viewModel.openChat(session.chatId)
                        onOpenChat()
                    }
                }
            }
            Text("Recent sessions (${sessions.recentSessions.size})", style = MaterialTheme.typography.titleMedium)
            if (sessions.recentSessions.isEmpty()) {
                Text("No recent sessions", style = MaterialTheme.typography.bodySmall)
            } else {
                for (session in sessions.recentSessions) {
                    RecentSessionCard(session) {
                        viewModel.openChat(session.chatId)
                        onOpenChat()
                    }
                }
            }
        }
    }
}

@Composable
private fun ActiveSessionCard(session: ActiveSessionDto, onClick: () -> Unit) {
    Card(modifier = Modifier.fillMaxWidth().clickable(onClick = onClick)) {
        Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(session.agentName ?: session.agentId ?: session.agentType, style = MaterialTheme.typography.titleSmall)
            Text("Chat: ${session.chatId}", style = MaterialTheme.typography.bodySmall)
            Text(
                "Elapsed: ${session.elapsedSeconds.toInt()}s",
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

@Composable
private fun RecentSessionCard(session: RecentSessionDto, onClick: () -> Unit) {
    Card(modifier = Modifier.fillMaxWidth().clickable(onClick = onClick)) {
        Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(session.title ?: session.chatId, style = MaterialTheme.typography.titleSmall)
            Text(
                listOfNotNull(session.agentName ?: session.agentId, session.chatId).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}
