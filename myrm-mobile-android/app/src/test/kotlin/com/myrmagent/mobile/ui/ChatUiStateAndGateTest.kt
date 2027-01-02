package com.myrmagent.mobile.ui

import com.myrmagent.mobile.approval.ApprovalGate
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ChatUiStateAndGateTest {
    @Test
    fun unpairedPlaceholderHostRoutesToOnboarding() {
        assertFalse(ComposerSubmissionGuard.isPairedActiveHost(null))
        assertFalse(ComposerSubmissionGuard.isPairedActiveHost(false))
        assertTrue(ComposerSubmissionGuard.isPairedActiveHost(true))
    }

    @Test
    fun composerGuardPreventsDoubleSpawnAndEmptySubmit() {
        assertFalse(ComposerSubmissionGuard.canSubmitNewChat("", isSpawning = false, hasAgent = true))
        assertFalse(ComposerSubmissionGuard.canSubmitNewChat("   ", isSpawning = false, hasAgent = true))
        assertFalse(ComposerSubmissionGuard.canSubmitNewChat("Hi", isSpawning = true, hasAgent = true))
        assertFalse(ComposerSubmissionGuard.canSubmitNewChat("Hi", isSpawning = false, hasAgent = false))
        assertTrue(ComposerSubmissionGuard.canSubmitNewChat("Hi", isSpawning = false, hasAgent = true))
    }

    @Test
    fun inlineApprovalGateRequiresResumedAndNotSubmitting() {
        assertFalse(ApprovalGate.enabled(resumed = false, key = "b1", submitting = emptySet()))
        assertFalse(ApprovalGate.enabled(resumed = true, key = "b1", submitting = setOf("b1")))
        assertTrue(ApprovalGate.enabled(resumed = true, key = "b1", submitting = setOf("b2")))
        assertFalse(ApprovalGate.enabled(resumed = true, key = "external:e1", submitting = setOf("external:e1")))
    }

    @Test
    fun scrollTriggerFollowsStreamingAndIgnoresPrependHistory() {
        val initial = ComposerSubmissionGuard.scrollTriggerKey("m2", 5)
        val streamed = ComposerSubmissionGuard.scrollTriggerKey("m2", 18)
        val afterPrepend = ComposerSubmissionGuard.scrollTriggerKey("m2", 18)
        val newReply = ComposerSubmissionGuard.scrollTriggerKey("m3", 1)
        assertTrue(initial != streamed)
        assertTrue(streamed == afterPrepend)
        assertTrue(streamed != newReply)
        assertTrue(ComposerSubmissionGuard.scrollTriggerKey(null, 0).isEmpty())
    }

    @Test
    fun draftRecoveryRestoresOnlyWhenEmptyAndStoppedWithError() {
        assertTrue(
            ComposerSubmissionGuard.shouldRestoreDraftOnError(
                pendingDraft = "retry me",
                currentInput = "",
                streamStoppedWithError = true,
            ),
        )
        assertFalse(
            ComposerSubmissionGuard.shouldRestoreDraftOnError(
                pendingDraft = "retry me",
                currentInput = "new draft",
                streamStoppedWithError = true,
            ),
        )
        assertFalse(
            ComposerSubmissionGuard.shouldRestoreDraftOnError(
                pendingDraft = "retry me",
                currentInput = "",
                streamStoppedWithError = false,
            ),
        )
        assertFalse(
            ComposerSubmissionGuard.shouldRestoreDraftOnError(
                pendingDraft = null,
                currentInput = "",
                streamStoppedWithError = true,
            ),
        )
    }
}
