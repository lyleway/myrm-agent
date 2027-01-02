package com.myrmagent.mobile.ui

import androidx.lifecycle.viewModelScope
import com.myrmagent.mobile.session.getCronJobs
import com.myrmagent.mobile.session.triggerCronJob
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

fun MyrmViewModel.refreshCron() {
    viewModelScope.launch {
        val session = manager.activeSession.value ?: return@launch
        mutableTasks.update { it.copy(loading = true, error = null, actionMessage = null) }
        try {
            val jobs = session.api.getCronJobs()
            mutableTasks.value = TasksUiState(jobs = jobs)
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: Throwable) {
            mutableTasks.update { it.copy(loading = false, error = error.message ?: "Failed to load cron jobs") }
        }
    }
}

fun MyrmViewModel.triggerCron(jobId: String) {
    viewModelScope.launch {
        val session = manager.activeSession.value ?: return@launch
        mutableTasks.update { it.copy(actionMessage = "Triggering $jobId…") }
        try {
            session.api.triggerCronJob(jobId)
            mutableTasks.update { it.copy(actionMessage = "Triggered $jobId") }
            val jobs = session.api.getCronJobs()
            mutableTasks.value = TasksUiState(jobs = jobs, actionMessage = "Triggered $jobId")
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: Throwable) {
            mutableTasks.update { it.copy(actionMessage = "Trigger failed: ${error.message ?: "unknown error"}") }
        }
    }
}
