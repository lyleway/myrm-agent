package com.myrmagent.mobile.ui

import androidx.lifecycle.viewModelScope
import com.myrmagent.mobile.session.getCronJobs
import com.myrmagent.mobile.session.triggerCronJob
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

fun MyrmViewModel.refreshCron() {
    val vm = this
    vm.viewModelScope.launch {
        val session = vm.manager.activeSession.value ?: return@launch
        vm.mutableTasks.update { it.copy(loading = true, error = null, actionMessage = null) }
        try {
            val jobs = session.api.getCronJobs()
            if (!vm.isCurrentSession(session)) return@launch
            vm.mutableTasks.value = TasksUiState(jobs = jobs)
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: Throwable) {
            if (vm.isCurrentSession(session)) {
                vm.mutableTasks.update { it.copy(loading = false, error = error.message ?: "Failed to load cron jobs") }
            }
        }
    }
}

fun MyrmViewModel.triggerCron(jobId: String) {
    val vm = this
    vm.viewModelScope.launch {
        val session = vm.manager.activeSession.value ?: return@launch
        vm.mutableTasks.update { it.copy(actionMessage = "Triggering $jobId…") }
        try {
            session.api.triggerCronJob(jobId)
            if (!vm.isCurrentSession(session)) return@launch
            vm.mutableTasks.update { it.copy(actionMessage = "Triggered $jobId") }
            val jobs = session.api.getCronJobs()
            if (!vm.isCurrentSession(session)) return@launch
            vm.mutableTasks.value = TasksUiState(jobs = jobs, actionMessage = "Triggered $jobId")
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: Throwable) {
            if (vm.isCurrentSession(session)) {
                vm.mutableTasks.update { it.copy(actionMessage = "Trigger failed: ${error.message ?: "unknown error"}") }
            }
        }
    }
}
