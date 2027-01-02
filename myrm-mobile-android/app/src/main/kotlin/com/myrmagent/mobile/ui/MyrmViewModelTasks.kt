package com.myrmagent.mobile.ui

import androidx.lifecycle.viewModelScope
import com.myrmagent.mobile.session.CronAccessException
import com.myrmagent.mobile.session.getCronJobs
import com.myrmagent.mobile.session.triggerCronJob
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

fun MyrmViewModel.refreshCron() {
    val vm = this
    vm.viewModelScope.launch {
        val session = vm.manager.activeSession.value ?: return@launch
        vm.mutableTasks.update { it.copy(loading = true, restricted = false, errorKey = null, actionMessageKey = null) }
        try {
            val jobs = session.api.getCronJobs()
            if (!vm.isCurrentSession(session)) return@launch
            vm.mutableTasks.value = TasksUiState(jobs = jobs)
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (_: CronAccessException) {
            if (vm.isCurrentSession(session)) {
                vm.mutableTasks.value = TasksUiState(restricted = true)
            }
        } catch (_: Throwable) {
            if (vm.isCurrentSession(session)) {
                vm.mutableTasks.update { it.copy(loading = false, errorKey = "schedules.error_load") }
            }
        }
    }
}

fun MyrmViewModel.triggerCron(jobId: String) {
    val vm = this
    vm.viewModelScope.launch {
        val session = vm.manager.activeSession.value ?: return@launch
        vm.mutableTasks.update { it.copy(actionMessageKey = "common.loading") }
        try {
            session.api.triggerCronJob(jobId)
            if (!vm.isCurrentSession(session)) return@launch
            val jobs = session.api.getCronJobs()
            if (!vm.isCurrentSession(session)) return@launch
            vm.mutableTasks.value = TasksUiState(jobs = jobs, actionMessageKey = "schedules.triggered")
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (_: CronAccessException) {
            if (vm.isCurrentSession(session)) {
                vm.mutableTasks.value = TasksUiState(restricted = true)
            }
        } catch (_: Throwable) {
            if (vm.isCurrentSession(session)) {
                vm.mutableTasks.update { it.copy(actionMessageKey = "schedules.error_load") }
            }
        }
    }
}
