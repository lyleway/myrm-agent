package com.myrmagent.mobile.ui.chat

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.myrmagent.mobile.approval.ApprovalGate
import com.myrmagent.mobile.session.ExternalApprovalDecision
import com.myrmagent.mobile.session.ExternalApprovalRecord
import com.myrmagent.mobile.ui.ApprovalReceipt
import com.myrmagent.mobile.ui.ApprovalReceiptStatus
import com.myrmagent.mobile.ui.MyrmViewModel
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.rememberIsResumed
import com.myrmagent.mobile.ui.resolveExternalApproval
import com.myrmagent.mobile.ui.setApprovalDecision
import com.myrmagent.mobile.ui.submitApproval
import com.myrmagent.mobile.ui.theme.MyrmIcons
import com.myrmagent.mobile.ui.theme.MyrmRadii
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens
import com.myrmagent.mobile.ui.updateApprovalArg

@Composable
fun InlineApprovalSheet(
    viewModel: MyrmViewModel,
    modifier: Modifier = Modifier,
) {
    val batches by viewModel.approvals.collectAsStateWithLifecycle()
    val externalState by viewModel.externalApprovals.collectAsStateWithLifecycle()
    val submitting by viewModel.submitting.collectAsStateWithLifecycle()
    val noticeKey by viewModel.approvalNoticeKey.collectAsStateWithLifecycle()
    val receipts by viewModel.approvalReceipts.collectAsStateWithLifecycle()
    val resumed = rememberIsResumed()
    val hasPending = batches.isNotEmpty() || externalState.approvals.isNotEmpty()
    val palette = MyrmThemeTokens.colors
    LaunchedEffect(hasPending, receipts.firstOrNull()?.id, noticeKey) {
        if (!hasPending && (receipts.isNotEmpty() || noticeKey != null)) {
            kotlinx.coroutines.delay(5_000)
            viewModel.dismissApprovalReceipt()
        }
    }

    AnimatedVisibility(visible = hasPending || noticeKey != null || receipts.isNotEmpty(), modifier = modifier) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 14.dp)
                .clip(RoundedCornerShape(MyrmRadii.Lg))
                .background(palette.card)
                .border(1.dp, if (hasPending) palette.accentWarm.copy(alpha = 0.55f) else palette.border, RoundedCornerShape(MyrmRadii.Lg))
                .heightIn(max = 320.dp)
                .verticalScroll(rememberScrollState())
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (hasPending) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Icon(MyrmIcons.Shield, contentDescription = null, tint = palette.accentWarm, modifier = Modifier.size(16.dp))
                    Text(
                        text = str("approval.title"),
                        color = palette.foreground,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.SemiBold,
                    )
                }
                if (!resumed) {
                    Text(str("approval.foreground_hint"), color = palette.warning, fontSize = 12.sp)
                }
            }
            if (noticeKey != null) {
                Text(
                    text = str(noticeKey ?: "approval.state_confirmed"),
                    color = palette.primary,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Medium,
                )
            }
            for (record in externalState.approvals) {
                val gateEnabled = ApprovalGate.enabled(resumed, "external:${record.id}", submitting)
                ExternalInlineCard(
                    record = record,
                    enabled = gateEnabled,
                    onApprove = { viewModel.resolveExternalApproval(record.id, ExternalApprovalDecision.APPROVE) },
                    onDeny = { viewModel.resolveExternalApproval(record.id, ExternalApprovalDecision.DENY) },
                )
            }
            for (draft in batches) {
                val batchKey = draft.batch.requestId
                val gateEnabled = ApprovalGate.enabled(resumed, batchKey, submitting)
                BatchInlineCard(
                    draft = draft,
                    enabled = gateEnabled,
                    isSubmitting = batchKey in submitting,
                    onUpdateArg = { idx, field, value -> viewModel.updateApprovalArg(batchKey, idx, field, value) },
                    onSelectDecision = { idx, decision -> viewModel.setApprovalDecision(batchKey, idx, decision) },
                    onSubmit = { viewModel.submitApproval(batchKey) },
                )
            }
            if (!hasPending && receipts.isNotEmpty()) {
                ReceiptRow(receipts.first(), onDismiss = { viewModel.dismissApprovalReceipt() })
            }
        }
    }
}

@Composable
private fun ExternalInlineCard(
    record: ExternalApprovalRecord,
    enabled: Boolean,
    onApprove: () -> Unit,
    onDeny: () -> Unit,
) {
    val palette = MyrmThemeTokens.colors
    val reason = record.reason
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(MyrmRadii.Md))
            .background(palette.secondary)
            .border(1.dp, palette.border, RoundedCornerShape(MyrmRadii.Md))
            .padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(record.actionType, color = palette.foreground, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
            Text(str("approval.external_badge"), color = palette.mutedForeground, fontSize = 11.sp)
        }
        if (!reason.isNullOrBlank()) {
            Text(reason, color = palette.foreground, fontSize = 13.sp, lineHeight = 18.sp)
        }
        if (record.summary.isNotBlank() && record.summary != "-") {
            Text(
                record.summary,
                color = palette.mutedForeground,
                fontSize = 12.sp,
                fontFamily = FontFamily.Monospace,
            )
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = onDeny, enabled = enabled, modifier = Modifier.weight(1f)) {
                Text(str("approval.reject"), color = palette.destructiveText, fontSize = 13.sp)
            }
            Button(
                onClick = onApprove,
                enabled = enabled,
                colors = ButtonDefaults.buttonColors(
                    containerColor = palette.accentWarm,
                    contentColor = palette.accentWarmForeground,
                ),
                modifier = Modifier.weight(1f),
            ) {
                Text(str("approval.approve"), fontSize = 13.sp)
            }
        }
    }
}

@Composable
private fun ReceiptRow(receipt: ApprovalReceipt, onDismiss: () -> Unit) {
    val palette = MyrmThemeTokens.colors
    val statusKey =
        when (receipt.status) {
            ApprovalReceiptStatus.CONFIRMED -> "approval.state_confirmed"
            ApprovalReceiptStatus.HANDLED_ON_DESKTOP -> "approval.state_handled_desktop"
            ApprovalReceiptStatus.PENDING_CHECK -> "approval.state_pending_check"
        }
    val tint =
        when (receipt.status) {
            ApprovalReceiptStatus.CONFIRMED -> palette.primary
            ApprovalReceiptStatus.HANDLED_ON_DESKTOP -> palette.mutedForeground
            ApprovalReceiptStatus.PENDING_CHECK -> palette.warning
        }
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(receipt.label, color = palette.mutedForeground, fontSize = 12.sp, modifier = Modifier.weight(1f))
        Text(str(statusKey), color = tint, fontSize = 12.sp, fontWeight = FontWeight.Medium)
        IconButton(onClick = onDismiss, modifier = Modifier.size(24.dp)) {
            Icon(MyrmIcons.Close, contentDescription = str("common.close"), tint = palette.mutedForeground, modifier = Modifier.size(14.dp))
        }
    }
}
