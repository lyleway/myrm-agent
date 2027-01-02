package com.myrmagent.mobile.ui.chat

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.myrmagent.mobile.approval.ApprovalBatchDraft
import com.myrmagent.mobile.approval.ApprovalDecisionType
import com.myrmagent.mobile.approval.ApprovalItemDraft
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.theme.MyrmRadii
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens
import uniffi.myrm_mobile_core.ToolApprovalItemDto

@Composable
internal fun BatchInlineCard(
    draft: ApprovalBatchDraft,
    enabled: Boolean,
    isSubmitting: Boolean,
    onUpdateArg: (Int, String, String) -> Unit,
    onSelectDecision: (Int, ApprovalDecisionType) -> Unit,
    onSubmit: () -> Unit,
) {
    val palette = MyrmThemeTokens.colors
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        draft.batch.items.forEachIndexed { index, item ->
            val itemDraft = draft.items[index]
            BatchItemBlock(
                item = item,
                itemDraft = itemDraft,
                enabled = enabled,
                onUpdateArg = { field, text -> onUpdateArg(index, field, text) },
                onSelectDecision = { decision -> onSelectDecision(index, decision) },
            )
            if (index < draft.batch.items.lastIndex) {
                HorizontalDivider(color = palette.border)
            }
        }
        val err = draft.error
        if (!err.isNullOrBlank()) {
            val message = if (err.contains('.')) str(err) else str("approval.invalid_edit")
            Text(message, color = palette.destructiveText, fontSize = 12.sp)
        }
        Button(
            onClick = onSubmit,
            enabled = enabled && !isSubmitting && draft.items.all { it.decision != null },
            colors = ButtonDefaults.buttonColors(
                containerColor = palette.accentWarm,
                contentColor = palette.accentWarmForeground,
            ),
            shape = RoundedCornerShape(MyrmRadii.Md),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text(if (isSubmitting) str("approval.submitting") else str("approval.submit"), fontSize = 13.sp)
        }
    }
}

@Composable
private fun BatchItemBlock(
    item: ToolApprovalItemDto,
    itemDraft: ApprovalItemDraft,
    enabled: Boolean,
    onUpdateArg: (String, String) -> Unit,
    onSelectDecision: (ApprovalDecisionType) -> Unit,
) {
    val palette = MyrmThemeTokens.colors
    var editing by remember(item.requestId) { mutableStateOf(false) }
    val riskKeys = riskBadgeKeys(item)

    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(
            text = item.description?.takeIf { it.isNotBlank() } ?: item.toolName,
            color = palette.foreground,
            fontSize = 13.sp,
            fontWeight = FontWeight.Medium,
            lineHeight = 19.sp,
        )
        if (riskKeys.isNotEmpty()) {
            Row(
                modifier = Modifier.horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                for ((key, severe) in riskKeys) {
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(MyrmRadii.Sm))
                            .background(if (severe) palette.destructive.copy(alpha = 0.14f) else palette.warning.copy(alpha = 0.14f))
                            .padding(horizontal = 8.dp, vertical = 3.dp),
                    ) {
                        Text(
                            text = str(key),
                            color = if (severe) palette.destructiveText else palette.warning,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Medium,
                        )
                    }
                }
            }
        }
        if (itemDraft.editedTexts.isNotEmpty() && editing) {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                itemDraft.editedTexts.forEach { (field, value) ->
                    OutlinedTextField(
                        value = value,
                        onValueChange = { onUpdateArg(field, it) },
                        label = { Text(field, fontSize = 11.sp) },
                        enabled = enabled,
                        singleLine = false,
                        maxLines = 3,
                        colors = OutlinedTextFieldDefaults.colors(
                            focusedBorderColor = palette.primary,
                            unfocusedBorderColor = palette.border,
                        ),
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        }
        if (!itemDraft.error.isNullOrBlank()) {
            Text(str("approval.invalid_edit"), color = palette.destructiveText, fontSize = 11.sp)
        }
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            DecisionChip(
                label = str("approval.reject"),
                selected = itemDraft.decision == ApprovalDecisionType.REJECT,
                destructive = true,
                enabled = enabled,
                onClick = { onSelectDecision(ApprovalDecisionType.REJECT) },
            )
            DecisionChip(
                label = str("approval.edit_approve"),
                selected = itemDraft.decision == ApprovalDecisionType.EDIT,
                destructive = false,
                enabled = enabled,
                onClick = {
                    editing = true
                    onSelectDecision(ApprovalDecisionType.EDIT)
                },
            )
            Spacer(Modifier.width(2.dp))
            DecisionChip(
                label = str("approval.approve"),
                selected = itemDraft.decision == ApprovalDecisionType.APPROVE,
                destructive = false,
                enabled = enabled,
                onClick = { onSelectDecision(ApprovalDecisionType.APPROVE) },
            )
        }
    }
}

@Composable
private fun DecisionChip(
    label: String,
    selected: Boolean,
    destructive: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
) {
    val palette = MyrmThemeTokens.colors
    val tint =
        when {
            selected && destructive -> palette.destructiveText
            selected -> palette.primary
            else -> palette.foreground
        }
    TextButton(
        onClick = onClick,
        enabled = enabled,
        modifier = Modifier
            .clip(RoundedCornerShape(MyrmRadii.Sm))
            .background(if (selected) tint.copy(alpha = 0.14f) else palette.secondary)
            .border(1.dp, if (selected) tint else palette.border, RoundedCornerShape(MyrmRadii.Sm)),
    ) {
        Text(label, color = tint, fontSize = 12.sp, fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal)
    }
}

private fun riskBadgeKeys(item: ToolApprovalItemDto): List<Pair<String, Boolean>> =
    buildList {
        if (item.heldForPerson) add("approval.risk_person" to true)
        if (item.isSpend) add("approval.risk_spend" to false)
        if (item.irreversibleDestructive) add("approval.risk_irreversible" to true)
        if (item.sociallyIrreversible) add("approval.risk_social" to true)
        if (item.requiresDualInsurance) add("approval.risk_dual" to false)
        if (item.domainApproval) add("approval.risk_domain" to false)
        if (item.smartDenied) add("approval.risk_denied" to true)
        if (item.hideAllowAlways) add("approval.risk_no_always" to false)
    }
