package com.myrmagent.mobile.approval

import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import uniffi.myrm_mobile_core.ToolApprovalBatchDto
import uniffi.myrm_mobile_core.ToolApprovalItemDto
import uniffi.myrm_mobile_core.buildApprovalEditPayload

enum class ApprovalDecisionType(val wire: String) {
    APPROVE("approve"),
    REJECT("reject"),
    EDIT("edit"),
}

data class ApprovalItemDecision(
    val type: ApprovalDecisionType,
    val argsJson: String?,
    val invalidFields: List<String>,
    val error: String?,
)

data class ApprovalItemDraft(
    val initialTexts: Map<String, String>,
    val editedTexts: Map<String, String>,
    val decision: ApprovalDecisionType?,
    val error: String?,
    val invalidFields: List<String>,
)

data class ApprovalBatchDraft(
    val batch: ToolApprovalBatchDto,
    val items: List<ApprovalItemDraft>,
    val error: String?,
)

object ApprovalPlanner {
    fun newBatchDraft(batch: ToolApprovalBatchDto): ApprovalBatchDraft =
        ApprovalBatchDraft(
            batch = batch,
            items = batch.items.map { item ->
                val initial = ApprovalArgTexts.initialTexts(item.argsJson)
                ApprovalItemDraft(initial, initial, null, null, emptyList())
            },
            error = null,
        )

    fun updateArgText(draft: ApprovalBatchDraft, itemIndex: Int, field: String, text: String): ApprovalBatchDraft {
        val itemDraft = draft.items.getOrNull(itemIndex) ?: return draft
        val updated =
            itemDraft.copy(
                editedTexts = itemDraft.editedTexts + (field to text),
                error = null,
                invalidFields = emptyList(),
            )
        return draft.copy(items = replaceItem(draft.items, itemIndex, updated), error = null)
    }

    fun setDecision(draft: ApprovalBatchDraft, itemIndex: Int, decision: ApprovalDecisionType): ApprovalBatchDraft {
        val item = draft.batch.items.getOrNull(itemIndex) ?: return draft
        val itemDraft = draft.items.getOrNull(itemIndex) ?: return draft
        val planned = planDecision(item, itemDraft.initialTexts, itemDraft.editedTexts, decision)
        val updated =
            itemDraft.copy(
                decision = decision,
                error = planned.error,
                invalidFields = planned.invalidFields,
            )
        return draft.copy(items = replaceItem(draft.items, itemIndex, updated), error = null)
    }

    fun planDecision(
        item: ToolApprovalItemDto,
        initialTexts: Map<String, String>,
        editedTexts: Map<String, String>,
        decision: ApprovalDecisionType,
    ): ApprovalItemDecision {
        if (decision == ApprovalDecisionType.REJECT) {
            return ApprovalItemDecision(decision, null, emptyList(), null)
        }
        val changed = ApprovalArgTexts.changedTexts(initialTexts, editedTexts)
        val outcome =
            try {
                buildApprovalEditPayload(item.argsJson, ApprovalArgTexts.editsJson(changed))
            } catch (error: Throwable) {
                return ApprovalItemDecision(decision, null, emptyList(), error.message ?: "Invalid arguments")
            }
        if (outcome.invalidFields.isNotEmpty()) {
            return ApprovalItemDecision(
                decision,
                null,
                outcome.invalidFields,
                "Invalid edited fields: ${outcome.invalidFields.joinToString()}",
            )
        }
        if (decision == ApprovalDecisionType.EDIT) {
            val payload = outcome.payloadJson
            if (payload == null) {
                return ApprovalItemDecision(decision, null, emptyList(), "Change at least one field before editing")
            }
            return ApprovalItemDecision(decision, payload, emptyList(), null)
        }
        if (changed.isNotEmpty()) {
            return ApprovalItemDecision(
                decision,
                null,
                emptyList(),
                "Arguments changed; use Edit & approve to submit them",
            )
        }
        return ApprovalItemDecision(decision, null, emptyList(), null)
    }

    fun validateBatch(draft: ApprovalBatchDraft): String? {
        if (draft.batch.items.isEmpty()) return "Approval batch has no items"
        if (draft.batch.batchSize.toInt() != draft.batch.items.size) return "Approval batch size does not match items"
        for ((index, itemDraft) in draft.items.withIndex()) {
            if (itemDraft.decision == null) return "Item ${index + 1} has no decision yet"
            if (itemDraft.error != null) return "Item ${index + 1}: ${itemDraft.error}"
        }
        return null
    }

    /** Builds the ordered LangGraph resume_value for all batch items (1:1 with actionRequests). */
    fun buildResumeValueJson(draft: ApprovalBatchDraft): String {
        validateBatch(draft)?.let { throw IllegalArgumentException(it) }
        val decisions =
            draft.items.mapIndexed { index, itemDraft ->
                val item = draft.batch.items[index]
                val planned = planDecision(item, itemDraft.initialTexts, itemDraft.editedTexts, itemDraft.decision!!)
                if (planned.error != null) throw IllegalArgumentException(planned.error)
                decisionJson(item, planned)
            }
        val resume =
            buildJsonObject {
                put("decisions", JsonArray(decisions))
                draft.batch.interruptId?.let { put("interruptId", it) }
            }
        return resume.toString()
    }

    private fun decisionJson(item: ToolApprovalItemDto, decision: ApprovalItemDecision) =
        buildJsonObject {
            put("type", decision.type.wire)
            if (decision.type == ApprovalDecisionType.EDIT && decision.argsJson != null) {
                put("args", Json.parseToJsonElement(decision.argsJson))
            }
            if (item.isSpend && item.actionDigest != null) {
                put("action_digest", item.actionDigest)
                put("actionDigest", item.actionDigest)
            }
            put(
                "extensions",
                buildJsonObject {
                    put("allowAlways", false)
                    if (item.isSpend && item.actionDigest != null) {
                        put("actionDigest", item.actionDigest)
                        put("action_digest", item.actionDigest)
                    }
                },
            )
        }

    private fun replaceItem(
        items: List<ApprovalItemDraft>,
        index: Int,
        replacement: ApprovalItemDraft,
    ): List<ApprovalItemDraft> = items.mapIndexed { current, item -> if (current == index) replacement else item }

    fun riskBadges(item: ToolApprovalItemDto): List<String> =
        buildList {
            if (item.heldForPerson) add("HELD FOR PERSON")
            if (item.isSpend) {
                val amount = listOfNotNull(item.spendAmount, item.spendCurrency).joinToString(" ")
                add(if (amount.isBlank()) "SPEND" else "SPEND $amount")
            }
            if (item.irreversibleDestructive) add("IRREVERSIBLE")
            if (item.sociallyIrreversible) add("SOCIALLY IRREVERSIBLE")
            if (item.requiresDualInsurance) add("DUAL INSURANCE")
            if (item.domainApproval) add("DOMAIN APPROVAL")
            if (item.smartDenied) add("SMART DENIED")
            if (item.hideAllowAlways) add("NO ALWAYS-ALLOW")
        }

    fun prettyArgsForDisplay(item: ToolApprovalItemDto): String {
        val element = runCatching { Json.parseToJsonElement(item.argsJson) }.getOrNull()
        return element?.let { Json { prettyPrint = true }.encodeToString(kotlinx.serialization.json.JsonElement.serializer(), it) }
            ?: item.argsJson
    }
}
