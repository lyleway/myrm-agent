package com.myrmagent.mobile.core

import com.myrmagent.mobile.approval.ApprovalArgTexts
import com.myrmagent.mobile.approval.ApprovalDecisionType
import com.myrmagent.mobile.approval.ApprovalPlanner
import com.myrmagent.mobile.support.jsonEquivalent
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import uniffi.myrm_mobile_core.MobileChannel
import uniffi.myrm_mobile_core.RetryFailureKind
import uniffi.myrm_mobile_core.buildApprovalEditPayload
import uniffi.myrm_mobile_core.parsePairingLink
import uniffi.myrm_mobile_core.parseToolApprovalEvent
import uniffi.myrm_mobile_core.retryDecision
import java.io.File
import java.util.Base64

class CoreVectorsTest {
    private val repoRoot = File(System.getProperty("myrm.mobile.repoRoot") ?: error("repoRoot missing"))

    @Test
    fun pairingLinkParsesRelayPrefixAndKeyFingerprint() {
        val key = (0..31).map { it.toByte() }.toByteArray()
        val keyB64 = Base64.getUrlEncoder().withoutPadding().encodeToString(key)
        val device = "abcdefghijklmnopqrstuv"
        val link = "https://relay.example/d/$device/mobile/status/c1?view=live#e2ee=$keyB64&pair=opaque-token"
        val info = parsePairingLink(link)
        assertEquals("https://relay.example", info.origin)
        assertEquals(MobileChannel.SELF_HOSTED_RELAY, info.channel)
        assertEquals(device, info.relayDeviceId)
        assertEquals("/mobile/status/c1", info.targetPath)
        assertEquals("https://relay.example/mobile/status/c1?view=live", info.targetUrl)
        assertEquals("https://relay.example/d/$device/mobile/status/c1?view=live", info.landingRequestUrl)
        assertEquals("opaque-token", info.pairToken)
        assertEquals(keyB64, info.desktopPublicKeyB64)
        assertFalse(info.sanitizedUrl.contains("pair="))
        assertTrue(info.sanitizedUrl.contains("#e2ee=$keyB64"))
        assertEquals(
            "SHA256 63 0D CD 29 66 C4 33 66 91 12 54 48 BB B2 5B 4F F4 12 A4 9C 73 2D B2 C8 AB C1 B8 58 1B D7 10 DD",
            KeyFingerprint.ofPublicKeyB64(keyB64),
        )
        assertNull(KeyFingerprint.ofPublicKeyB64("not-base64!"))
        assertTrue(runCatching { parsePairingLink("https://example.test/mobile#e2ee=short") }.isFailure)
    }

    @Test
    fun retryPolicySeparatesSafeReadsWritesAndPlain409() {
        for (method in listOf("GET", "HEAD", "OPTIONS")) {
            val unknown = retryDecision(method, RetryFailureKind.SESSION_UNKNOWN)
            assertTrue(unknown.allowed)
            assertTrue(unknown.requiresRehandshake)
            assertEquals(1, unknown.maxAttempts.toInt())
            val timeout = retryDecision(method, RetryFailureKind.TIMEOUT)
            assertTrue(timeout.allowed)
            assertFalse(timeout.requiresRehandshake)
            assertEquals(1, timeout.maxAttempts.toInt())
        }
        val writeFailures =
            listOf(
                RetryFailureKind.ORDINARY_CONFLICT,
                RetryFailureKind.TIMEOUT,
                RetryFailureKind.DISCONNECTED,
                RetryFailureKind.SERVER_ERROR,
                RetryFailureKind.UPGRADE_REQUIRED,
            )
        for (method in listOf("POST", "PUT", "PATCH", "DELETE")) {
            val unknown = retryDecision(method, RetryFailureKind.SESSION_UNKNOWN)
            assertFalse(unknown.allowed)
            assertTrue(unknown.requiresRehandshake)
            assertEquals(0, unknown.maxAttempts.toInt())
            for (failure in writeFailures) {
                val decision = retryDecision(method, failure)
                assertFalse("$method $failure must not auto-retry", decision.allowed)
                assertEquals(0, decision.maxAttempts.toInt())
            }
        }
    }

    @Test
    fun multiToolBatchApprovalKeepsEveryItemAndRiskFlags() {
        val payload = batchPayload(batchSize = 3)
        val batch = parseToolApprovalEvent("data: $payload\n\n")
        assertNotNull(batch)
        batch!!
        assertEquals("req-base", batch.requestId)
        assertEquals(3, batch.batchSize.toInt())
        assertEquals(3, batch.items.size)
        assertEquals(listOf("req-base_0", "req-base_1", "req-base_2"), batch.items.map { it.requestId })
        assertTrue(batch.items[0].domainApproval)
        assertFalse(batch.items[0].heldForPerson)
        assertTrue(batch.items[1].heldForPerson)
        assertTrue(batch.items[1].irreversibleDestructive)
        assertFalse(batch.items[1].sociallyIrreversible)
        assertTrue(batch.items[2].sociallyIrreversible)
        assertTrue(batch.items[2].isSpend)
        assertTrue(batch.items[2].requiresDualInsurance)
        assertTrue(ApprovalPlanner.riskBadges(batch.items[1]).contains("HELD FOR PERSON"))
        assertTrue(ApprovalPlanner.riskBadges(batch.items[1]).contains("IRREVERSIBLE"))
        assertTrue(ApprovalPlanner.riskBadges(batch.items[2]).contains("SPEND 9.99 CNY"))
        assertTrue(ApprovalPlanner.riskBadges(batch.items[2]).contains("DUAL INSURANCE"))
        assertNull(parseToolApprovalEvent("data: {\"type\":\"text\",\"data\":\"hi\"}\n\n"))

        val mismatched = batchPayload(batchSize = 2)
        assertTrue(runCatching { parseToolApprovalEvent("data: $mismatched\n\n") }.isFailure)
        val truncated = truncateReviewConfig(payload)
        assertTrue(runCatching { parseToolApprovalEvent("data: $truncated\n\n") }.isFailure)
    }

    @Test
    fun approvalPlannerUsesRealCoreForEditsAndResumePayload() {
        val payload =
            """
            {"type":"tool_approval_request","interruptId":"int-9","data":{
            "actionRequests":[{"action":"bash","args":{"timeout":30,"command":"ls"},"description":"run"}],
            "reviewConfigs":[{"allowedDecisions":["approve","reject","edit"],"isSpend":true,"actionDigest":"digest-9"}],
            "extensions":{"timeout":{"seconds":60,"expiresAt":1800000060,"behavior":"deny"},"approval":{"requestId":"req-9","sessionKey":"s","batchSize":1},"displayMode":"approval"}
            }}
            """.trimIndent().replace("\n", "")
        val batch = parseToolApprovalEvent("data: $payload\n\n")!!
        var draft = ApprovalPlanner.newBatchDraft(batch)
        draft = ApprovalPlanner.updateArgText(draft, 0, "timeout", "soon")
        draft = ApprovalPlanner.setDecision(draft, 0, ApprovalDecisionType.APPROVE)
        assertNotNull(draft.items[0].error)
        assertTrue(draft.items[0].invalidFields.contains("timeout"))
        draft = ApprovalPlanner.updateArgText(draft, 0, "timeout", "60")
        draft = ApprovalPlanner.setDecision(draft, 0, ApprovalDecisionType.EDIT)
        assertNull(draft.items[0].error)
        val decision =
            ApprovalPlanner.planDecision(
                batch.items[0],
                draft.items[0].initialTexts,
                draft.items[0].editedTexts,
                ApprovalDecisionType.EDIT,
            )
        assertNotNull(decision.argsJson)
        assertTrue(decision.argsJson!!.contains("60"))
        val resume = Json.parseToJsonElement(ApprovalPlanner.buildResumeValueJson(draft)).jsonObject
        assertEquals("int-9", resume["interruptId"]?.jsonPrimitive?.content)
        val decisionObj = resume["decisions"]!!.jsonArray[0].jsonObject
        assertEquals("edit", decisionObj["type"]?.jsonPrimitive?.content)
        assertEquals("60", decisionObj["args"]!!.jsonObject["timeout"]?.jsonPrimitive?.content)
        assertEquals("digest-9", decisionObj["actionDigest"]?.jsonPrimitive?.content)
        val rejected = ApprovalPlanner.setDecision(draft, 0, ApprovalDecisionType.REJECT)
        assertNull(rejected.items[0].error)
        assertNull(rejected.items[0].invalidFields.firstOrNull())
    }

    @Test
    fun allApprovalEditVectorsMatchCoreContract() {
        val document =
            Json.parseToJsonElement(File(repoRoot, "shared/config/approval_edit_vectors.json").readText()).jsonObject
        val vectors = document["vectors"]!!.jsonArray
        assertEquals(21, vectors.size)
        for (entry in vectors) {
            val vector = entry.jsonObject
            val id = vector["id"]!!.jsonPrimitive.content
            val shownJson = vector["shown"]!!.toString()
            val initial = ApprovalArgTexts.initialTexts(shownJson)
            val merged = initial.toMutableMap()
            for ((field, value) in vector["edits"]!!.jsonObject) {
                merged[field] = value.jsonPrimitive.content
            }
            val changed = ApprovalArgTexts.changedTexts(initial, merged).isNotEmpty()
            val outcome = buildApprovalEditPayload(shownJson, ApprovalArgTexts.editsJson(merged))
            val expectedInvalid = vector["invalid"]!!.jsonArray.map { it.jsonPrimitive.content }
            assertEquals("invalid fields for $id", expectedInvalid, outcome.invalidFields)
            val expectedPayload = vector["payload"]!!
            val actualPayload =
                if (outcome.invalidFields.isEmpty() && changed && outcome.payloadJson != null) {
                    Json.parseToJsonElement(outcome.payloadJson!!)
                } else {
                    JsonNull
                }
            assertTrue(
                "payload mismatch for $id: actual=$actualPayload expected=$expectedPayload",
                jsonEquivalent(actualPayload, expectedPayload),
            )
        }
    }

    private fun batchPayload(batchSize: Int): String =
        """
        {"type":"tool_approval_request","interruptId":"int-1","data":{
        "actionRequests":[
        {"action":"read_file","args":{"path":"a.txt"},"description":"read","domains":["a.example"]},
        {"action":"write_file","args":{"path":"b.txt"},"description":"write","irreversibleDestructive":true},
        {"action":"send_message","args":{"text":"hi"},"description":"send","sociallyIrreversible":true}
        ],
        "reviewConfigs":[
        {"allowedDecisions":["approve","reject"],"domainApproval":true},
        {"allowedDecisions":["approve","reject"],"heldForPerson":true,"irreversibleDestructive":true,"hideAllowAlways":true},
        {"allowedDecisions":["approve","reject"],"sociallyIrreversible":true,"isSpend":true,"spendAmount":"9.99","spendCurrency":"CNY","actionDigest":"digest-3","requiresDualInsurance":true}
        ],
        "extensions":{"timeout":{"seconds":300,"expiresAt":1800000300,"behavior":"deny"},"approval":{"requestId":"req-base","sessionKey":"s","batchSize":$batchSize},"displayMode":"approval"}
        }}
        """.trimIndent().replace("\n", "")

    private fun truncateReviewConfig(payload: String): String {
        val marker = """{"allowedDecisions":["approve","reject"],"sociallyIrreversible":true,"isSpend":true,"spendAmount":"9.99","spendCurrency":"CNY","actionDigest":"digest-3","requiresDualInsurance":true}"""
        assertTrue(payload.contains(marker))
        return payload.replace(marker, "")
    }
}
