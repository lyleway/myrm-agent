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
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.myrmagent.mobile.core.KeyFingerprint

@Composable
fun SettingsScreen(viewModel: MyrmViewModel) {
    val hosts by viewModel.hosts.collectAsStateWithLifecycle()
    val activeHostId by viewModel.activeHostId.collectAsStateWithLifecycle()
    val sessionState by viewModel.sessionState.collectAsStateWithLifecycle()
    val pairingInfo by viewModel.pairingInfo.collectAsStateWithLifecycle()
    val notice by viewModel.notice.collectAsStateWithLifecycle()
    var link by remember { mutableStateOf("") }
    val active = hosts.firstOrNull { it.id == activeHostId }

    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text("Settings & Pairing", style = MaterialTheme.typography.headlineSmall)
        Text("Host roster", style = MaterialTheme.typography.titleMedium)
        for (host in hosts) {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(
                        "${host.label} (${host.kind.name.lowercase()})",
                        style = MaterialTheme.typography.titleSmall,
                    )
                    Text(
                        "${host.channelValue().name} · ${host.baseUrl}" + if (host.paired) " · paired" else " · not paired",
                        style = MaterialTheme.typography.bodySmall,
                    )
                    if (host.projects.isNotEmpty()) {
                        Text(
                            "Registered projects: ${host.projects.joinToString { it.name }}",
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                    if (host.id == activeHostId) {
                        Text("Active host", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary)
                    } else {
                        OutlinedButton(onClick = { viewModel.switchHost(host.id) }) { Text("Switch to this host") }
                    }
                }
            }
        }
        OutlinedButton(onClick = { viewModel.addHost() }) { Text("Add self-hosted host slot") }

        Text("Pairing link", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(
            value = link,
            onValueChange = { link = it },
            label = { Text("#e2ee=…&pair=… link") },
            modifier = Modifier.fillMaxWidth(),
            minLines = 2,
        )
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { viewModel.inspectPairingLink(link) }, enabled = link.isNotBlank()) {
                Text("Inspect only")
            }
            Button(onClick = { viewModel.applyPairingLink(link) }, enabled = link.isNotBlank()) {
                Text("Pair active host")
            }
        }
        if (notice != null) {
            Text(notice ?: "", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
        }
        val info = pairingInfo
        if (info != null) {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("Parsed pairing link", style = MaterialTheme.typography.titleSmall)
                    Text("Origin: ${info.origin}", style = MaterialTheme.typography.bodySmall)
                    Text("Channel: ${info.channel.name}", style = MaterialTheme.typography.bodySmall)
                    Text("Target path: ${info.targetPath}", style = MaterialTheme.typography.bodySmall)
                    info.relayDeviceId?.let { Text("Relay device: $it", style = MaterialTheme.typography.bodySmall) }
                    Text("Sanitized URL: ${info.sanitizedUrl}", style = MaterialTheme.typography.bodySmall)
                    val fingerprint =
                        KeyFingerprint.ofPublicKeyB64(info.desktopPublicKeyB64 ?: sessionState?.serverPublicKeyB64)
                    Text(
                        "Desktop key fingerprint: ${fingerprint ?: "not present in link"}",
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        }
        OutlinedButton(onClick = { viewModel.refreshToken() }, enabled = active?.paired == true) {
            Text("Refresh pairing token")
        }
        OutlinedButton(onClick = { viewModel.revokeActiveHost() }, enabled = active != null) {
            Text("Revoke credentials for active host")
        }
        Text(
            "Credentials are encrypted with AndroidKeyStore AES-GCM and namespaced per host; no plaintext secret is written to disk.",
            style = MaterialTheme.typography.bodySmall,
        )
    }
}
