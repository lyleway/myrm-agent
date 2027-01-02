package com.myrmagent.mobile.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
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

@Composable
fun HubSpawnSection(viewModel: MyrmViewModel, onSpawned: () -> Unit) {
    val spawn by viewModel.spawn.collectAsStateWithLifecycle()
    val activeHostId by viewModel.activeHostId.collectAsStateWithLifecycle()
    var agentId by remember(activeHostId) { mutableStateOf("") }
    var projectId by remember(activeHostId) { mutableStateOf("") }
    var message by remember(activeHostId) { mutableStateOf("") }

    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceVariant),
    ) {
        Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("New task", style = MaterialTheme.typography.titleMedium)
            if (spawn.options.agents.isNotEmpty()) {
                Text(
                    "Agents: " + spawn.options.agents.joinToString { "${it.name} (${it.id})" },
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            if (spawn.options.projects.isNotEmpty()) {
                Text(
                    "Registered projects: " + spawn.options.projects.joinToString { "${it.name} (${it.id})" },
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            OutlinedTextField(
                value = agentId,
                onValueChange = { agentId = it },
                label = { Text("Agent id (blank = default)") },
                modifier = Modifier.fillMaxWidth(),
                singleLine = true,
            )
            OutlinedTextField(
                value = projectId,
                onValueChange = { projectId = it },
                label = { Text("Project id (optional)") },
                modifier = Modifier.fillMaxWidth(),
                singleLine = true,
            )
            OutlinedTextField(
                value = message,
                onValueChange = { message = it },
                label = { Text("Initial message") },
                modifier = Modifier.fillMaxWidth(),
                minLines = 2,
            )
            if (spawn.error != null) {
                Text(spawn.error ?: "", color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
            }
            Button(
                onClick = {
                    viewModel.spawnChat(agentId, projectId, message) {
                        agentId = ""
                        projectId = ""
                        message = ""
                        onSpawned()
                    }
                },
                enabled = !spawn.loading && message.isNotBlank(),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text(if (spawn.loading) "Starting…" else "Start encrypted task")
            }
            OutlinedButton(onClick = { viewModel.refreshSpawnOptions() }, enabled = !spawn.loading) {
                Text("Refresh agents/projects")
            }
        }
    }
}
