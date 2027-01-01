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
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle

@Composable
fun TasksScreen(viewModel: MyrmViewModel) {
    val tasks by viewModel.tasks.collectAsStateWithLifecycle()
    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text("Tasks & Cron", style = MaterialTheme.typography.headlineSmall)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { viewModel.refreshCron() }, enabled = !tasks.loading) { Text("Refresh jobs") }
        }
        if (tasks.loading) {
            Text("Loading scheduled jobs…", style = MaterialTheme.typography.bodySmall)
        }
        if (tasks.actionMessage != null) {
            Text(tasks.actionMessage ?: "", style = MaterialTheme.typography.bodySmall)
        }
        if (tasks.error != null) {
            Text(tasks.error ?: "", color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
        }
        if (!tasks.loading && tasks.error == null && tasks.jobs.isEmpty() && tasks.actionMessage == null) {
            Text("No scheduled jobs loaded yet.", style = MaterialTheme.typography.bodySmall)
        }
        for (job in tasks.jobs) {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(job.name, style = MaterialTheme.typography.titleSmall)
                    Text(
                        "${job.jobType} · ${job.status} · ${job.schedule}",
                        style = MaterialTheme.typography.bodySmall,
                    )
                    job.nextRunAt?.let { Text("Next run: $it", style = MaterialTheme.typography.bodySmall) }
                    job.lastError?.let { Text("Last error: $it", color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                    OutlinedButton(onClick = { viewModel.triggerCron(job.id) }) { Text("Trigger now") }
                }
            }
        }
    }
}
