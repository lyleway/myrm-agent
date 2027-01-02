package com.myrmagent.mobile.ui

import androidx.lifecycle.viewModelScope
import com.myrmagent.mobile.approval.ApprovalDecisionType
import com.myrmagent.mobile.approval.ApprovalPlanner
import com.myrmagent.mobile.session.ApprovalResumeOutcome
import com.myrmagent.mobile.session.ExternalApprovalDecision
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

fun MyrmViewModel.updateApprovalArg(batchId: String, itemIndex: Int, field: String, text: String) {
    if (batchId in mutableSubmitting.value) return
    mutableApprovals.update { list ->
        list.map { draft ->
            if (draft.batch.requestId == batchId) {
                ApprovalPlanner.updateArgText(draft, itemIndex, field, text)
            } else {
                draft
            }
        }
    }
}

fun MyrmViewModel.setApprovalDecision(batchId: String, itemIndex: Int, decision: ApprovalDecisionType) {
    if (batchId in mutableSubmitting.value) return
    mutableApprovals.update { list ->
        list.map { draft ->
            if (draft.batch.requestId == batchId) {
                ApprovalPlanner.setDecision(draft, itemIndex, decision)
            } else {
                draft
            }
        }
    }
}

fun MyrmViewModel.submitApproval(batchId: String) {
    if (batchId in mutableSubmitting.value) return
    val draft = mutableApprovals.value.firstOrNull { it.batch.requestId == batchId } ?: return
    val validation = ApprovalPlanner.validateBatch(draft)
    if (validation != null) {
        updateBatchError(batchId, validation)
        return
    }
    val resumeJson =
        try {
            ApprovalPlanner.buildResumeValueJson(draft)
        } catch (error: Throwable) {
            updateBatchError(batchId, error.message ?: "Invalid approval payload")
            return
        }
    val session = manager.activeSession.value
    if (session == null) {
        updateBatchError(batchId, "No active host session")
        return
    }
    val chatId = draft.batch.chatId ?: this.currentChatId()
    if (chatId == null) {
        updateBatchError(batchId, "No active chat for this approval")
        return
    }
    mutableSubmitting.update { it + batchId }
    mutableApprovalNotice.value = null
    val messageId = session.approvalMessageId(batchId)
    session.chatController.resolveApproval(
        chatId = chatId,
        resumeValueJson = resumeJson,
        messageId = messageId,
        onOpened = {
            if (manager.activeSession.value === session) {
                session.dismissApproval(batchId)
                mutableApprovals.update { list -> list.filterNot { it.batch.requestId == batchId } }
                mutableSubmitting.update { it - batchId }
            }
        },
        onResult = { result ->
            if (manager.activeSession.value === session) {
                mutableSubmitting.update { it - batchId }
                result.onSuccess { outcome ->
                    session.dismissApproval(batchId)
                    mutableApprovals.update { list -> list.filterNot { it.batch.requestId == batchId } }
                    mutableApprovalNotice.value =
                        if (outcome == ApprovalResumeOutcome.ALREADY_RESOLVED) {
                            "Approval was already resolved elsewhere."
                        } else {
                            null
                        }
                }.onFailure { error ->
                    updateBatchError(batchId, error.message ?: "Approval request failed")
                }
            }
        },
    )
}

fun MyrmViewModel.refreshApprovals() {
    val chatId = this.currentChatId() ?: return
    this.refreshChatApprovalsInternal(chatId)
}

internal fun MyrmViewModel.refreshChatApprovalsInternal(chatId: String) {
    if (chatId.isBlank()) return
    val vm = this
    vm.viewModelScope.launch {
        val session = vm.manager.activeSession.value ?: return@launch
        vm.mutableExternalApprovals.update { it.copy(loading = true, error = null) }
        try {
            val list = session.loadChatApprovals(chatId)
            if (!vm.isCurrentChat(session, chatId)) return@launch
            vm.mutableExternalApprovals.value =
                ChatApprovalsUiState(approvals = list.approvals, desktopOnly = list.desktopOnly)
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: Throwable) {
            if (vm.isCurrentChat(session, chatId)) {
                vm.mutableExternalApprovals.update {
                    it.copy(loading = false, error = error.message ?: "Failed to load approvals")
                }
            }
        }
    }
}

fun MyrmViewModel.resolveExternalApproval(approvalId: String, decision: ExternalApprovalDecision) {
    val chatId = this.currentChatId() ?: return
    val key = "external:$approvalId"
    if (key in mutableSubmitting.value) return
    mutableSubmitting.update { it + key }
    val vm = this
    val session = vm.manager.activeSession.value ?: return
    vm.viewModelScope.launch {
        try {
            session.resolveExternalApproval(chatId, approvalId, decision)
            if (!vm.isCurrentChat(session, chatId)) return@launch
            vm.mutableExternalApprovals.update { state ->
                state.copy(approvals = state.approvals.filterNot { it.id == approvalId }, error = null)
            }
            vm.refreshChatApprovalsInternal(chatId)
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: Throwable) {
            if (vm.isCurrentChat(session, chatId)) {
                vm.mutableExternalApprovals.update {
                    it.copy(error = error.message ?: "External approval request failed")
                }
            }
        } finally {
            if (vm.manager.activeSession.value === session) {
                vm.mutableSubmitting.update { it - key }
            }
        }
    }
}

private fun MyrmViewModel.updateBatchError(batchId: String, error: String) {
    mutableApprovals.update { list ->
        list.map { draft -> if (draft.batch.requestId == batchId) draft.copy(error = error) else draft }
    }
}
