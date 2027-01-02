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
}
